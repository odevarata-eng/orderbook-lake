"""Price-time order book rebuilt from ITCH MBO messages (PLAN sections 4.3 / 4.4).

One :class:`OrderBook` per symbol. State:

* ``orders``: order_ref -> [side, price_e4, remaining]
* ``bids`` / ``asks``: price_e4 -> [shares, n_orders]
* best prices via a heap per side with lazy deletion. Why a heap: the best level changes on a
  small fraction of messages, but when it empties we need the next best in O(log n) - a
  ``max(dict)`` rescan is O(levels) and SPY/QQQ carry thousands of far-away levels. Prices
  are pushed once when a level is created; stale heap tops (levels that no longer exist) are
  popped lazily when the best is read.

``apply_*`` methods never raise on bad data: violations become anomaly rows (quarantine) with a
reason and processing continues (clamping remaining shares at 0 where needed).

Outputs go to a ``sink`` object with ``mbo(...)``, ``trade(...)``, ``anomaly(...)`` methods so
the caller decides how to buffer them (compact column arrays in production, lists in tests).
"""

from __future__ import annotations

import heapq

# action codes for mbo events
ADD, EXEC, EXEC_PX, CANCEL, DELETE, REPLACE_OUT, REPLACE_IN = range(7)
ACTIONS = ("ADD", "EXEC", "EXEC_PX", "CANCEL", "DELETE", "REPLACE_OUT", "REPLACE_IN")
# trade types
LIT, LIT_PX, HIDDEN, OPEN_X, CLOSE_X, HALT_X, INTRA_X = range(7)
TRADE_TYPES = (
    "lit",
    "lit_px",
    "hidden",
    "open_cross",
    "close_cross",
    "halt_cross",
    "intraday_cross",
)
CROSS_TYPE = {"O": OPEN_X, "C": CLOSE_X, "H": HALT_X, "I": INTRA_X}
# sessions
PRE, REGULAR, POST = 0, 1, 2
SESSIONS = ("pre", "regular", "post")

REASONS = (
    "DUPLICATE_ORDER_REF",
    "UNKNOWN_ORDER_REF",
    "OVER_EXECUTION",
    "OVER_CANCEL",
    "CROSSED_BOOK",
    "ORPHAN_BROKEN_TRADE",
    "NON_MONOTONIC_TS",
    "DUPLICATE_MATCH_NUMBER",
    "NON_POSITIVE_PRICE",
)


class ListSink:
    """Collects rows as dicts (tests / small runs)."""

    def __init__(self) -> None:
        self.mbo_rows: list[dict] = []
        self.trade_rows: list[dict] = []
        self.anomaly_rows: list[dict] = []
        self.bbo_rows: list[dict] = []
        self.bbo_roundlot_rows: list[dict] = []

    def mbo(self, seq, ts, action, ref, side, px, delta, remaining, match, printable):
        self.mbo_rows.append(
            dict(
                seq=seq,
                ts=ts,
                action=ACTIONS[action],
                order_ref=ref,
                side=side,
                price_e4=px,
                shares_delta=delta,
                remaining_after=remaining,
                match_number=match,
                printable=printable,
            )
        )

    def trade(self, seq, ts, match, px, shares, ttype, aggressor, printable, ref, session):
        self.trade_rows.append(
            dict(
                seq=seq,
                ts=ts,
                match_number=match,
                price_e4=px,
                shares=shares,
                trade_type=TRADE_TYPES[ttype],
                aggressor_side=aggressor,
                printable=printable,
                order_ref=ref,
                session=SESSIONS[session],
                broken=False,
                broken_ts=None,
            )
        )

    def broken(self, match, ts):
        for r in self.trade_rows:
            if r["match_number"] == match:
                r["broken"] = True
                r["broken_ts"] = ts

    def anomaly(self, seq, ts, msg_type, ref, reason, detail):
        self.anomaly_rows.append(
            dict(seq=seq, ts=ts, msg_type=msg_type, order_ref=ref, reason=reason, detail=detail)
        )

    def bbo_roundlot(self, *args):
        before = len(self.bbo_rows)
        self.bbo(*args)
        self.bbo_roundlot_rows.append(self.bbo_rows.pop(before))

    def bbo(self, seq, ts, bpx, bsz, bn, apx, asz, an, locked, crossed, session):
        self.bbo_rows.append(
            dict(
                seq=seq,
                ts=ts,
                bid_px_e4=bpx,
                bid_sz=bsz,
                bid_orders=bn,
                ask_px_e4=apx,
                ask_sz=asz,
                ask_orders=an,
                locked=locked,
                crossed=crossed,
                session=SESSIONS[session],
            )
        )


class OrderBook:
    def __init__(
        self, symbol: str, sink, *, p_side_always_b: bool = True, roundlot_bbo: bool = True
    ) -> None:
        self.symbol = symbol
        self.sink = sink
        self.p_side_always_b = p_side_always_b
        self.orders: dict[int, list] = {}
        self.bids: dict[int, list] = {}
        self.asks: dict[int, list] = {}
        self._bh: list[int] = []  # -price
        self._ah: list[int] = []
        self.session = PRE
        self.last_ts = -1
        self.matches: set[int] = set()
        self._n_legs: dict[int, tuple] = {}  # match -> (seq, ts, px, sh) of a printable-N C leg
        self.paired_match_legs = 0
        # conservation counters (shares)
        self.added = 0
        self.executed = 0
        self.cancelled = 0
        self.deleted = 0
        self.replaced_out = 0
        self.requested = 0  # requested E/C/X shares
        self.clamped = 0
        # stats
        self.n_messages = 0
        self.mbo_msgs = 0  # book messages (A F E C X D U) that emitted >= 1 mbo row
        self.q_only = 0  # book messages that emitted only an anomaly row
        self.replace_in_rows = 0
        self.n_orders_added = 0
        self.printed_volume = 0
        self.broken_volume = 0
        self.locked_events = 0
        self.crossed_regular = 0
        self.crossed_other = 0
        self.trade_shares: dict[int, int] = {}  # match -> printed shares (for broken volume)
        self.anomaly_counts: dict[str, int] = {}
        self._top = (0, 0, 0, 0)
        # B2: round-lot top of book (levels whose aggregate shares >= round_lot)
        self.round_lot = 100
        self.roundlot_bbo = roundlot_bbo
        self._rbh: list[int] = []
        self._rah: list[int] = []
        self._rtop = (0, 0, 0, 0)

    # ------------------------------------------------------------------ helpers
    def best_bid(self) -> int:
        h, lv = self._bh, self.bids
        while h and -h[0] not in lv:
            heapq.heappop(h)
        return -h[0] if h else 0

    def best_ask(self) -> int:
        h, lv = self._ah, self.asks
        while h and h[0] not in lv:
            heapq.heappop(h)
        return h[0] if h else 0

    def live_shares(self) -> int:
        return sum(o[2] for o in self.orders.values())

    def _anom(self, seq, ts, t, ref, reason, detail=""):
        self.anomaly_counts[reason] = self.anomaly_counts.get(reason, 0) + 1
        self.sink.anomaly(seq, ts, t, ref, reason, detail)

    def _level_add(self, side, px, sh):
        lv = self.bids if side == "B" else self.asks
        level = lv.get(px)
        key = -px if side == "B" else px
        if level is None:
            lv[px] = [sh, 1]
            heapq.heappush(self._bh if side == "B" else self._ah, key)
            before = 0
        else:
            before = level[0]
            level[0] += sh
            level[1] += 1
        # round-lot heap (B2): push when the level's aggregate crosses up to >= round lot
        if before < self.round_lot <= before + sh:
            heapq.heappush(self._rbh if side == "B" else self._rah, key)

    def _level_reduce(self, side, px, sh, remove_order):
        lv = self.bids if side == "B" else self.asks
        level = lv[px]
        level[0] -= sh
        if remove_order:
            level[1] -= 1
        if level[1] == 0:
            del lv[px]

    def best_rl_bid(self) -> int:
        h, lv, rl = self._rbh, self.bids, self.round_lot
        while h and (-h[0] not in lv or lv[-h[0]][0] < rl):
            heapq.heappop(h)
        return -h[0] if h else 0

    def best_rl_ask(self) -> int:
        h, lv, rl = self._rah, self.asks, self.round_lot
        while h and (h[0] not in lv or lv[h[0]][0] < rl):
            heapq.heappop(h)
        return h[0] if h else 0

    def _time(self, seq, ts, t):
        if ts < self.last_ts:
            self._anom(seq, ts, t, None, "NON_MONOTONIC_TS", f"ts {ts} < previous {self.last_ts}")
        else:
            self.last_ts = ts

    def _match(self, seq, ts, t, match, px=None, sh=None, printable=True):
        """Invariant 12, as observed on the real file (CLAUDE.md "Verified source facts"):
        a match number is unique EXCEPT for the two legs of one execution between two orders,
        reported as a non-printable ``C`` immediately followed (next seq) by the printable leg
        (``E`` or ``P``) with the same ts, price and shares. Anything else is a duplicate."""
        if match in self.matches:
            leg = self._n_legs.pop(match, None)
            if printable and leg == (seq - 1, ts, px, sh):
                self.paired_match_legs += 1
            else:
                self._anom(seq, ts, t, None, "DUPLICATE_MATCH_NUMBER", f"match {match}")
        elif not printable and t == "C":
            self._n_legs[match] = (seq, ts, px, sh)
        self.matches.add(match)

    # ------------------------------------------------------------------ messages
    def system_event(self, code: str) -> None:
        if code == "Q":
            self.session = REGULAR
        elif code == "M":
            self.session = POST

    def add(self, seq, ts, t, ref, side, sh, px):
        self.n_messages += 1
        self._time(seq, ts, t)
        if ref in self.orders:
            self._anom(seq, ts, t, ref, "DUPLICATE_ORDER_REF", "add on a live ref; ignored")
            self.q_only += 1
            return
        if px <= 0:
            self._anom(seq, ts, t, ref, "NON_POSITIVE_PRICE", f"price {px}")
        self.orders[ref] = [side, px, sh]
        self._level_add(side, px, sh)
        self.added += sh
        self.n_orders_added += 1
        self.sink.mbo(seq, ts, ADD, ref, side, px, sh, sh, None, None)
        self.mbo_msgs += 1
        self._after(seq, ts)

    def _reduce(self, seq, ts, t, ref, sh, kind):
        """Shared E/C/X: returns (order, removed) or None when the ref is unknown."""
        o = self.orders.get(ref)
        if o is None:
            # never touched the book: quarantined, outside the requested/clamped identity
            self._anom(seq, ts, t, ref, "UNKNOWN_ORDER_REF", f"{sh} shares")
            self.q_only += 1
            return None
        self.requested += sh
        self.mbo_msgs += 1
        removed = sh
        if sh > o[2]:
            removed = o[2]
            self.clamped += sh - o[2]
            reason = "OVER_CANCEL" if kind == "X" else "OVER_EXECUTION"
            self._anom(seq, ts, t, ref, reason, f"requested {sh}, remaining {o[2]}")
        o[2] -= removed
        gone = o[2] == 0
        self._level_reduce(o[0], o[1], removed, gone)
        if gone:
            del self.orders[ref]
        return o, removed

    def execute(self, seq, ts, ref, sh, match):
        self.n_messages += 1
        self._time(seq, ts, "E")
        o = self.orders.get(ref)
        self._match(seq, ts, "E", match, o[1] if o else None, sh)
        r = self._reduce(seq, ts, "E", ref, sh, "E")
        if r is None:
            return
        o, removed = r
        self.executed += removed
        self.sink.mbo(seq, ts, EXEC, ref, o[0], o[1], -removed, o[2], match, True)
        aggr = "S" if o[0] == "B" else "B"
        self.sink.trade(seq, ts, match, o[1], removed, LIT, aggr, True, ref, self.session)
        self.printed_volume += removed
        self.trade_shares[match] = removed
        self._after(seq, ts)

    def execute_px(self, seq, ts, ref, sh, match, printable, px):
        self.n_messages += 1
        self._time(seq, ts, "C")
        self._match(seq, ts, "C", match, px, sh, printable == "Y")
        r = self._reduce(seq, ts, "C", ref, sh, "C")
        if r is None:
            return
        o, removed = r
        self.executed += removed
        pr = printable == "Y"
        self.sink.mbo(seq, ts, EXEC_PX, ref, o[0], px, -removed, o[2], match, pr)
        aggr = "S" if o[0] == "B" else "B"
        self.sink.trade(seq, ts, match, px, removed, LIT_PX, aggr, pr, ref, self.session)
        if pr:
            self.printed_volume += removed
            self.trade_shares[match] = removed
        self._after(seq, ts)

    def cancel(self, seq, ts, ref, sh):
        self.n_messages += 1
        self._time(seq, ts, "X")
        r = self._reduce(seq, ts, "X", ref, sh, "X")
        if r is None:
            return
        o, removed = r
        self.cancelled += removed
        self.sink.mbo(seq, ts, CANCEL, ref, o[0], o[1], -removed, o[2], None, None)
        self._after(seq, ts)

    def delete(self, seq, ts, ref):
        self.n_messages += 1
        self._time(seq, ts, "D")
        o = self.orders.pop(ref, None)
        if o is None:
            self._anom(seq, ts, "D", ref, "UNKNOWN_ORDER_REF", "delete")
            self.q_only += 1
            return
        self.mbo_msgs += 1
        self._level_reduce(o[0], o[1], o[2], True)
        self.deleted += o[2]
        self.sink.mbo(seq, ts, DELETE, ref, o[0], o[1], -o[2], 0, None, None)
        self._after(seq, ts)

    def replace(self, seq, ts, old, new, sh, px):
        self.n_messages += 1
        self._time(seq, ts, "U")
        o = self.orders.pop(old, None)
        if o is None:
            self._anom(seq, ts, "U", old, "UNKNOWN_ORDER_REF", f"replace -> {new}")
            self.q_only += 1
            return
        self.mbo_msgs += 1
        self._level_reduce(o[0], o[1], o[2], True)
        self.replaced_out += o[2]
        self.sink.mbo(seq, ts, REPLACE_OUT, old, o[0], o[1], -o[2], 0, None, None)
        if new in self.orders:
            self._anom(seq, ts, "U", new, "DUPLICATE_ORDER_REF", f"replace {old} -> live {new}")
            self._after(seq, ts)
            return
        if px <= 0:
            self._anom(seq, ts, "U", new, "NON_POSITIVE_PRICE", f"price {px}")
        side = o[0]
        self.orders[new] = [side, px, sh]
        self._level_add(side, px, sh)
        self.added += sh
        self.sink.mbo(seq, ts, REPLACE_IN, new, side, px, sh, sh, None, None)
        self.replace_in_rows += 1
        self._after(seq, ts)

    def hidden_trade(self, seq, ts, ref, side, sh, px, match):
        self.n_messages += 1
        self._time(seq, ts, "P")
        self._match(seq, ts, "P", match, px, sh)
        aggr = "unknown" if self.p_side_always_b else ("S" if side == "B" else "B")
        self.sink.trade(seq, ts, match, px, sh, HIDDEN, aggr, True, ref or None, self.session)
        self.printed_volume += sh
        self.trade_shares[match] = sh

    def cross_trade(self, seq, ts, sh, px, match, cross_type):
        self.n_messages += 1
        self._time(seq, ts, "Q")
        self._match(seq, ts, "Q", match)
        tt = CROSS_TYPE.get(cross_type, INTRA_X)
        self.sink.trade(seq, ts, match, px, sh, tt, None, sh > 0, None, self.session)
        self.printed_volume += sh
        if sh > 0:
            self.trade_shares[match] = sh

    def broken_trade(self, seq, ts, match):
        self.n_messages += 1
        self._time(seq, ts, "B")
        if match not in self.matches:
            self._anom(seq, ts, "B", None, "ORPHAN_BROKEN_TRADE", f"match {match}")
            return
        self.broken_volume += self.trade_shares.get(match, 0)
        self.sink.broken(match, ts)

    # ------------------------------------------------------------------ top of book
    def _after(self, seq, ts):
        if self.roundlot_bbo:
            self._after_roundlot(seq, ts)
        bp = self.best_bid()
        ap = self.best_ask()
        bl = self.bids.get(bp)
        al = self.asks.get(ap)
        bs = bl[0] if bl else 0
        as_ = al[0] if al else 0
        top = (bp, bs, ap, as_)
        if top == self._top:
            return
        self._top = top
        locked = bool(bp and ap and bp == ap)
        crossed = bool(bp and ap and bp > ap)
        if locked:
            self.locked_events += 1
        if crossed:
            if self.session == REGULAR:
                self.crossed_regular += 1
                self._anom(seq, ts, "-", None, "CROSSED_BOOK", f"bid {bp} > ask {ap}")
            else:
                self.crossed_other += 1
        self.sink.bbo(
            seq,
            ts,
            bp or None,
            bs,
            bl[1] if bl else 0,
            ap or None,
            as_,
            al[1] if al else 0,
            locked,
            crossed,
            self.session,
        )

    def _after_roundlot(self, seq, ts):
        bp = self.best_rl_bid()
        ap = self.best_rl_ask()
        bl = self.bids.get(bp)
        al = self.asks.get(ap)
        bs = bl[0] if bl else 0
        as_ = al[0] if al else 0
        top = (bp, bs, ap, as_)
        if top == self._rtop:
            return
        self._rtop = top
        self.sink.bbo_roundlot(
            seq,
            ts,
            bp or None,
            bs,
            bl[1] if bl else 0,
            ap or None,
            as_,
            al[1] if al else 0,
            bool(bp and ap and bp == ap),
            bool(bp and ap and bp > ap),
            self.session,
        )

    # ------------------------------------------------------------------ invariants
    def check_levels(self) -> int:
        """Recompute every level from ``orders``; return the total absolute drift (0 = ok)."""
        exp: dict[tuple[str, int], list[int]] = {}
        for side, px, rem in self.orders.values():
            e = exp.setdefault((side, px), [0, 0])
            e[0] += rem
            e[1] += 1
        drift = 0
        seen = set()
        for side, lv in (("B", self.bids), ("S", self.asks)):
            for px, (sh, n) in lv.items():
                e = exp.get((side, px), [0, 0])
                drift += abs(e[0] - sh) + abs(e[1] - n)
                if sh <= 0 or n <= 0:
                    drift += 1
                seen.add((side, px))
        for k, (sh, n) in exp.items():
            if k not in seen:
                drift += sh + n
        return drift

    def conservation(self) -> dict:
        live = self.live_shares()
        rhs = self.executed + self.cancelled + self.deleted + self.replaced_out + live
        req_rhs = self.executed + self.cancelled + self.clamped
        return {
            "added": self.added,
            "executed": self.executed,
            "cancelled": self.cancelled,
            "deleted": self.deleted,
            "replaced_out": self.replaced_out,
            "live": live,
            "requested": self.requested,
            "clamped": self.clamped,
            "identity_ok": self.added == rhs,
            "requested_identity_ok": self.requested == req_rhs,
        }

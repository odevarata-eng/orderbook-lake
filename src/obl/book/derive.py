"""Stream pass-1 parts through the book -> final/{mbo_events,trades,bbo} + quarantine.

Memory (PLAN P6b): rows are buffered in compact typed ``array`` columns (no per-row Python
objects) and flushed to a Parquet file every ``flush_rows`` rows per table. The book runs one
symbol at a time (the VM never had the >= 2 GB ``available`` the all-at-once run needs).

Re-run correctness (A1): book state carries across parts, so the book is never skipped per part.
A partial ``--parts 0-K`` run writes only under ``data/scratch/book/parts=0-K/``. Only a run over
ALL parts of a complete manifest writes ``final/``; its run marker records the part range and
total_messages, and a marker that disagrees with the current manifest counts as NOT done.
"""

from __future__ import annotations

import shutil
import struct
import time
from array import array
from pathlib import Path

import numpy as np
import polars as pl

from lakekit.quality import assert_schema
from lakekit.storage import is_done, partition_path, read_raw_json, write_parquet, write_raw_json
from obl.book.book import ACTIONS, SESSIONS, TRADE_TYPES, OrderBook
from obl.itch.decode import day_midnight_ns
from obl.itch.split import load_manifest, part_paths
from obl.util import peak_rss_mb

MBO_SCHEMA = {
    "seq": pl.Int64,
    "ts_ns": pl.Int64,
    "symbol": pl.String,
    "action": pl.String,
    "order_ref": pl.Int64,
    "side": pl.String,
    "price_e4": pl.Int64,
    "shares_delta": pl.Int64,
    "remaining_after": pl.Int64,
    "match_number": pl.Int64,
    "printable": pl.Boolean,
    "ingested_at_ns": pl.Int64,
}
TRADES_SCHEMA = {
    "seq": pl.Int64,
    "ts_ns": pl.Int64,
    "symbol": pl.String,
    "match_number": pl.Int64,
    "price_e4": pl.Int64,
    "shares": pl.Int64,
    "trade_type": pl.String,
    "aggressor_side": pl.String,
    "printable": pl.Boolean,
    "order_ref": pl.Int64,
    "session": pl.String,
    "broken": pl.Boolean,
    "broken_ts_ns": pl.Int64,
    "odd_lot": pl.Boolean,
    "ingested_at_ns": pl.Int64,
}
BBO_SCHEMA = {
    "seq": pl.Int64,
    "ts_ns": pl.Int64,
    "symbol": pl.String,
    "bid_px_e4": pl.Int64,
    "bid_sz": pl.Int64,
    "bid_orders": pl.Int64,
    "ask_px_e4": pl.Int64,
    "ask_sz": pl.Int64,
    "ask_orders": pl.Int64,
    "spread_e4": pl.Int64,
    "locked": pl.Boolean,
    "crossed": pl.Boolean,
    "session": pl.String,
    "ingested_at_ns": pl.Int64,
}
ANOM_SCHEMA = {
    "seq": pl.Int64,
    "ts_ns": pl.Int64,
    "symbol": pl.String,
    "msg_type": pl.String,
    "order_ref": pl.Int64,
    "reason": pl.String,
    "detail": pl.String,
}
TABLES = ("mbo_events", "trades", "bbo", "bbo_roundlot")
NULL = -(2**63)
_SIDE = {"B": 1, "S": 2}
_AGGR = {"B": 1, "S": 2, "unknown": 3, None: 0}


def _codes_to_str(a: np.ndarray, labels: dict[int, str | None]) -> pl.Series:
    out = pl.Series(a.astype(np.int16)).replace_strict(
        list(labels), list(labels.values()), return_dtype=pl.String
    )
    return out


def _nullable(a: np.ndarray) -> pl.Series:
    s = pl.Series(a)
    return pl.when(s == NULL).then(None).otherwise(s) if False else s.set(s == NULL, None)


def _bool_nullable(a: np.ndarray) -> pl.Series:
    s = pl.Series(a.astype(np.int8))
    return s.replace_strict([-1, 0, 1], [None, False, True], return_dtype=pl.Boolean)


class ColumnSink:
    """Compact column buffers; ``flush`` writes one Parquet file per table when full."""

    def __init__(self, symbol, out_dir: Path, midnight_ns: int, flush_rows: int, ingested: int):
        self.symbol = symbol
        self.out = out_dir
        self.midnight = midnight_ns
        self.flush_rows = flush_rows
        self.ingested = ingested
        self.file_no = {t: 0 for t in (*TABLES, "book_anomalies")}
        self.rows = {t: 0 for t in (*TABLES, "book_anomalies")}
        self.broken_map: dict[int, int] = {}
        self.round_lot = 100
        self._new()

    def _new(self):
        q, i, b = "q", "q", "b"
        self.m = {
            k: array(c)
            for k, c in zip(
                ("seq", "ts", "act", "ref", "side", "px", "delta", "rem", "match", "pr"),
                (q, q, b, q, b, q, i, i, q, b),
                strict=True,
            )
        }
        self.t = {
            k: array(c)
            for k, c in zip(
                ("seq", "ts", "match", "px", "sh", "tt", "ag", "pr", "ref", "sess"),
                (q, q, q, q, q, b, b, b, q, b),
                strict=True,
            )
        }
        self.bb = {
            name: {
                k: array(c)
                for k, c in zip(
                    ("seq", "ts", "bp", "bs", "bn", "ap", "as", "an", "lk", "cr", "sess"),
                    (q, q, q, q, q, q, q, q, b, b, b),
                    strict=True,
                )
            }
            for name in ("bbo", "bbo_roundlot")
        }
        self.a: list[tuple] = []

    # sink protocol --------------------------------------------------------------
    def mbo(self, seq, ts, action, ref, side, px, delta, remaining, match, printable):
        m = self.m
        m["seq"].append(seq)
        m["ts"].append(ts)
        m["act"].append(action)
        m["ref"].append(ref)
        m["side"].append(_SIDE[side])
        m["px"].append(px)
        m["delta"].append(delta)
        m["rem"].append(remaining)
        m["match"].append(NULL if match is None else match)
        m["pr"].append(-1 if printable is None else int(printable))
        if len(m["seq"]) >= self.flush_rows:
            self._flush_mbo()

    def trade(self, seq, ts, match, px, shares, ttype, aggressor, printable, ref, session):
        t = self.t
        t["seq"].append(seq)
        t["ts"].append(ts)
        t["match"].append(match)
        t["px"].append(px)
        t["sh"].append(shares)
        t["tt"].append(ttype)
        t["ag"].append(_AGGR[aggressor])
        t["pr"].append(int(printable))
        t["ref"].append(NULL if ref is None else ref)
        t["sess"].append(session)
        if len(t["seq"]) >= self.flush_rows:
            self._flush_trades()

    def broken(self, match, ts):
        self.broken_map[match] = ts

    def anomaly(self, seq, ts, msg_type, ref, reason, detail):
        self.a.append((seq, ts, msg_type, ref, reason, detail))
        if len(self.a) >= self.flush_rows:
            self._flush_anom()

    def bbo(self, seq, ts, bpx, bsz, bn, apx, asz, an, locked, crossed, session):
        self._bbo_row("bbo", seq, ts, bpx, bsz, bn, apx, asz, an, locked, crossed, session)

    def bbo_roundlot(self, seq, ts, bpx, bsz, bn, apx, asz, an, locked, crossed, session):
        self._bbo_row("bbo_roundlot", seq, ts, bpx, bsz, bn, apx, asz, an, locked, crossed, session)

    def _bbo_row(self, name, seq, ts, bpx, bsz, bn, apx, asz, an, locked, crossed, session):
        b = self.bb[name]
        b["seq"].append(seq)
        b["ts"].append(ts)
        b["bp"].append(NULL if bpx is None else bpx)
        b["bs"].append(bsz)
        b["bn"].append(bn)
        b["ap"].append(NULL if apx is None else apx)
        b["as"].append(asz)
        b["an"].append(an)
        b["lk"].append(int(locked))
        b["cr"].append(int(crossed))
        b["sess"].append(session)
        if len(b["seq"]) >= self.flush_rows:
            self._flush_bbo(name)

    # flushing --------------------------------------------------------------------
    def _path(self, table: str) -> Path:
        n = self.file_no[table]
        self.file_no[table] += 1
        layer = "quarantine" if table == "book_anomalies" else "final"
        return self.out / layer / table / f"symbol={self.symbol}" / f"part-{n:05d}.parquet"

    def _write(self, table, df, schema):
        df = df.select(list(schema))
        assert_schema(df, schema)
        write_parquet(df, self._path(table), overwrite=True, ingested_at_ns=self.ingested)
        self.rows[table] += df.height

    def _np(self, buf, key):
        return np.frombuffer(buf[key], dtype=np.int64 if buf[key].typecode == "q" else np.int8)

    def _flush_mbo(self):
        m = self.m
        if not len(m["seq"]):
            return
        g = lambda k: self._np(m, k)  # noqa: E731
        df = pl.DataFrame(
            {
                "seq": g("seq"),
                "ts_ns": g("ts") + self.midnight,
                "symbol": pl.Series([self.symbol]).extend_constant(self.symbol, len(m["seq"]) - 1),
                "action": _codes_to_str(g("act"), dict(enumerate(ACTIONS))),
                "order_ref": g("ref"),
                "side": _codes_to_str(g("side"), {1: "B", 2: "S"}),
                "price_e4": g("px"),
                "shares_delta": g("delta"),
                "remaining_after": g("rem"),
                "match_number": _nullable(g("match")),
                "printable": _bool_nullable(g("pr")),
                "ingested_at_ns": pl.Series([self.ingested] * len(m["seq"]), dtype=pl.Int64),
            }
        )
        self._write("mbo_events", df, MBO_SCHEMA)
        for k in m:
            m[k] = array(m[k].typecode)

    def _flush_trades(self):
        t = self.t
        n = len(t["seq"])
        if not n:
            return
        g = lambda k: self._np(t, k)  # noqa: E731
        df = pl.DataFrame(
            {
                "seq": g("seq"),
                "ts_ns": g("ts") + self.midnight,
                "symbol": [self.symbol] * n,
                "match_number": g("match"),
                "price_e4": g("px"),
                "shares": g("sh"),
                "trade_type": _codes_to_str(g("tt"), dict(enumerate(TRADE_TYPES))),
                "aggressor_side": _codes_to_str(g("ag"), {0: None, 1: "B", 2: "S", 3: "unknown"}),
                "printable": g("pr").astype(bool),
                "order_ref": _nullable(g("ref")),
                "session": _codes_to_str(g("sess"), dict(enumerate(SESSIONS))),
                "broken": [False] * n,
                "broken_ts_ns": pl.Series([None] * n, dtype=pl.Int64),
                # crosses (trade-type codes >= 3) have no odd-lot status
                "odd_lot": pl.Series(g("sh") < self.round_lot).set(pl.Series(g("tt") >= 3), None),
                "ingested_at_ns": pl.Series([self.ingested] * n, dtype=pl.Int64),
            }
        )
        self._write("trades", df, TRADES_SCHEMA)
        for k in t:
            t[k] = array(t[k].typecode)

    def _flush_bbo(self, name="bbo"):
        b = self.bb[name]
        n = len(b["seq"])
        if not n:
            return
        g = lambda k: self._np(b, k)  # noqa: E731
        bp, ap = _nullable(g("bp")), _nullable(g("ap"))
        df = pl.DataFrame(
            {
                "seq": g("seq"),
                "ts_ns": g("ts") + self.midnight,
                "symbol": [self.symbol] * n,
                "bid_px_e4": bp,
                "bid_sz": g("bs"),
                "bid_orders": g("bn"),
                "ask_px_e4": ap,
                "ask_sz": g("as"),
                "ask_orders": g("an"),
                "locked": g("lk").astype(bool),
                "crossed": g("cr").astype(bool),
                "session": _codes_to_str(g("sess"), dict(enumerate(SESSIONS))),
                "ingested_at_ns": pl.Series([self.ingested] * n, dtype=pl.Int64),
            }
        ).with_columns((pl.col("ask_px_e4") - pl.col("bid_px_e4")).alias("spread_e4"))
        self._write(name, df, BBO_SCHEMA)
        for k in b:
            b[k] = array(b[k].typecode)

    def _flush_anom(self):
        if not self.a:
            return
        seq, ts, mt, ref, reason, detail = zip(*self.a, strict=True)
        df = pl.DataFrame(
            {
                "seq": pl.Series(seq, dtype=pl.Int64),
                "ts_ns": pl.Series(ts, dtype=pl.Int64) + self.midnight,
                "symbol": [self.symbol] * len(seq),
                "msg_type": pl.Series(mt, dtype=pl.String),
                "order_ref": pl.Series(ref, dtype=pl.Int64),
                "reason": pl.Series(reason, dtype=pl.String),
                "detail": pl.Series(detail, dtype=pl.String),
            }
        )
        self._write("book_anomalies", df, ANOM_SCHEMA)
        self.a = []

    def close(self):
        self._flush_mbo()
        self._flush_trades()
        self._flush_bbo("bbo")
        self._flush_bbo("bbo_roundlot")
        self._flush_anom()
        if self.broken_map:
            self._apply_broken()

    def _apply_broken(self):
        d = self.out / "final" / "trades" / f"symbol={self.symbol}"
        bm = pl.DataFrame(
            {
                "match_number": list(self.broken_map),
                "_bts": [v + self.midnight for v in self.broken_map.values()],
            },
            schema={"match_number": pl.Int64, "_bts": pl.Int64},
        )
        for p in sorted(d.glob("part-*.parquet")):
            df = pl.read_parquet(p)
            df = (
                df.join(bm, on="match_number", how="left")
                .with_columns(
                    pl.col("_bts").is_not_null().alias("broken"),
                    pl.col("_bts").alias("broken_ts_ns"),
                )
                .drop("_bts")
                .select(list(TRADES_SCHEMA))
            )
            write_parquet(df, p, overwrite=True, ingested_at_ns=self.ingested)


# ------------------------------------------------------------------------ the replay loop
_A = struct.Struct(">QcI8sI")
_E = struct.Struct(">QIQ")
_C = struct.Struct(">QIQcI")
_X = struct.Struct(">QI")
_Dd = struct.Struct(">Q")
_U = struct.Struct(">QQII")
_P = struct.Struct(">QcI8sIQ")
_Q = struct.Struct(">Q8sIQc")
_H = struct.Struct(">8scc4s")


def replay(paths, locate: int, book: OrderBook, *, sample_every: int = 100_000, stats=None):
    """Feed every record of ``paths`` for ``locate`` (plus S events) into ``book``."""
    stats = stats if stats is not None else {}
    counts: dict[str, int] = stats.setdefault("msg_counts", {})
    halts: list = stats.setdefault("trading_states", [])
    max_drift = stats.get("max_level_drift", 0)
    n_samples = stats.get("level_samples", 0)
    since = 0
    for path in paths:
        data = Path(path).read_bytes()
        n = len(data)
        pos = 0
        while pos < n:
            ln = (data[pos + 8] << 8) | data[pos + 9]
            nxt = pos + 10 + ln
            t = data[pos + 10]
            if t == 83:  # S
                code = chr(data[pos + 21])
                book.system_event(code)
                stats.setdefault("s_events", []).append(
                    (
                        int.from_bytes(data[pos : pos + 8], "big"),
                        code,
                        int.from_bytes(data[pos + 15 : pos + 21], "big"),
                    )
                )
                counts["S"] = counts.get("S", 0) + 1
                pos = nxt
                continue
            if ((data[pos + 11] << 8) | data[pos + 12]) != locate:
                pos = nxt
                continue
            seq = int.from_bytes(data[pos : pos + 8], "big")
            ts = int.from_bytes(data[pos + 15 : pos + 21], "big")
            b = pos + 21
            if t == 65 or t == 70:  # A F
                ref, side, sh, _stk, px = _A.unpack_from(data, b)
                book.add(seq, ts, chr(t), ref, "B" if side == b"B" else "S", sh, px)
            elif t == 69:  # E
                ref, sh, match = _E.unpack_from(data, b)
                book.execute(seq, ts, ref, sh, match)
            elif t == 67:  # C
                ref, sh, match, pr, px = _C.unpack_from(data, b)
                book.execute_px(seq, ts, ref, sh, match, chr(pr[0]), px)
            elif t == 88:  # X
                ref, sh = _X.unpack_from(data, b)
                book.cancel(seq, ts, ref, sh)
            elif t == 68:  # D
                (ref,) = _Dd.unpack_from(data, b)
                book.delete(seq, ts, ref)
            elif t == 85:  # U
                old, new, sh, px = _U.unpack_from(data, b)
                book.replace(seq, ts, old, new, sh, px)
            elif t == 80:  # P
                ref, side, sh, _stk, px, match = _P.unpack_from(data, b)
                book.hidden_trade(seq, ts, ref, chr(side[0]), sh, px, match)
            elif t == 81:  # Q
                sh, _stk, px, match, ct = _Q.unpack_from(data, b)
                book.cross_trade(seq, ts, sh, px, match, chr(ct[0]))
            elif t == 66:  # B
                (match,) = _Dd.unpack_from(data, b)
                book.broken_trade(seq, ts, match)
            elif t == 82:  # R: round lot size (B2) - read from the file, never assumed
                rl = int.from_bytes(data[b + 10 : b + 14], "big")
                book.round_lot = rl
                if hasattr(book.sink, "round_lot"):
                    book.sink.round_lot = rl
                stats["round_lot"] = rl
            elif t == 72:  # H
                _stk, state, _r, reason = _H.unpack_from(data, b)
                halts.append((seq, ts, state.decode(), reason.decode().strip()))
            tc = chr(t)
            counts[tc] = counts.get(tc, 0) + 1
            since += 1
            if since >= sample_every:
                since = 0
                n_samples += 1
                max_drift = max(max_drift, book.check_levels())
            pos = nxt
        del data
    n_samples += 1
    max_drift = max(max_drift, book.check_levels())
    stats["max_level_drift"] = max_drift
    stats["level_samples"] = n_samples
    return stats


def parse_range(text: str) -> tuple[int, int]:
    a, _, b = text.partition("-")
    return int(a), int(b or a)


def book_run_marker(cfg, symbol: str) -> Path:
    return partition_path(
        cfg.root, "final", "book_runs", filename="run.json", date=cfg.date, symbol=symbol
    )


def symbol_done(cfg, symbol: str, manifest: dict | None) -> bool:
    p = book_run_marker(cfg, symbol)
    if manifest is None or not is_done(p):
        return False
    run = read_raw_json(p)
    return (
        run.get("parts") == f"0-{manifest['n_parts'] - 1}"
        and run.get("total_messages") == manifest["total_messages"]
    )


def run_symbol(cfg, symbol: str, locate: int, paths, out_dir: Path, *, log=print) -> dict:
    midnight = day_midnight_ns(cfg.date, cfg.tz)
    ingested = time.time_ns()
    for layer, table in [("final", t) for t in TABLES] + [("quarantine", "book_anomalies")]:
        d = out_dir / layer / table / f"symbol={symbol}"
        if d.exists():
            shutil.rmtree(d)
    sink = ColumnSink(symbol, out_dir, midnight, cfg.flush_rows, ingested)
    book = OrderBook(symbol, sink)
    t0 = time.perf_counter()
    stats = replay(paths, locate, book)
    sink.close()
    el = time.perf_counter() - t0
    cons = book.conservation()
    trades_by_type: dict[str, int] = {}
    vol_by_type: dict[str, int] = {}
    odd_lot: dict = {}
    tdir = out_dir / "final" / "trades" / f"symbol={symbol}"
    if any(tdir.glob("part-*.parquet")):
        tdf = pl.read_parquet(sorted(tdir.glob("part-*.parquet")))
        g = tdf.group_by("trade_type").agg(pl.len().alias("n"), pl.col("shares").sum().alias("sh"))
        trades_by_type = dict(zip(g["trade_type"], g["n"], strict=True))
        vol_by_type = dict(zip(g["trade_type"], g["sh"], strict=True))
        pt = tdf.filter(pl.col("printable") & pl.col("odd_lot").is_not_null())
        if pt.height:
            odd = pt.filter(pl.col("odd_lot"))
            odd_lot = {
                "printed_trades": pt.height,
                "odd_lot_trades": odd.height,
                "share_by_count_pct": round(100 * odd.height / pt.height, 2),
                "share_by_volume_pct": round(100 * odd["shares"].sum() / pt["shares"].sum(), 2),
            }
        del tdf
    n_book = sum(stats["msg_counts"].get(t, 0) for t in "AFECXDU")
    out = {
        "symbol": symbol,
        "locate": locate,
        "messages": book.n_messages + sum(stats["msg_counts"].get(t, 0) for t in "HIRYLJNhK"),
        "msg_counts": stats["msg_counts"],
        "orders_added": book.n_orders_added,
        "trades_by_type": trades_by_type,
        "shares_by_type": vol_by_type,
        "printed_volume": book.printed_volume,
        "broken_volume": book.broken_volume,
        "corrected_volume": book.printed_volume - book.broken_volume,
        "anomalies": book.anomaly_counts,
        "live_orders_eod": len(book.orders),
        "conservation": cons,
        "max_level_drift": stats["max_level_drift"],
        "level_samples": stats["level_samples"],
        "locked_events": book.locked_events,
        "crossed_regular": book.crossed_regular,
        "crossed_other": book.crossed_other,
        "rows": sink.rows,
        "book_messages": n_book,
        "mbo_msgs": book.mbo_msgs,
        "q_only": book.q_only,
        "replace_in_rows": book.replace_in_rows,
        "trading_states": stats["trading_states"],
        "s_events": stats.get("s_events", []),
        "broken_matches": len(sink.broken_map),
        "paired_match_legs": book.paired_match_legs,
        "round_lot": stats.get("round_lot"),
        "odd_lot": odd_lot,
        "wall_s": round(el, 1),
        "rate_msgs_per_s": round(book.n_messages / el) if el else None,
        "peak_rss_mb": round(peak_rss_mb()),
    }
    log(
        f"book {symbol}: {out['messages']:,} msgs, {book.n_orders_added:,} orders added, trades "
        f"{trades_by_type}, printed volume {book.printed_volume:,}, anomalies "
        f"{book.anomaly_counts or 0}, live orders at end {len(book.orders):,}, conservation "
        f"{'OK' if cons['identity_ok'] and cons['requested_identity_ok'] else 'FAIL'}, max level "
        f"drift {stats['max_level_drift']} over {stats['level_samples']} samples, "
        f"{el:.1f}s ({out['rate_msgs_per_s']:,} msg/s), peak RSS {peak_rss_mb():.0f} MB; "
        f"odd lots (round lot {stats.get('round_lot')}): {odd_lot.get('share_by_count_pct')}% "
        f"of printed non-cross trades by count, {odd_lot.get('share_by_volume_pct')}% by volume"
    )
    return out


def run_book(cfg, *, parts: str | None = None, symbols=None, log=print) -> int:
    manifest = load_manifest(cfg)
    all_parts = part_paths(cfg)
    if not all_parts:
        log("book: no finished parts")
        return 1
    locs = (manifest or {}).get("locates")
    if locs is None:
        from lakekit.storage import read_marker

        locs = read_marker(all_parts[-1])["locates"]
    syms = symbols or tuple(cfg.targets)
    # book state carries across parts: only a contiguous prefix 0..k is usable
    idx = [int(p.stem.split("-")[1]) for p in all_parts]
    k = next((i for i, x in enumerate(idx) if x != i), len(idx))
    if k < len(all_parts):
        log(f"book: part {k:05d} is missing; only parts 0-{k - 1} are contiguous")
        all_parts = all_parts[:k]
        if not all_parts:
            return 1
    complete = manifest is not None and manifest.get("n_parts") == len(all_parts)
    if parts is None and not complete:
        k = len(all_parts) - 1
        parts = f"0-{k}"
        log(f"book: manifest incomplete -> partial run over parts {parts} (scratch only)")
    if parts is not None:
        lo, hi = parse_range(parts)
        if lo != 0:
            raise ValueError("book state carries across parts: a range must start at part 0")
        use = all_parts[: hi + 1]
        full = complete and hi == len(all_parts) - 1
    else:
        use, full = all_parts, True
    if full:
        out_dir = Path(cfg.root)
        rng = f"0-{len(all_parts) - 1}"
    else:
        rng = f"0-{len(use) - 1}"
        out_dir = Path(cfg.root) / "scratch" / "book" / f"parts={rng}"
    for sym in syms:
        if sym not in locs:
            log(f"book {sym}: no R message / locate in this file; skipped")
            continue
        if full and symbol_done(cfg, sym, manifest):
            log(f"book {sym}: skipped (final marker covers parts {rng})")
            continue
        stats = run_symbol(cfg, sym, int(locs[sym]), use, out_dir, log=log)
        stats["parts"] = rng
        stats["total_messages"] = manifest["total_messages"] if full else None
        if full:
            write_raw_json(stats, book_run_marker(cfg, sym), overwrite=True)
        else:
            p = out_dir / "book_runs" / f"symbol={sym}" / "run.json"
            write_raw_json(stats, p, overwrite=True)
    return 0


def book_rate_probe(cfg, *, write: bool = True) -> int:
    """Rate (d): replay part 0 for every target into a throwaway scratch dir."""
    all_parts = part_paths(cfg)
    manifest = load_manifest(cfg)
    if not all_parts:
        print("no parts")
        return 1
    from lakekit.storage import read_marker

    locs = read_marker(all_parts[0])["locates"]
    out_dir = Path(cfg.root) / "scratch" / "book_probe"
    t0 = time.perf_counter()
    n = 0
    for sym, loc in locs.items():
        st = run_symbol(cfg, sym, int(loc), all_parts[:1], out_dir, log=lambda *_: None)
        n += st["messages"]
    el = time.perf_counter() - t0
    rate = n / el
    rss = peak_rss_mb()
    total_target = sum(read_marker(p)["n_target_messages"] for p in all_parts)
    proj = total_target / rate / 60
    shutil.rmtree(out_dir, ignore_errors=True)
    line = (
        f"rate (d) book: {rate:,.0f} msg/s over {n:,} target messages of part 0 (all 7 symbols, "
        f"incl. Parquet writes), peak RSS {rss:.0f} MB; target messages in "
        f"{len(all_parts)} parts {'(manifest complete)' if manifest else '(so far)'}: "
        f"{total_target:,} -> projected full-day book {proj:.1f} min"
    )
    print(line)
    if write:
        with open("benchmarks/parse_rate.md", "a") as fh:
            fh.write(f"## Book rate (d) (2026-12-19)\n\n{line}\n\n")
        with open("CLAUDE.md", "a") as fh:
            fh.write(f"- Book {line} (obl probe --book, 2026-12-19).\n")
    return 0

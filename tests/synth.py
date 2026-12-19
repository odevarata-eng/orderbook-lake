"""Synthetic ITCH day for tests: 3 symbols (2 targets + 1 non-target), valid book flow.

Messages are packed with ``struct`` per PLAN section 4.1 (independent of spec.py's tables).
"""

from __future__ import annotations

import random
import struct

H = 3600 * 10**9
M = 60 * 10**9


def hdr(t: str, loc: int, ts: int) -> bytes:
    return t.encode() + struct.pack(">HH", loc, 0) + ts.to_bytes(6, "big")


def frame(msg: bytes) -> bytes:
    return len(msg).to_bytes(2, "big") + msg


def stock(s: str) -> bytes:
    return s.encode().ljust(8)


def S(code: str, ts: int) -> bytes:
    return frame(hdr("S", 0, ts) + code.encode())


def R(loc: int, sym: str, cat: str = "Q", ts: int = 1) -> bytes:
    body = stock(sym) + cat.encode() + b"N" + struct.pack(">I", 100) + b"NCZ PN 1N"
    body += struct.pack(">I", 0) + b" "
    return frame(hdr("R", loc, ts) + body)


def A2(loc, ts, ref, side, shares, sym, px) -> bytes:
    return frame(
        hdr("A", loc, ts)
        + struct.pack(">Q", ref)
        + side.encode()
        + struct.pack(">I", shares)
        + stock(sym)
        + struct.pack(">I", px)
    )


def E(loc, ts, ref, shares, match) -> bytes:
    return frame(hdr("E", loc, ts) + struct.pack(">QIQ", ref, shares, match))


def C(loc, ts, ref, shares, match, printable, px) -> bytes:
    return frame(
        hdr("C", loc, ts)
        + struct.pack(">QIQ", ref, shares, match)
        + printable.encode()
        + struct.pack(">I", px)
    )


def X(loc, ts, ref, shares) -> bytes:
    return frame(hdr("X", loc, ts) + struct.pack(">QI", ref, shares))


def D(loc, ts, ref) -> bytes:
    return frame(hdr("D", loc, ts) + struct.pack(">Q", ref))


def U(loc, ts, old, new, shares, px) -> bytes:
    return frame(hdr("U", loc, ts) + struct.pack(">QQII", old, new, shares, px))


def P(loc, ts, sym, shares, px, match, side="B", ref=0) -> bytes:
    return frame(
        hdr("P", loc, ts)
        + struct.pack(">Q", ref)
        + side.encode()
        + struct.pack(">I", shares)
        + stock(sym)
        + struct.pack(">IQ", px, match)
    )


def Q(loc, ts, sym, shares, px, match, cross_type) -> bytes:
    return frame(
        hdr("Q", loc, ts)
        + struct.pack(">Q", shares)
        + stock(sym)
        + struct.pack(">IQ", px, match)
        + cross_type.encode()
    )


def B(loc, ts, match) -> bytes:
    return frame(hdr("B", loc, ts) + struct.pack(">Q", match))


def I(loc, ts, sym, paired, imb, direction, far, near, ref, cross_type="C") -> bytes:  # noqa: E743
    return frame(
        hdr("I", loc, ts)
        + struct.pack(">QQ", paired, imb)
        + direction.encode()
        + stock(sym)
        + struct.pack(">III", far, near, ref)
        + cross_type.encode()
        + b" "
    )


SYMS = {1: ("AAPL", "Q", 1_652_500), 2: ("SPY", "P", 2_675_800), 3: ("ZZZZ", "Q", 100_000)}


def build_day(n_events: int = 1000, seed: int = 7) -> bytes:
    """A valid day: S O,S,Q,...,M,E,C; R for 3 symbols; adds/execs/cancels/deletes/replaces,
    hidden trades, an opening and closing cross (with matching printable-N executions), NOII,
    and one broken trade. Book flow never violates an invariant."""
    rnd = random.Random(seed)
    out = [S("O", 3 * H), R(1, "AAPL", "Q", 3 * H + 1), R(2, "SPY", "P", 3 * H + 2)]
    out.append(R(3, "ZZZZ", "Q", 3 * H + 3))
    out.append(S("S", 4 * H))
    ts = 4 * H + 1000
    live: dict[int, dict[int, list]] = {1: {}, 2: {}, 3: {}}  # loc -> ref -> [side, px, rem]
    ref = 100
    match = 1000
    first_match: int | None = None

    def step():
        nonlocal ts
        ts += rnd.randint(1, 20) * 10**7  # 10-200 ms
        return ts

    def add(loc, side=None):
        nonlocal ref
        sym, _, mid = SYMS[loc]
        side = side or rnd.choice("BS")
        px = mid - rnd.randint(1, 50) * 100 if side == "B" else mid + rnd.randint(1, 50) * 100
        sh = rnd.choice([100, 200, 300, 50, 500])
        ref += 1
        live[loc][ref] = [side, px, sh]
        return A2(loc, step(), ref, side, sh, sym, px)

    for _ in range(n_events // 2):
        out.append(add(rnd.choice([1, 2, 3])))
    # opening cross at 09:30 for AAPL: an order executed (printable N) + Q
    ts = max(ts, 9 * H + 30 * M - 10**9)
    out.append(S("Q", 9 * H + 30 * M))
    ts = 9 * H + 30 * M + 5
    open_ref = next(r for r, o in live[1].items() if o[2] >= 100)
    o = live[1][open_ref]
    match += 1
    out.append(C(1, ts, open_ref, 100, match, "N", 1_652_400))
    o[2] -= 100
    if o[2] == 0:
        del live[1][open_ref]
    match += 1
    out.append(Q(1, ts, "AAPL", 100, 1_652_400, match, "O"))
    for _ in range(n_events // 2):
        loc = rnd.choice([1, 2, 3])
        book = live[loc]
        r = rnd.random()
        sym = SYMS[loc][0]
        if not book or r < 0.3:
            out.append(add(loc))
            continue
        oref = rnd.choice(list(book))
        side, px, rem = book[oref]
        if r < 0.45:
            sh = rnd.randint(1, rem)
            match += 1
            first_match = first_match or (match if loc == 1 else None)
            out.append(E(loc, step(), oref, sh, match))
            book[oref][2] -= sh
        elif r < 0.5:
            sh = rnd.randint(1, rem)
            match += 1
            out.append(C(loc, step(), oref, sh, match, rnd.choice("YN"), px + 1))
            book[oref][2] -= sh
        elif r < 0.65:
            sh = rnd.randint(1, rem)
            out.append(X(loc, step(), oref, sh))
            book[oref][2] -= sh
        elif r < 0.8:
            out.append(D(loc, step(), oref))
            book[oref][2] = 0
        elif r < 0.92:
            ref += 1
            newpx = px + rnd.choice([-100, 100])
            sh = rnd.choice([100, 200])
            out.append(U(loc, step(), oref, ref, sh, newpx))
            del book[oref]
            book[ref] = [side, newpx, sh]
            continue
        else:
            match += 1
            out.append(P(loc, step(), sym, 100, SYMS[loc][2], match))
            continue
        if book[oref][2] == 0:
            del book[oref]
    if first_match is not None:
        out.append(B(1, step(), first_match))
    # closing: NOII then cross at 16:00 for AAPL
    out.append(I(1, 15 * H + 50 * M, "AAPL", 1000, 200, "B", 1_652_000, 1_652_400, 1_652_500))
    out.append(I(1, 15 * H + 59 * M, "AAPL", 1200, 0, "O", 1_652_500, 1_652_500, 1_652_500))
    close_ref = next((r for r, o in live[1].items() if o[2] >= 100), None)
    ts = 16 * H
    if close_ref is not None:
        match += 1
        out.append(C(1, ts, close_ref, 100, match, "N", 1_652_500))
        live[1][close_ref][2] -= 100
        if live[1][close_ref][2] == 0:
            del live[1][close_ref]
        match += 1
        out.append(Q(1, ts, "AAPL", 100, 1_652_500, match, "C"))
    out.append(S("M", 16 * H + 5))
    out.append(S("E", 20 * H))
    out.append(S("C", 20 * H + 5 * M))
    return b"".join(out)

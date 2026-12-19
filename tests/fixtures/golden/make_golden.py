"""Hand-pack one golden ITCH message per core type (+ expected decode JSON).

Run from the repo root: ``uv run python tests/fixtures/golden/make_golden.py``.
Bytes are packed field by field with ``struct`` from the PLAN section 4.1 layout, written
independently of ``src/obl/itch/spec.py`` so a mistyped spec cannot pass its own test.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
MIDNIGHT_NS = 1548824400 * 10**9  # 2019-01-30 00:00 America/New_York = 05:00Z
T0930 = 34_200_000_000_000


def hdr(t: str, locate: int, tracking: int, ts: int) -> bytes:
    return t.encode() + struct.pack(">HH", locate, tracking) + ts.to_bytes(6, "big")


def base(t, locate, tracking, ts):
    return {
        "msg_type": t,
        "stock_locate": locate,
        "tracking": tracking,
        "ts_since_midnight_ns": ts,
        "ts_ns": MIDNIGHT_NS + ts,
    }


def stock(s: str) -> bytes:
    return s.encode().ljust(8)


CASES = {}

# S: start of market hours at 09:30:00.000000123
ts = T0930 + 123
CASES["S"] = (hdr("S", 0, 0, ts) + b"Q", {**base("S", 0, 0, ts), "event_code": "Q"})

ts = 3 * 3600 * 10**9 + 5
CASES["R"] = (
    hdr("R", 13, 0, ts)
    + stock("AAPL")
    + b"Q"
    + b"N"
    + struct.pack(">I", 100)
    + b"N"
    + b"C"
    + b"Z "
    + b"P"
    + b"N"
    + b" "
    + b"1"
    + b"N"
    + struct.pack(">I", 0)
    + b" ",
    {
        **base("R", 13, 0, ts),
        "stock": "AAPL",
        "market_category": "Q",
        "financial_status": "N",
        "round_lot_size": 100,
        "round_lots_only": "N",
        "issue_classification": "C",
        "issue_subtype": "Z",
        "authenticity": "P",
        "short_sale_threshold": "N",
        "ipo_flag": "",
        "luld_ref_price_tier": "1",
        "etp_flag": "N",
        "etp_leverage_factor": 0,
        "inverse_indicator": "",
    },
)

ts = 4 * 3600 * 10**9
CASES["H"] = (
    hdr("H", 13, 2, ts) + stock("AAPL") + b"T" + b" " + b"    ",
    {
        **base("H", 13, 2, ts),
        "stock": "AAPL",
        "trading_state": "T",
        "reserved": "",
        "reason": "",
    },
)

# A: the PLAN section 4.2 known-answer bytes, verbatim.
CASES["A"] = (
    bytes.fromhex(
        "41 0001 0000 1f1aced9f000 0000000000000001 42 00000064 4141504c20202020 00193714"
    ),
    {
        "msg_type": "A",
        "stock_locate": 1,
        "tracking": 0,
        "ts_since_midnight_ns": 34200000000000,
        "ts_ns": 1548858600000000000,
        "order_ref": 1,
        "side": "B",
        "shares": 100,
        "stock": "AAPL",
        "price_e4": 1652500,
    },
)

ts = T0930 + 1_000
CASES["F"] = (
    hdr("F", 13, 1, ts)
    + struct.pack(">Q", 2**40 + 7)
    + b"S"
    + struct.pack(">I", 250)
    + stock("SPY")
    + struct.pack(">I", 2675800)
    + b"NITE",
    {
        **base("F", 13, 1, ts),
        "order_ref": 2**40 + 7,
        "side": "S",
        "shares": 250,
        "stock": "SPY",
        "price_e4": 2675800,
        "attribution": "NITE",
    },
)

ts = T0930 + 2_000
CASES["E"] = (
    hdr("E", 13, 3, ts) + struct.pack(">QIQ", 1, 40, 7),
    {**base("E", 13, 3, ts), "order_ref": 1, "executed_shares": 40, "match_number": 7},
)

ts = T0930 + 3_000
CASES["C"] = (
    hdr("C", 13, 3, ts) + struct.pack(">QIQ", 2, 50, 8) + b"N" + struct.pack(">I", 1652900),
    {
        **base("C", 13, 3, ts),
        "order_ref": 2,
        "executed_shares": 50,
        "match_number": 8,
        "printable": "N",
        "execution_price_e4": 1652900,
    },
)

ts = T0930 + 4_000
CASES["X"] = (
    hdr("X", 13, 4, ts) + struct.pack(">QI", 2, 50),
    {**base("X", 13, 4, ts), "order_ref": 2, "cancelled_shares": 50},
)

ts = T0930 + 5_000
CASES["D"] = (hdr("D", 13, 5, ts) + struct.pack(">Q", 3), {**base("D", 13, 5, ts), "order_ref": 3})

ts = T0930 + 6_000
CASES["U"] = (
    hdr("U", 13, 6, ts) + struct.pack(">QQII", 1, 3, 80, 1652600),
    {
        **base("U", 13, 6, ts),
        "original_order_ref": 1,
        "new_order_ref": 3,
        "shares": 80,
        "price_e4": 1652600,
    },
)

ts = T0930 + 7_000
CASES["P"] = (
    hdr("P", 13, 7, ts)
    + struct.pack(">Q", 0)
    + b"B"
    + struct.pack(">I", 300)
    + stock("AAPL")
    + struct.pack(">IQ", 1652800, 9),
    {
        **base("P", 13, 7, ts),
        "order_ref": 0,
        "side": "B",
        "shares": 300,
        "stock": "AAPL",
        "price_e4": 1652800,
        "match_number": 9,
    },
)

ts = 16 * 3600 * 10**9
CASES["Q"] = (
    hdr("Q", 13, 8, ts)
    + struct.pack(">Q", 1_234_567)
    + stock("AAPL")
    + struct.pack(">IQ", 1652500, 10)
    + b"C",
    {
        **base("Q", 13, 8, ts),
        "shares": 1234567,
        "stock": "AAPL",
        "cross_price_e4": 1652500,
        "match_number": 10,
        "cross_type": "C",
    },
)

ts = T0930 + 8_000
CASES["B"] = (
    hdr("B", 13, 9, ts) + struct.pack(">Q", 7),
    {**base("B", 13, 9, ts), "match_number": 7},
)

ts = 15 * 3600 * 10**9 + 50 * 60 * 10**9
CASES["I"] = (
    hdr("I", 13, 10, ts)
    + struct.pack(">QQ", 500_000, 12_345)
    + b"B"
    + stock("AAPL")
    + struct.pack(">III", 1650000, 1652000, 1652500)
    + b"C"
    + b"1",
    {
        **base("I", 13, 10, ts),
        "paired_shares": 500000,
        "imbalance_shares": 12345,
        "imbalance_direction": "B",
        "stock": "AAPL",
        "far_price_e4": 1650000,
        "near_price_e4": 1652000,
        "current_ref_price_e4": 1652500,
        "cross_type": "C",
        "price_variation_indicator": "1",
    },
)


def main() -> None:
    for t, (msg, expected) in CASES.items():
        (HERE / f"{t}.bin").write_bytes(len(msg).to_bytes(2, "big") + msg)
        (HERE / f"{t}.json").write_text(json.dumps(expected, indent=1, sort_keys=True) + "\n")
    print(f"wrote {len(CASES)} golden messages to {HERE}")


if __name__ == "__main__":
    main()

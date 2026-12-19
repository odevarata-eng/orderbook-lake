"""ITCH 5.0 message layouts: the single source of truth (PLAN section 4.1).

Every message is ``[2-byte length][message]``; the length excludes itself. The first 11 bytes
of every message are the common header ``type(1) locate(2) tracking(2) timestamp(6)``.
All integers are big-endian unsigned. ``Price(4)`` fields are named ``*_e4`` (1/10,000 $ - the
lake's house unit, no conversion); ``Price(8)`` fields are ``*_e8``.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

HEADER_FMT = ">cHH6s"
HEADER_FIELDS = ("msg_type", "stock_locate", "tracking", "ts_since_midnight_ns")
HEADER_LEN = 11


@dataclass(frozen=True)
class MessageSpec:
    type_char: str
    name: str
    length: int
    body: tuple[tuple[str, str], ...]  # (field name, struct code)
    core: bool

    @property
    def fmt(self) -> str:
        return HEADER_FMT + "".join(code for _, code in self.body)

    @property
    def fields(self) -> tuple[str, ...]:
        return HEADER_FIELDS + tuple(name for name, _ in self.body)

    @property
    def struct(self) -> struct.Struct:
        return struct.Struct(self.fmt)


def _s(t, name, length, body, core=True):
    return MessageSpec(t, name, length, tuple(body), core)


_SPECS = [
    _s("S", "System Event", 12, [("event_code", "c")]),
    _s(
        "R",
        "Stock Directory",
        39,
        [
            ("stock", "8s"),
            ("market_category", "c"),
            ("financial_status", "c"),
            ("round_lot_size", "I"),
            ("round_lots_only", "c"),
            ("issue_classification", "c"),
            ("issue_subtype", "2s"),
            ("authenticity", "c"),
            ("short_sale_threshold", "c"),
            ("ipo_flag", "c"),
            ("luld_ref_price_tier", "c"),
            ("etp_flag", "c"),
            ("etp_leverage_factor", "I"),
            ("inverse_indicator", "c"),
        ],
    ),
    _s(
        "H",
        "Stock Trading Action",
        25,
        [("stock", "8s"), ("trading_state", "c"), ("reserved", "c"), ("reason", "4s")],
    ),
    _s(
        "A",
        "Add Order",
        36,
        [
            ("order_ref", "Q"),
            ("side", "c"),
            ("shares", "I"),
            ("stock", "8s"),
            ("price_e4", "I"),
        ],
    ),
    _s(
        "F",
        "Add Order with MPID",
        40,
        [
            ("order_ref", "Q"),
            ("side", "c"),
            ("shares", "I"),
            ("stock", "8s"),
            ("price_e4", "I"),
            ("attribution", "4s"),
        ],
    ),
    _s(
        "E",
        "Order Executed",
        31,
        [("order_ref", "Q"), ("executed_shares", "I"), ("match_number", "Q")],
    ),
    _s(
        "C",
        "Order Executed with Price",
        36,
        [
            ("order_ref", "Q"),
            ("executed_shares", "I"),
            ("match_number", "Q"),
            ("printable", "c"),
            ("execution_price_e4", "I"),
        ],
    ),
    _s("X", "Order Cancel", 23, [("order_ref", "Q"), ("cancelled_shares", "I")]),
    _s("D", "Order Delete", 19, [("order_ref", "Q")]),
    _s(
        "U",
        "Order Replace",
        35,
        [
            ("original_order_ref", "Q"),
            ("new_order_ref", "Q"),
            ("shares", "I"),
            ("price_e4", "I"),
        ],
    ),
    _s(
        "P",
        "Trade (non-cross)",
        44,
        [
            ("order_ref", "Q"),
            ("side", "c"),
            ("shares", "I"),
            ("stock", "8s"),
            ("price_e4", "I"),
            ("match_number", "Q"),
        ],
    ),
    _s(
        "Q",
        "Cross Trade",
        40,
        [
            ("shares", "Q"),
            ("stock", "8s"),
            ("cross_price_e4", "I"),
            ("match_number", "Q"),
            ("cross_type", "c"),
        ],
    ),
    _s("B", "Broken Trade", 19, [("match_number", "Q")]),
    _s(
        "I",
        "NOII",
        50,
        [
            ("paired_shares", "Q"),
            ("imbalance_shares", "Q"),
            ("imbalance_direction", "c"),
            ("stock", "8s"),
            ("far_price_e4", "I"),
            ("near_price_e4", "I"),
            ("current_ref_price_e4", "I"),
            ("cross_type", "c"),
            ("price_variation_indicator", "c"),
        ],
    ),
    _s("Y", "Reg SHO Restriction", 20, [("stock", "8s"), ("reg_sho_action", "c")], core=False),
    _s(
        "L",
        "Market Participant Position",
        26,
        [
            ("mpid", "4s"),
            ("stock", "8s"),
            ("primary_market_maker", "c"),
            ("market_maker_mode", "c"),
            ("market_participant_state", "c"),
        ],
        core=False,
    ),
    _s(
        "V",
        "MWCB Decline Level",
        35,
        [("level1_e8", "Q"), ("level2_e8", "Q"), ("level3_e8", "Q")],
        core=False,
    ),
    _s("W", "MWCB Status", 12, [("breached_level", "c")], core=False),
    _s(
        "K",
        "IPO Quoting Period",
        28,
        [
            ("stock", "8s"),
            ("ipo_release_time", "I"),
            ("ipo_release_qualifier", "c"),
            ("ipo_price_e4", "I"),
        ],
        core=False,
    ),
    _s(
        "J",
        "LULD Auction Collar",
        35,
        [
            ("stock", "8s"),
            ("ref_price_e4", "I"),
            ("upper_price_e4", "I"),
            ("lower_price_e4", "I"),
            ("extension", "I"),
        ],
        core=False,
    ),
    _s(
        "h",
        "Operational Halt",
        21,
        [("stock", "8s"), ("market_code", "c"), ("operational_halt_action", "c")],
        core=False,
    ),
    _s("N", "RPII", 20, [("stock", "8s"), ("interest_flag", "c")], core=False),
]

MESSAGE_SPECS: dict[str, MessageSpec] = {s.type_char: s for s in _SPECS}
BY_BYTE: dict[int, MessageSpec] = {ord(s.type_char): s for s in _SPECS}
CORE_TYPES = tuple(s.type_char for s in _SPECS if s.core)

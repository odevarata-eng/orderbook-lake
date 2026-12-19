import json
from pathlib import Path

import numpy as np
import pytest

from obl.itch.decode import day_midnight_ns, decode, decode_array, to_utc_ns
from obl.itch.spec import BY_BYTE, CORE_TYPES

FIX = Path(__file__).parent / "fixtures"
MIDNIGHT = day_midnight_ns("2019-01-30", "America/New_York")


def load(kind, t):
    raw = (FIX / kind / f"{t}.bin").read_bytes()
    assert int.from_bytes(raw[:2], "big") == len(raw) - 2
    return raw[2:], json.loads((FIX / kind / f"{t}.json").read_text())


def test_midnight_anchor_known_answer():
    assert MIDNIGHT == 1548824400 * 10**9
    assert to_utc_ns(34_200_000_000_000, MIDNIGHT) == 1548858600000000000


@pytest.mark.parametrize("t", CORE_TYPES)
def test_golden_decodes_exactly(t):
    msg, expected = load("golden", t)
    assert decode(msg, MIDNIGHT) == expected


def test_add_order_known_answer():
    msg, _ = load("golden", "A")
    d = decode(msg, MIDNIGHT)
    assert d["price_e4"] == 1652500
    assert d["ts_ns"] == 1548858600000000000


def test_unknown_type_never_raises():
    assert decode(b"Z\x00\x01") == {"msg_type": "unknown:5a", "length": 3}
    assert decode(b"A\x00")["msg_type"] == "bad_length:A"


@pytest.mark.parametrize("t", CORE_TYPES)
def test_vectorised_decode_matches_scalar(t):
    msg, expected = load("golden", t)
    spec = BY_BYTE[msg[0]]
    raw = np.frombuffer(msg * 3, dtype=np.uint8).reshape(3, -1)
    df = decode_array(spec, raw, np.array([5, 6, 7]), MIDNIGHT)
    row = df.row(1, named=True)
    assert row.pop("seq") == 6
    for k, v in expected.items():
        if k != "msg_type":  # implied by the msg_type= partition in clean/itch_messages
            assert row[k] == v, k


REAL = sorted(p.stem for p in (FIX / "real").glob("*.bin"))


@pytest.mark.parametrize("t", REAL)
def test_real_fixture_decodes(t):
    msg, expected = load("real", t)
    assert decode(msg, MIDNIGHT) == expected

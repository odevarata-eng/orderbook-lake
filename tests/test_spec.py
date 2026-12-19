import struct

import pytest

from obl.itch.spec import CORE_TYPES, MESSAGE_SPECS

SIZES = {"c": 1, "H": 2, "I": 4, "Q": 8}


def test_22_types():
    assert len(MESSAGE_SPECS) == 22
    assert set(CORE_TYPES) == set("SRHAFECXDUPQBI")


@pytest.mark.parametrize("t", sorted(MESSAGE_SPECS))
def test_layout_lengths(t):
    spec = MESSAGE_SPECS[t]
    body = sum(SIZES.get(c, int(c[:-1]) if c.endswith("s") else 0) for _, c in spec.body)
    assert 11 + body == spec.length
    assert struct.calcsize(spec.fmt) == spec.length
    assert len(spec.fields) == len(set(spec.fields))


def test_price_field_naming():
    for spec in MESSAGE_SPECS.values():
        for name, _ in spec.body:
            if "price" in name and not name.endswith(("indicator", "tier")):
                assert name.endswith(("_e4", "_e8")), (spec.type_char, name)
    assert {n for n, _ in MESSAGE_SPECS["V"].body} == {"level1_e8", "level2_e8", "level3_e8"}

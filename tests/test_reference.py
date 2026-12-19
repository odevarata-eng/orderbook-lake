import json
from fractions import Fraction

import polars as pl

from conftest import make_lake
from obl.reference import build_rows, float_to_e4, run_reference, split_factor_after

DAY = "2019-01-30"
TS = 1548858600  # 2019-01-30 14:30Z


def day_json(close, open_, volume, ts=TS):
    q = {"close": [close], "open": [open_], "volume": [volume]}
    return {"chart": {"result": [{"timestamp": [ts], "indicators": {"quote": [q]}}]}}


def splits_json(*events):
    ev = {str(d): {"date": d, "numerator": n, "denominator": m} for d, n, m in events}
    return {"chart": {"result": [{"events": {"splits": ev}}]}}


def test_float_rounding_is_explicit():
    assert float_to_e4(41.3125) == (413125, "")
    e4, note = float_to_e4(106.37999725341797)
    assert e4 == 1063800 and "rounded to 106.3800" in note


def test_4_to_1_split_multiplies_close_divides_volume():
    row, q = build_rows(
        "AAPL", day_json(41.3125, 40.8125, 244439200), splits_json((1598880600, 4, 1)), DAY, 1
    )
    assert q is None
    assert row["split_factor"] == 4.0
    assert row["close_unadj_e4"] == 1652500
    assert row["open_unadj_e4"] == 1632500
    assert row["volume_unadj"] == 61109800


def test_1_to_8_reverse_split():
    row, _ = build_rows(
        "USO", day_json(91.2, 90.72, 2582500), splits_json((1588167000, 1, 8)), DAY, 1
    )
    assert row["split_factor"] == 0.125
    assert row["close_unadj_e4"] == 114000
    assert row["volume_unadj"] == 2582500 * 8


def test_split_before_the_day_is_ignored():
    assert split_factor_after(
        {"a": {"date": TS - 86400 * 30, "numerator": 2, "denominator": 1}}, DAY
    ) == Fraction(1)


def test_non_integer_unadjust_is_noted_not_silent():
    row, _ = build_rows("X", day_json(10.0, 10.0, 1001), splits_json((1598880600, 4, 1)), DAY, 1)
    assert "volume_unadj not an integer" in row["note"]


def test_missing_date_goes_to_quarantine():
    row, q = build_rows("AAPL", day_json(1.0, 1.0, 1, ts=TS + 86400), splits_json(), DAY, 1)
    assert row is None and q["reason"] == "MISSING_DATE"


def test_run_reference_from_fixture_files(tmp_path):
    cfg = make_lake(tmp_path, split=False, targets=("AAPL", "SPY"))
    raw = tmp_path / "ref"
    raw.mkdir()
    (raw / "yahoo_chart_AAPL_day.json").write_text(json.dumps(day_json(41.3125, 40.8125, 400)))
    (raw / "yahoo_chart_AAPL_splits.json").write_text(json.dumps(splits_json((1598880600, 4, 1))))
    (raw / "yahoo_chart_SPY_day.json").write_text(json.dumps(day_json(1.0, 1.0, 1, TS + 86400)))
    (raw / "yahoo_chart_SPY_splits.json").write_text(json.dumps(splits_json()))
    run_reference(cfg, raw_dir=raw, log=lambda *_: None)
    ref = pl.read_parquet(
        next((tmp_path / "lake" / "clean" / "reference_daily").rglob("*.parquet"))
    )
    assert ref["symbol"].to_list() == ["AAPL"] and ref["close_unadj_e4"][0] == 1652500
    qp = next((tmp_path / "lake" / "quarantine" / "reference_daily").rglob("*.parquet"))
    assert pl.read_parquet(qp)["reason"].to_list() == ["MISSING_DATE"]

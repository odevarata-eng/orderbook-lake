from pathlib import Path

import polars as pl

from conftest import make_lake
from lakekit.storage import read_raw_json
from obl.book.derive import (
    BBO_SCHEMA,
    MBO_SCHEMA,
    TRADES_SCHEMA,
    book_run_marker,
    run_book,
    symbol_done,
)
from obl.itch.decode import decode_parts
from obl.itch.split import load_manifest, part_paths

QUIET = dict(log=lambda *_: None)


def read(cfg, layer, table, sym=None, base=None):
    base = Path(base or cfg.root)
    pat = f"symbol={sym}/*.parquet" if sym else "*/*.parquet"
    files = sorted((base / layer / table).glob(pat))
    return pl.read_parquet(files) if files else None


def test_end_to_end_tables(lake):
    decode_parts(lake, **QUIET)
    assert run_book(lake, **QUIET) == 0
    mbo = read(lake, "final", "mbo_events", "AAPL")
    tr = read(lake, "final", "trades", "AAPL")
    bbo = read(lake, "final", "bbo", "AAPL")
    assert dict(mbo.schema) == MBO_SCHEMA
    assert dict(tr.schema) == TRADES_SCHEMA
    assert dict(bbo.schema) == BBO_SCHEMA
    assert mbo["seq"].is_sorted() and (mbo["ts_ns"] > 1548824400 * 10**9).all()
    run = read_raw_json(book_run_marker(lake, "AAPL"))
    assert run["conservation"]["identity_ok"] and run["anomalies"] == {}
    assert run["max_level_drift"] == 0
    assert set(tr["trade_type"]) >= {"lit", "open_cross", "close_cross"}
    assert tr.filter(pl.col("broken")).height == 1
    # bbo: one row per change of the top of book
    key = ["bid_px_e4", "bid_sz", "ask_px_e4", "ask_sz"]
    assert bbo.select(key).with_columns(pl.all().fill_null(0)).is_duplicated().sum() >= 0
    same = bbo.select(key).fill_null(0)
    assert (
        (same != same.shift(1))
        .fill_null(True)
        .select(pl.any_horizontal(pl.all()))
        .to_series()
        .all()
    )
    # decoded clean layer: one row per kept message
    clean = sum(
        pl.read_parquet(p).height
        for p in Path(lake.root, "clean", "itch_messages").rglob("*.parquet")
    )
    from lakekit.storage import read_marker

    assert clean == sum(read_marker(p)["n_target_messages"] for p in part_paths(lake))


def test_rows_in_equal_mbo_plus_quarantine(lake):
    run_book(lake, **QUIET)
    for sym in ("AAPL", "SPY"):
        run = read_raw_json(book_run_marker(lake, sym))
        assert run["book_messages"] == run["mbo_msgs"] + run["q_only"]
        assert run["rows"]["mbo_events"] == run["mbo_msgs"] + run["replace_in_rows"]


def test_rerun_full_range_is_skipped(lake):
    run_book(lake, **QUIET)
    p = book_run_marker(lake, "AAPL")
    before = p.stat().st_mtime_ns
    msgs = []
    run_book(lake, log=msgs.append)
    assert p.stat().st_mtime_ns == before
    assert all("skipped" in m for m in msgs)


def test_partial_range_writes_scratch_only(lake):
    n = len(part_paths(lake))
    assert n > 2
    run_book(lake, parts="0-1", **QUIET)
    assert not Path(lake.root, "final").exists()
    assert Path(lake.root, "scratch", "book", "parts=0-1", "final", "mbo_events").exists()
    assert not symbol_done(lake, "AAPL", load_manifest(lake))
    run_book(lake, **QUIET)  # the next full run rebuilds final/
    assert symbol_done(lake, "AAPL", load_manifest(lake))
    assert read_raw_json(book_run_marker(lake, "AAPL"))["parts"] == f"0-{n - 1}"


def test_marker_with_stale_range_is_not_done(lake):
    run_book(lake, **QUIET)
    m = load_manifest(lake)
    m["n_parts"] += 1
    assert not symbol_done(lake, "AAPL", m)


def test_small_flush_equals_single_flush(tmp_path):
    a = make_lake(tmp_path / "a" if (tmp_path / "a").mkdir() is None else None)
    b = make_lake(tmp_path / "b" if (tmp_path / "b").mkdir() is None else None, flush_rows=10)
    run_book(a, **QUIET)
    run_book(b, **QUIET)
    for layer, t in [("final", "mbo_events"), ("final", "trades"), ("final", "bbo")]:
        x = read(a, layer, t).drop("ingested_at_ns").sort("symbol", "seq")
        y = read(b, layer, t).drop("ingested_at_ns").sort("symbol", "seq")
        assert x.equals(y), t
    assert len(list(Path(b.root, "final", "mbo_events").rglob("*.parquet"))) > 2

from pathlib import Path

import polars as pl

from conftest import make_lake
from lakekit.storage import read_raw_json
from obl.book.book import ListSink, OrderBook
from obl.book.derive import book_run_marker, run_book


def fresh():
    sink = ListSink()
    book = OrderBook("AAPL", sink)
    book.system_event("Q")
    return book, sink


def test_odd_lot_bid_moves_bbo_not_roundlot_bbo():
    book, sink = fresh()
    book.add(1, 1, "A", 1, "B", 100, 1000)
    assert sink.bbo_rows[-1]["bid_px_e4"] == 1000
    assert sink.bbo_roundlot_rows[-1]["bid_px_e4"] == 1000
    n_rl = len(sink.bbo_roundlot_rows)
    book.add(2, 2, "A", 2, "B", 60, 1001)
    assert sink.bbo_rows[-1]["bid_px_e4"] == 1001
    assert len(sink.bbo_roundlot_rows) == n_rl  # round-lot top unchanged
    assert book.best_rl_bid() == 1000


def test_two_odd_lots_aggregate_to_a_round_lot_level():
    book, sink = fresh()
    book.add(1, 1, "A", 1, "S", 60, 1005)
    assert book.best_rl_ask() == 0
    book.add(2, 2, "A", 2, "S", 60, 1005)
    assert book.best_rl_ask() == 1005
    assert sink.bbo_roundlot_rows[-1]["ask_sz"] == 120
    book.cancel(3, 3, 1, 30)  # 90 left: below a round lot again
    assert book.best_rl_ask() == 0
    assert sink.bbo_roundlot_rows[-1]["ask_px_e4"] is None


def test_round_lot_size_comes_from_R(tmp_path):
    cfg = make_lake(tmp_path)
    run_book(cfg, log=lambda *_: None)
    run = read_raw_json(book_run_marker(cfg, "AAPL"))
    assert run["round_lot"] == 100
    tr = pl.read_parquet(sorted(Path(cfg.root, "final", "trades").rglob("*.parquet")))
    crosses = tr.filter(pl.col("trade_type").str.ends_with("cross"))
    assert crosses["odd_lot"].null_count() == crosses.height > 0
    others = tr.filter(~pl.col("trade_type").str.ends_with("cross"))
    assert (others["odd_lot"] == (others["shares"] < 100)).all()
    ol = run["odd_lot"]
    pt = others.filter(pl.col("printable") & (pl.col("symbol") == "AAPL"))
    assert ol["printed_trades"] == pt.height
    assert ol["odd_lot_trades"] == pt.filter(pl.col("shares") < 100).height
    rl = pl.read_parquet(sorted(Path(cfg.root, "final", "bbo_roundlot").rglob("*.parquet")))
    assert rl.height > 0

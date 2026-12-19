from obl.book.book import ListSink, OrderBook


def setup():
    sink = ListSink()
    book = OrderBook("AAPL", sink)
    book.system_event("Q")
    book.add(1, 10, "A", 1, "B", 100, 1000)
    book.execute(2, 11, 1, 30, 70)
    book.execute(3, 12, 1, 20, 71)
    return book, sink


def test_broken_trade_marks_the_right_row():
    book, sink = setup()
    book.broken_trade(4, 13, 71)
    rows = {r["match_number"]: r for r in sink.trade_rows}
    assert rows[71]["broken"] is True and rows[71]["broken_ts"] == 13
    assert rows[70]["broken"] is False and rows[70]["broken_ts"] is None


def test_corrected_volume_excludes_broken():
    book, _ = setup()
    book.broken_trade(4, 13, 70)
    assert book.printed_volume == 50
    assert book.printed_volume - book.broken_volume == 20


def test_orphan_broken_trade_is_quarantined():
    book, sink = setup()
    book.broken_trade(4, 13, 999)
    assert sink.anomaly_rows[-1]["reason"] == "ORPHAN_BROKEN_TRADE"
    assert all(not r["broken"] for r in sink.trade_rows)


def test_duplicate_match_number_flagged():
    book, sink = setup()
    book.hidden_trade(5, 14, 0, "B", 10, 1000, 70)
    assert sink.anomaly_rows[-1]["reason"] == "DUPLICATE_MATCH_NUMBER"


def test_two_legs_of_one_execution_share_a_match_number():
    """Real-file fact: a printable-N C leg followed at seq+1 by the printable E leg (same ts,
    price, shares, match) is one execution between two book orders, not a duplicate."""
    sink = ListSink()
    book = OrderBook("SPY", sink)
    book.system_event("Q")
    book.add(1, 10, "A", 1, "B", 100, 2650100)
    book.add(2, 11, "A", 2, "S", 100, 2650100)
    book.execute_px(3, 12, 2, 100, 266264, "N", 2650100)
    book.execute(4, 12, 1, 100, 266264)
    assert sink.anomaly_rows == [] and book.paired_match_legs == 1
    assert book.printed_volume == 100  # counted once
    # a non-adjacent repeat, or a second printable leg, is still a duplicate
    book.add(5, 13, "A", 3, "B", 100, 2650100)
    book.execute(6, 14, 3, 50, 266264)
    assert sink.anomaly_rows[-1]["reason"] == "DUPLICATE_MATCH_NUMBER"


def test_paired_leg_with_different_shares_is_a_duplicate():
    sink = ListSink()
    book = OrderBook("SPY", sink)
    book.add(1, 10, "A", 1, "B", 100, 1000)
    book.add(2, 11, "A", 2, "S", 100, 1000)
    book.execute_px(3, 12, 2, 100, 9, "N", 1000)
    book.execute(4, 12, 1, 60, 9)
    assert sink.anomaly_rows[-1]["reason"] == "DUPLICATE_MATCH_NUMBER"

import random

import pytest

from obl.book.book import ListSink, OrderBook

T = 34_200_000_000_000  # 09:30 ET in ns since midnight


def fresh():
    sink = ListSink()
    book = OrderBook("AAPL", sink)
    book.system_event("Q")
    return book, sink


def top(book):
    bb, ba = book.best_bid(), book.best_ask()
    return (
        (bb, book.bids[bb][0], book.bids[bb][1]) if bb else None,
        (ba, book.asks[ba][0], book.asks[ba][1]) if ba else None,
    )


def test_eleven_step_scenario():
    book, sink = fresh()
    # 1
    book.add(1, T + 1, "A", 1, "B", 100, 1652500)
    assert top(book) == ((1652500, 100, 1), None)
    assert book.check_levels() == 0
    # 2
    book.add(2, T + 2, "A", 2, "S", 200, 1653000)
    assert top(book) == ((1652500, 100, 1), (1653000, 200, 1))
    assert sink.bbo_rows[-1]["ask_px_e4"] - sink.bbo_rows[-1]["bid_px_e4"] == 500
    assert book.check_levels() == 0
    # 3
    book.execute(3, T + 3, 1, 40, 7)
    assert top(book)[0] == (1652500, 60, 1)
    tr = sink.trade_rows[-1]
    assert (tr["match_number"], tr["shares"], tr["price_e4"]) == (7, 40, 1652500)
    assert (tr["aggressor_side"], tr["trade_type"], tr["printable"]) == ("S", "lit", True)
    assert book.check_levels() == 0
    # 4
    book.cancel(4, T + 4, 2, 50)
    assert top(book)[1] == (1653000, 150, 1)
    assert book.check_levels() == 0
    # 5
    book.execute_px(5, T + 5, 2, 50, 8, "N", 1652900)
    assert top(book)[1] == (1653000, 100, 1)
    tr = sink.trade_rows[-1]
    assert (tr["match_number"], tr["shares"], tr["price_e4"]) == (8, 50, 1652900)
    assert tr["printable"] is False and tr["trade_type"] == "lit_px"
    assert book.printed_volume == 40  # printable N excluded
    assert book.check_levels() == 0
    # 6
    book.replace(6, T + 6, 1, 3, 80, 1652600)
    assert 1 not in book.orders
    assert book.orders[3] == ["B", 1652600, 80]
    assert top(book)[0] == (1652600, 80, 1)
    assert 1652500 not in book.bids
    assert [r["action"] for r in sink.mbo_rows[-2:]] == ["REPLACE_OUT", "REPLACE_IN"]
    assert book.check_levels() == 0
    # 7
    book.delete(7, T + 7, 3)
    assert top(book)[0] is None and 3 not in book.orders
    assert book.check_levels() == 0
    # 8
    n_bbo = len(sink.bbo_rows)
    book.hidden_trade(8, T + 8, 0, "B", 300, 1652800, 9)
    tr = sink.trade_rows[-1]
    assert (tr["trade_type"], tr["aggressor_side"], tr["shares"]) == ("hidden", "unknown", 300)
    assert len(sink.bbo_rows) == n_bbo and top(book)[1] == (1653000, 100, 1)
    # 9
    book.broken_trade(9, T + 9, 7)
    t7 = next(r for r in sink.trade_rows if r["match_number"] == 7)
    assert t7["broken"] is True and t7["broken_ts"] == T + 9
    assert book.printed_volume == 340
    assert book.printed_volume - book.broken_volume == 300
    # 10
    book.execute(10, T + 10, 99, 10, 11)
    assert sink.anomaly_rows[-1]["reason"] == "UNKNOWN_ORDER_REF"
    assert book.check_levels() == 0
    # 11
    book.cancel(11, T + 11, 2, 500)
    assert sink.anomaly_rows[-1]["reason"] == "OVER_CANCEL"
    assert 2 not in book.orders and top(book) == (None, None)
    assert book.check_levels() == 0
    c = book.conservation()
    assert c["added"] == 380
    assert (c["executed"], c["cancelled"], c["replaced_out"], c["deleted"], c["live"]) == (
        90,
        150,
        60,
        80,
        0,
    )
    assert c["identity_ok"] and c["requested_identity_ok"]
    assert (c["requested"], c["clamped"]) == (640, 400)
    assert book.anomaly_counts == {"UNKNOWN_ORDER_REF": 1, "OVER_CANCEL": 1}


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_random_valid_stream_levels_and_conservation(seed):
    rnd = random.Random(seed)
    book, sink = fresh()
    ref, match, ts = 0, 0, T
    for i in range(2000):
        ts += 1
        live = list(book.orders)
        r = rnd.random()
        if not live or r < 0.35:
            ref += 1
            side = rnd.choice("BS")
            px = 1_000_000 + (rnd.randint(-50, -1) if side == "B" else rnd.randint(1, 50)) * 100
            book.add(i, ts, "A", ref, side, rnd.randint(1, 500), px)
        else:
            o = rnd.choice(live)
            rem = book.orders[o][2]
            if r < 0.5:
                match += 1
                book.execute(i, ts, o, rnd.randint(1, rem), match)
            elif r < 0.6:
                match += 1
                book.execute_px(i, ts, o, rnd.randint(1, rem), match, rnd.choice("YN"), 999)
            elif r < 0.75:
                book.cancel(i, ts, o, rnd.randint(1, rem))
            elif r < 0.85:
                book.delete(i, ts, o)
            else:
                ref += 1
                side = book.orders[o][0]
                px = 1_000_000 + (rnd.randint(-50, -1) if side == "B" else rnd.randint(1, 50)) * 100
                book.replace(i, ts, o, ref, rnd.randint(1, 500), px)
        assert book.check_levels() == 0
    c = book.conservation()
    assert c["identity_ok"] and c["requested_identity_ok"] and c["clamped"] == 0
    assert sink.anomaly_rows == []
    assert book.mbo_msgs + book.q_only == 2000
    assert len(sink.mbo_rows) == book.mbo_msgs + book.replace_in_rows


def test_crossed_book_in_regular_session_is_flagged():
    book, sink = fresh()
    book.add(1, T, "A", 1, "S", 100, 1000)
    book.add(2, T + 1, "A", 2, "B", 100, 1001)
    assert sink.anomaly_rows[-1]["reason"] == "CROSSED_BOOK"
    assert book.crossed_regular == 1
    assert sink.bbo_rows[-1]["crossed"] is True


def test_crossed_outside_regular_counted_not_error_and_locked_counted():
    sink = ListSink()
    book = OrderBook("X", sink)  # pre-market
    book.add(1, 1, "A", 1, "S", 100, 1000)
    book.add(2, 2, "A", 2, "B", 100, 1000)
    assert book.locked_events == 1 and sink.bbo_rows[-1]["locked"] is True
    book.add(3, 3, "A", 3, "B", 100, 1001)
    assert book.crossed_other == 1 and book.crossed_regular == 0
    assert sink.anomaly_rows == []


def test_duplicate_add_and_dead_replaced_ref():
    book, sink = fresh()
    book.add(1, T, "A", 1, "B", 100, 1000)
    book.add(2, T, "A", 1, "B", 100, 1000)
    assert sink.anomaly_rows[-1]["reason"] == "DUPLICATE_ORDER_REF"
    book.replace(3, T, 1, 2, 100, 1001)
    book.cancel(4, T, 1, 10)  # old ref is dead after a replace
    assert sink.anomaly_rows[-1]["reason"] == "UNKNOWN_ORDER_REF"
    assert book.orders[2][0] == "B"  # side inherited


def test_over_execution_clamped():
    book, sink = fresh()
    book.add(1, T, "A", 1, "S", 100, 1000)
    book.execute(2, T, 1, 150, 5)
    assert sink.anomaly_rows[-1]["reason"] == "OVER_EXECUTION"
    assert sink.trade_rows[-1]["shares"] == 100
    c = book.conservation()
    assert c["clamped"] == 50 and c["identity_ok"] and c["requested_identity_ok"]


def test_non_monotonic_ts_flagged():
    book, sink = fresh()
    book.add(1, T + 10, "A", 1, "S", 100, 1000)
    book.add(2, T + 5, "A", 2, "S", 100, 1000)
    assert sink.anomaly_rows[-1]["reason"] == "NON_MONOTONIC_TS"


def test_cross_trade_never_touches_book_and_sessions():
    sink = ListSink()
    book = OrderBook("X", sink)
    book.add(1, 1, "A", 1, "B", 100, 1000)
    book.cross_trade(2, 2, 500, 1000, 1, "O")
    book.system_event("Q")
    book.cross_trade(3, 3, 0, 1000, 2, "C")
    book.system_event("M")
    book.hidden_trade(4, 4, 0, "B", 10, 1000, 3)
    assert [r["session"] for r in sink.trade_rows] == ["pre", "regular", "post"]
    assert [r["trade_type"] for r in sink.trade_rows] == ["open_cross", "close_cross", "hidden"]
    assert sink.trade_rows[1]["printable"] is False  # 0-share cross excluded from volume
    assert sink.trade_rows[0]["aggressor_side"] is None
    assert book.orders[1] == ["B", 1000, 100]
    assert book.printed_volume == 510

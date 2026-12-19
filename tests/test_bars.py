import polars as pl

from obl.bars import BARS_SCHEMA, bars_frame, half_even_div

T0 = 1548858600 * 10**9  # 09:30:00 ET in UTC ns
MIN = 60 * 10**9


def trades(rows):
    cols = ["seq", "ts_ns", "price_e4", "shares", "printable", "broken"]
    df = pl.DataFrame([dict(zip(cols, r, strict=True)) for r in rows])
    return df.with_columns(
        pl.lit("AAPL").alias("symbol"),
        pl.lit("regular").alias("session"),
        pl.lit("lit").alias("trade_type"),
    ).lazy()


def test_hand_computed_bars_and_vwap():
    t = trades(
        [
            (1, T0 + 1, 1000, 100, True, False),
            (2, T0 + 2, 1010, 300, True, False),
            (3, T0 + 3, 990, 50, True, True),  # broken -> dropped
            (4, T0 + 4, 2000, 70, False, False),  # printable N -> dropped
            (5, T0 + MIN + 5, 1005, 200, True, False),
            (6, T0 + MIN + 9, 1001, 200, True, False),
        ]
    )
    b = bars_frame(t)
    assert dict(b.schema) == BARS_SCHEMA
    assert b.select(
        "minute_start_ns",
        "open_e4",
        "high_e4",
        "low_e4",
        "close_e4",
        "volume",
        "n_trades",
        "vwap_e4",
    ).rows() == [
        (T0, 1000, 1010, 1000, 1010, 400, 2, 1008),  # (100000 + 303000) / 400 = 1007.5 -> 1008
        (T0 + MIN, 1005, 1005, 1001, 1001, 400, 2, 1003),  # 401200 / 400 = 1003
    ]


def test_empty_minutes_produce_no_row():
    t = trades([(1, T0, 1000, 100, True, False), (2, T0 + 5 * MIN, 1000, 100, True, False)])
    assert bars_frame(t).height == 2


def test_half_even_rounding():
    df = pl.DataFrame({"n": [5, 15, 7, -5], "d": [2, 2, 2, 2]})
    out = df.select(half_even_div(pl.col("n"), pl.col("d"))).to_series().to_list()
    assert out == [2, 8, 4, -2]

import polars as pl

from conftest import make_full_lake
from obl.auction import NOII_SCHEMA, diagnostics, run_auction
from obl.checks import Ctx
from synth import A2, H, I, M, Q, R, S

ET0 = 1548824400 * 10**9


def et(clock):
    h, m = map(int, clock.split(":"))
    return ET0 + (h * 60 + m) * 60 * 10**9


def noii_day() -> bytes:
    out = [
        S("O", 3 * H),
        R(1, "AAPL", "Q", 3 * H + 1),
        R(2, "SPY", "P", 3 * H + 2),
        S("S", 4 * H),
        A2(1, 5 * H, 1, "B", 100, "AAPL", 1000),
        S("Q", 9 * H + 30 * M),
    ]
    out += [
        I(1, 15 * H + 50 * M, "AAPL", 1000, 300, "B", 990, 1005, 1000),
        I(1, 15 * H + 55 * M, "AAPL", 1100, 100, "B", 995, 1002, 1000),
        I(1, 15 * H + 59 * M, "AAPL", 1200, 0, "O", 1000, 1000, 1000),
        I(2, 15 * H + 59 * M, "SPY", 5, 0, "O", 1, 1, 1),
        Q(1, 16 * H, "AAPL", 1250, 1000, 9, "C"),
        S("M", 16 * H + 1),
        S("E", 20 * H),
        S("C", 20 * H + 5 * M),
    ]
    return b"".join(out)


def test_noii_close_table_and_convergence(tmp_path):
    cfg = make_full_lake(tmp_path, noii_day(), ref={"AAPL": (1000, 1000, 10_000)})
    res = run_auction(Ctx.load(cfg), log=lambda *_: None)
    df = pl.read_parquet(next((tmp_path / "lake" / "final" / "noii_close").rglob("*.parquet")))
    assert dict(df.schema) == NOII_SCHEMA and df.height == 3
    d = res["nasdaq"]["AAPL"]
    assert (d["q_px"], d["q_shares"]) == (1000, 1250)
    rows = {r["point"]: r for r in d["rows"]}
    assert (rows["15:50"]["near_diff"], rows["15:50"]["far_diff"]) == (5, 10)
    assert (rows["15:55"]["near_diff"], rows["15:55"]["far_diff"]) == (2, 5)
    assert (rows["15:59"]["near_diff"], rows["15:59"]["far_diff"]) == (0, 0)
    assert rows["last before cross"]["paired_vs_q"] == 1200 - 1250
    assert res["other"]["SPY"]["n_noii"] == 1


def test_diagnostics_missing_points():
    empty = pl.DataFrame(schema=NOII_SCHEMA)
    rows = diagnostics(empty, et, 1000, 10, et("16:00"))
    assert all(r["ts"] is None for r in rows) and len(rows) == 4

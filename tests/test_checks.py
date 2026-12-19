import pytest

from conftest import make_full_lake, write_reference
from lakekit.quality import run_checks
from obl import checks as C
from synth import A2, H, M, Q, R, S, build_day
from synth import C as Cmsg


def run(cfg, fn):
    ctx = C.Ctx.load(cfg)
    return fn(ctx)


@pytest.fixture
def lake(tmp_path):
    return make_full_lake(tmp_path)


def test_clean_synthetic_lake_core_checks_pass(lake):
    res = {r.name: r for r in run_checks(C.all_checks(), C.Ctx.load(lake))}
    for name in [
        "C1 bytes framed == file size",
        "C2 source file",
        "C3 count identities",
        "C4 session order",
        "C4b session times",
        "C5 share conservation",
        "C6 referential integrity",
        "C7 time order",
        "C8 crossed book (regular)",
        "C9 closing cross vs official close",
        "C10 opening cross vs reference open",
        "C13 corrections",
        "C15 cross volume consistency",
    ]:
        assert res[name].passed, (name, res[name].note, res[name].examples)


# ---------------------------------------------------------------- C9 closing cross
def test_c9_match_and_arca_without_q_is_reported(lake):
    n, bad, note = run(lake, C.c9_close)
    assert n == 1 and bad.height == 0 and "AAPL 1652500 vs 1652500 MATCH" in note
    rows = {r["symbol"]: r for r in C.cross_rows(C.Ctx.load(lake), "C")}
    assert rows["SPY"]["verdict"] == "REPORTED" and rows["SPY"]["q_all"] == "none"
    assert rows["SPY"]["listing"] == "NYSE Arca"


def test_c9_fails_on_a_one_tick_difference(lake):
    write_reference(lake, {"AAPL": (1652400, 1652400, 2000), "SPY": (1, 1, 1)})
    n, bad, _ = run(lake, C.c9_close)
    assert bad.height == 1 and bad["diff_e4"][0] == 100 and bad["verdict"][0] == "FAIL"


def test_c9_no_reference_is_not_a_pass(lake):
    write_reference(lake, {"SPY": (1, 1, 1)})
    _, bad, _ = run(lake, C.c9_close)
    assert bad["verdict"][0] == "NOT RUN (no reference)"


# ---------------------------------------------------------------- C11 gaps
def minute_day(skip_minute: int | None = None) -> bytes:
    out = [
        S("O", 3 * H),
        R(1, "AAPL", "Q", 3 * H + 1),
        R(2, "SPY", "P", 3 * H + 2),
        S("S", 4 * H),
        S("Q", 9 * H + 30 * M),
    ]
    ref = 0
    for i in range(390):
        if i == skip_minute:
            continue
        for loc, sym in ((1, "AAPL"), (2, "SPY")):
            ref += 1
            out.append(A2(loc, 9 * H + 30 * M + i * M + 1000, ref, "B", 100, sym, 1000))
    out += [S("M", 16 * H), S("E", 20 * H), S("C", 20 * H + 5 * M)]
    return b"".join(out)


def test_c11_no_gaps(tmp_path):
    cfg = make_full_lake(tmp_path, minute_day())
    n, bad, _ = run(cfg, C.c11_gaps)
    assert n == 2 * 390 and bad.height == 0


def test_c11_reports_a_gap_minute(tmp_path):
    cfg = make_full_lake(tmp_path, minute_day(skip_minute=31))
    _, bad, _ = run(cfg, C.c11_gaps)
    assert bad.sort("symbol").rows() == [
        ("AAPL", 1, "10:01", "no H halt"),
        ("SPY", 1, "10:01", "no H halt"),
    ]


# ---------------------------------------------------------------- C15 cross consistency
def cross_day(c_shares: int, q_shares: int) -> bytes:
    out = [
        S("O", 3 * H),
        R(1, "AAPL", "Q", 3 * H + 1),
        R(2, "SPY", "P", 3 * H + 2),
        S("S", 4 * H),
        A2(1, 5 * H, 1, "B", 1000, "AAPL", 1000),
        S("Q", 9 * H + 30 * M),
    ]
    ts = 16 * H
    out += [Cmsg(1, ts, 1, c_shares, 77, "N", 1000), Q(1, ts, "AAPL", q_shares, 1000, 78, "C")]
    out += [S("M", 16 * H + 1), S("E", 20 * H), S("C", 20 * H + 5 * M)]
    return b"".join(out)


def test_c15_pass_when_cn_shares_equal_q(tmp_path):
    cfg = make_full_lake(tmp_path, cross_day(300, 300), ref={"AAPL": (1000, 1000, 10_000)})
    n, bad, _ = run(cfg, C.c15_cross_volume)
    assert n == 1 and bad.height == 0


def test_c15_fails_when_q_shares_are_not_mirrored(tmp_path):
    cfg = make_full_lake(tmp_path, cross_day(100, 300), ref={"AAPL": (1000, 1000, 10_000)})
    _, bad, _ = run(cfg, C.c15_cross_volume)
    assert bad.row(0, named=True)["q_shares"] == 300
    assert bad.row(0, named=True)["c_n_shares_at_ts"] == 100


# ---------------------------------------------------------------- others
def test_c14_band(lake):
    write_reference(lake, {"AAPL": (1652500, 1652400, 10**9), "SPY": (1, 1, 10**9)})
    _, bad, _ = run(lake, C.c14_volume)
    assert set(bad["symbol"]) == {"AAPL", "SPY"}


def test_c4_detects_out_of_order_session(tmp_path):
    data = build_day(200)
    # swap S/E and S/C: last message must be C
    data = data.replace(S("E", 20 * H), b"").replace(S("C", 20 * H + 5 * M), b"")
    data += S("C", 20 * H) + S("E", 20 * H + 1)
    cfg = make_full_lake(tmp_path, data)
    _, bad, _ = run(cfg, C.c4_order)
    assert bad.height == 1
    _, bad1, _ = run(cfg, C.c1_bytes)
    assert "last message is not S/C" in bad1["problem"].to_list()


def test_c13_counts_target_b_and_finds_no_orphans(lake):
    n, bad, note = run(lake, C.c13_corrections)
    assert n == 1 and bad.height == 0  # the synthetic day breaks one AAPL trade
    assert "file-wide B count (pass-1 manifest): 1" in note

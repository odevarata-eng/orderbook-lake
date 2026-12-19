"""B4: break a clean synthetic lake in three ways; the named check must FAIL and `obl check`
must exit 1. No check is loosened."""

from pathlib import Path

from conftest import make_full_lake
from lakekit.quality import run_checks
from lakekit.storage import marker_path
from obl import checks as C
from obl.book.book import ListSink, OrderBook
from obl.book.derive import replay, symbol_done
from obl.itch.split import load_manifest, part_paths
from obl.report import run_check

QUIET = dict(log=lambda *_: None)


def results(cfg):
    return {r.name: r for r in run_checks(C.all_checks(), C.Ctx.load(cfg))}


def drop_part(cfg, i=2):
    p = part_paths(cfg)[i]
    marker_path(p).unlink()
    p.unlink()


def truncate_part(cfg, i=1, n=1000):
    p = part_paths(cfg)[i]
    data = p.read_bytes()
    mid = len(data) // 2
    p.write_bytes(data[:mid] + data[mid + min(n, len(data) // 3) :])


def duplicate_add(cfg):
    for p in part_paths(cfg):
        data = p.read_bytes()
        pos = 0
        while pos < len(data):
            ln = int.from_bytes(data[pos + 8 : pos + 10], "big")
            if data[pos + 10 : pos + 11] == b"A":
                rec = data[pos : pos + 10 + ln]
                p.write_bytes(data[: pos + 10 + ln] + rec + data[pos + 10 + ln :])
                return
            pos += 10 + ln
    raise AssertionError("no add found")


def test_clean_lake_passes_the_checks_the_faults_target(tmp_path):
    cfg = make_full_lake(tmp_path)
    r = results(cfg)
    for name in (
        "C1 bytes framed == file size",
        "C3 count identities",
        "C5 share conservation",
        "C6 referential integrity",
        "C7 time order",
    ):
        assert r[name].passed, name


def test_dropped_part_fails_c5_and_c6(tmp_path):
    cfg = make_full_lake(tmp_path, inject=drop_part)
    r = results(cfg)
    assert not r["C5 share conservation"].passed
    assert not r["C6 referential integrity"].passed
    assert not r["C3 count identities"].passed
    assert run_check(cfg, tmp_path / "rep", **QUIET) == 1


def test_dropped_part_replay_gives_unknown_order_refs(tmp_path):
    cfg = make_full_lake(tmp_path, inject=drop_part)
    book = OrderBook("AAPL", ListSink())
    replay(part_paths(cfg), 1, book)  # the gapped stream, forced through the book
    assert book.anomaly_counts.get("UNKNOWN_ORDER_REF", 0) > 0


def test_truncated_part_fails_c1(tmp_path):
    cfg = make_full_lake(tmp_path)
    truncate_part(cfg)
    r = results(cfg)
    c1 = r["C1 bytes framed == file size"]
    assert not c1.passed
    assert any("truncated frame" in x for x in c1.examples["problem"].to_list())
    assert run_check(cfg, tmp_path / "rep", **QUIET) == 1


def test_duplicated_add_fails_c6_and_c7_reports_repeated_seq(tmp_path):
    cfg = make_full_lake(tmp_path, inject=duplicate_add)
    r = results(cfg)
    c6 = r["C6 referential integrity"]
    assert not c6.passed and "DUPLICATE_ORDER_REF" in c6.examples["reason"].to_list()
    c7 = r["C7 time order"]
    assert not c7.passed and c7.examples["repeated_seq"].sum() == 1
    assert run_check(cfg, tmp_path / "rep", **QUIET) == 1


def test_dropped_part_never_yields_a_done_final_marker(tmp_path):
    cfg = make_full_lake(tmp_path, inject=drop_part)
    m = load_manifest(cfg)
    assert not any(symbol_done(cfg, s, m) for s in cfg.targets)
    assert not (Path(cfg.root) / "final" / "mbo_events").exists()

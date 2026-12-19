import json

from conftest import make_full_lake
from obl.report import run_check, run_demo


def test_reports_written_and_rerun_is_stable(tmp_path):
    cfg = make_full_lake(tmp_path / "w")
    rep = tmp_path / "reports"
    rc1 = run_check(cfg, rep, log=lambda *_: None)
    s1 = json.loads((rep / "checks_summary.json").read_text())
    dq = (rep / "dq_report.md").read_text()
    recon = (rep / "reconciliation.md").read_text()
    assert "# Data-quality report" in dq and "## Explanations" in dq
    assert "| AAPL | Nasdaq (Q) |" in recon and "**MATCH**" in recon
    assert "| SPY | NYSE Arca (P) | none |" in recon and "**REPORTED**" in recon
    assert "Closing-auction diagnostics from NOII" in recon
    rc2 = run_check(cfg, rep, log=lambda *_: None)
    s2 = json.loads((rep / "checks_summary.json").read_text())
    assert rc1 == rc2 and s1 == s2


def test_check_exits_1_on_error_and_demo_exits_0(tmp_path):
    from conftest import write_reference

    cfg = make_full_lake(tmp_path / "w")
    write_reference(cfg, {"AAPL": (1, 1, 2000), "SPY": (1, 1, 1)})  # C9 now fails
    rep = tmp_path / "reports"
    assert run_check(cfg, rep, log=lambda *_: None) == 1
    lines = []
    assert run_demo(cfg, rep, out=lines.append) == 0
    text = "\n".join(lines)
    assert "FAIL C9 closing cross vs official close" in text
    assert "obl check` exits 1" in text
    assert "-> FAIL" in text and "-> REPORTED" in text

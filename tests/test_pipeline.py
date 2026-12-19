from conftest import make_full_lake
from obl import cli
from obl.itch.decode import decode_parts
from obl.pipeline import run_all


def test_obl_all_is_idempotent(tmp_path):
    cfg = make_full_lake(tmp_path / "w")
    rep = tmp_path / "reports"
    run_all(cfg, rep, log=lambda *_: None)
    msgs = []
    run_all(cfg, rep, log=msgs.append)
    text = "\n".join(msgs)
    assert "parse: skipped" in text
    for sym in cfg.targets:
        assert f"book {sym}: skipped" in text
        assert f"bars {sym}: skipped" in text


def test_decode_rerun_writes_nothing(tmp_path):
    cfg = make_full_lake(tmp_path / "w")
    assert decode_parts(cfg, log=lambda *_: None) == {}


def test_cli_demo_exits_0_on_a_tiny_lake(tmp_path, monkeypatch, capsys):
    cfg = make_full_lake(tmp_path / "w")
    monkeypatch.chdir(tmp_path)
    cfg_yaml = tmp_path / "symbols.yaml"
    cfg_yaml.write_text(
        "\n".join(
            [
                'date: "2019-01-30"',
                "tz: America/New_York",
                f"itch_gz: {cfg.itch_gz}",
                f"itch_bin: {cfg.itch_bin}",
                f"expected_gz_bytes: {cfg.expected_gz_bytes}",
                "targets: [AAPL, SPY]",
                "part_messages: 100",
                'regular_hours: ["09:30", "16:00"]',
                'cut_window: ["09:30", "11:00"]',
                "flush_rows: 1000000",
                'auction_window: ["15:50", "16:00"]',
            ]
        )
    )
    args = ["--config", str(cfg_yaml), "--root", cfg.root, "--reports", str(tmp_path / "r")]
    assert cli.main(["check", *args]) in (0, 1)
    assert cli.main(["bars", "--config", str(cfg_yaml), "--root", cfg.root]) == 0
    assert cli.main(["demo", *args]) == 0
    out = capsys.readouterr().out
    assert "OrderBook Lake demo" in out and "Closing cross vs official close" in out
    assert "AAPL 1-minute bars 09:30-09:35 ET" in out

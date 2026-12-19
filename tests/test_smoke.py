import re
from pathlib import Path

import pytest

import lakekit
import obl
from obl import cli
from obl.config import load_config

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def test_packages_import():
    assert lakekit.__version__
    assert obl.__version__


def test_lakekit_has_no_domain_knowledge():
    banned = re.compile(r"kalshi|nfl|ticker|moneyline|itch|nasdaq|stooq|aapl", re.IGNORECASE)
    offenders = [
        f"{p.relative_to(SRC)}:{i}"
        for p in (SRC / "lakekit").rglob("*.py")
        for i, line in enumerate(p.read_text().splitlines(), 1)
        if banned.search(line)
    ]
    assert offenders == []


@pytest.mark.parametrize(
    "cmd", ["probe", "parse", "book", "reference", "check", "report", "demo", "all"]
)
def test_cli_has_subcommand(cmd):
    args = cli.build_parser().parse_args([cmd])
    assert args.command == cmd


def test_config_loads_plan_values():
    cfg = load_config(ROOT / "config" / "symbols.yaml")
    assert cfg.date == "2019-01-30"
    assert cfg.targets == ("AAPL", "MSFT", "QQQ", "SPY", "USO", "UNG", "GLD")
    assert cfg.part_messages == 25_000_000
    assert cfg.flush_rows == 1_000_000
    assert cfg.expected_gz_bytes == 4_764_426_091


def test_vendored_from_recorded():
    text = (SRC / "lakekit" / "VENDORED_FROM").read_text()
    assert "oddsbook-lake@12f4c72" in text

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from obl.config import load_config  # noqa: E402
from obl.itch.split import run_split  # noqa: E402
from synth import build_day  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def make_lake(tmp_path, data=None, *, split=True, **kw):
    data = data if data is not None else build_day(1000)
    src = tmp_path / "itch.bin"
    src.write_bytes(data)
    opts = dict(
        root=str(tmp_path / "lake"),
        itch_bin=str(src),
        targets=("AAPL", "SPY"),
        part_messages=100,
    )
    opts.update(kw)
    cfg = load_config(ROOT / "config" / "symbols.yaml", **opts)
    if split:
        run_split(cfg, block_size=4096, log_path=tmp_path / "parse.log")
    return cfg


@pytest.fixture
def lake(tmp_path):
    return make_lake(tmp_path)

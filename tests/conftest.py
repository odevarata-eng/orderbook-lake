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


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests never touch the network: any socket connect fails immediately."""
    import socket

    def refuse(*_a, **_k):
        raise OSError("network access is disabled in tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture
def lake(tmp_path):
    return make_lake(tmp_path)


def write_reference(cfg, rows):
    """rows: {symbol: (close_unadj_e4, open_unadj_e4, volume_unadj)} -> clean/reference_daily."""
    import polars as pl

    from lakekit.storage import partition_path, write_parquet
    from obl.reference import REF_SCHEMA

    recs = [
        {
            "symbol": s,
            "date": cfg.date,
            "source": "fixture",
            "open_e4": o,
            "close_e4": c,
            "volume": v,
            "split_factor": 1.0,
            "split_factor_exact": "1",
            "close_unadj_e4": c,
            "open_unadj_e4": o,
            "volume_unadj": v,
            "note": "",
            "fetched_at_ns": 0,
        }
        for s, (c, o, v) in rows.items()
    ]
    p = partition_path(
        cfg.root, "clean", "reference_daily", filename="reference.parquet", date=cfg.date
    )
    write_parquet(pl.DataFrame(recs, schema=REF_SCHEMA), p, overwrite=True)


def make_full_lake(tmp_path, data=None, *, ref=None, inject=None, **kw):
    """Synthetic lake through split -> decode -> book -> reference, with the source-file
    evidence (gz, sha256, decompress log, size file) that C1/C2 read."""
    import gzip
    import hashlib

    from obl.book.derive import run_book
    from obl.itch.decode import decode_parts

    data = data if data is not None else build_day(1000)
    tmp_path.mkdir(parents=True, exist_ok=True)
    gz = tmp_path / "itch.gz"
    gz.write_bytes(gzip.compress(data))
    (tmp_path / "itch.gz.sha256").write_text(hashlib.sha256(gz.read_bytes()).hexdigest() + "\n")
    (tmp_path / "itch.bin.size").write_text(f"{len(data)}\n")
    cfg = make_lake(tmp_path, data, itch_gz=str(gz), expected_gz_bytes=gz.stat().st_size, **kw)
    logs = Path(cfg.root) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "decompress.log").write_text("DECOMPRESS_OK\n")
    quiet = dict(log=lambda *_: None)
    if inject is not None:
        inject(cfg)  # fault injection between pass 1 and decode (B4)
    decode_parts(cfg, **quiet)
    run_book(cfg, **quiet)
    write_reference(cfg, ref or {"AAPL": (1652500, 1652400, 2000), "SPY": (2675800, 2675000, 5000)})
    return cfg

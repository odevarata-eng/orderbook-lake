import json
from pathlib import Path

from lakekit.storage import read_marker
from obl.config import load_config
from obl.itch.decode import decode
from obl.itch.framing import iter_frames
from obl.itch.split import load_manifest, part_paths, run_split
from synth import build_day

ROOT = Path(__file__).resolve().parents[1]


def make(tmp_path, data=None, **kw):
    data = data if data is not None else build_day(1000)
    src = tmp_path / "itch.bin"
    src.write_bytes(data)
    cfg = load_config(
        ROOT / "config" / "symbols.yaml",
        root=str(tmp_path / "lake"),
        itch_bin=str(src),
        targets=("AAPL", "SPY"),
        part_messages=100,
        **kw,
    )
    return cfg, data


def read_records(path):
    data = Path(path).read_bytes()
    pos, out = 0, []
    while pos < len(data):
        seq = int.from_bytes(data[pos : pos + 8], "big")
        ln = int.from_bytes(data[pos + 8 : pos + 10], "big")
        out.append((seq, data[pos + 10 : pos + 10 + ln]))
        pos += 10 + ln
    return out


def test_only_targets_and_S_kept_with_full_file_seq(tmp_path):
    cfg, data = make(tmp_path)
    m = run_split(cfg, block_size=4096)
    allf = [msg for _, msg in iter_frames(data)]
    kept = [r for p in part_paths(cfg) for r in read_records(p)]
    for seq, msg in kept:
        assert allf[seq] == msg
        assert msg[0:1] == b"S" or int.from_bytes(msg[1:3], "big") in (1, 2)
    expect = [
        i
        for i, msg in enumerate(allf)
        if msg[0:1] == b"S" or int.from_bytes(msg[1:3], "big") in (1, 2)
    ]
    assert [s for s, _ in kept] == expect
    assert m["total_messages"] == len(allf)
    assert m["bytes_framed"] == m["file_size"] == len(data)
    assert m["ended_with_end_of_messages"] is True
    assert m["locates"] == {"AAPL": 1, "SPY": 2}


def test_part_boundaries_clean(tmp_path):
    cfg, data = make(tmp_path)
    run_split(cfg, block_size=777)
    parts = part_paths(cfg)
    n = len(list(iter_frames(data)))
    assert len(parts) == -(-n // 100)
    prev_end, prev_last = 0, -1
    for i, p in enumerate(parts):
        mk = read_marker(p)
        assert mk["part"] == i
        assert mk["first_seq"] == prev_last + 1 == i * 100
        assert mk["start_offset"] == prev_end
        prev_end, prev_last = mk["end_offset"], mk["last_seq"]
    assert prev_end == len(data)


def test_kill_after_part_3_then_resume_is_byte_identical(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    cfg_a, data = make(a)
    run_split(cfg_a, block_size=1000)
    cfg_b, _ = make(b, data)
    r = run_split(cfg_b, block_size=1000, max_parts=3)
    assert r == {"interrupted": True, "parts_written": 3}
    assert load_manifest(cfg_b) is None
    run_split(cfg_b, block_size=1000, resume=True)
    pa, pb = part_paths(cfg_a), part_paths(cfg_b)
    assert [p.name for p in pa] == [p.name for p in pb]
    for x, y in zip(pa, pb, strict=True):
        assert x.read_bytes() == y.read_bytes()
        mx, my = read_marker(x), read_marker(y)
        mx.pop("ingested_at_ns")
        my.pop("ingested_at_ns")
        assert mx == my
    ma, mb = load_manifest(cfg_a), load_manifest(cfg_b)
    for k in ("total_messages", "bytes_framed", "counts", "locates", "ended_with_end_of_messages"):
        assert ma[k] == mb[k]


def test_counts_equal_naive_decode(tmp_path):
    cfg, data = make(tmp_path)
    m = run_split(cfg)
    naive: dict[str, int] = {}
    for _, msg in iter_frames(data):
        t = decode(msg)["msg_type"]
        naive[t] = naive.get(t, 0) + 1
    assert m["counts"] == naive
    assert sum(m["counts"].values()) == m["total_messages"]


def test_stop_after_window_cut(tmp_path):
    cfg, data = make(tmp_path)
    m = run_split(cfg, stop_after="09:30")
    assert m["stopped_after"] == "09:30"
    assert m["bytes_framed"] < len(data)
    kept = [r for p in part_paths(cfg) for r in read_records(p)]
    assert all(int.from_bytes(msg[5:11], "big") <= 9.5 * 3600e9 for _, msg in kept)
    json.dumps(m)

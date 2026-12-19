import gzip
from pathlib import Path

import pytest

from obl.itch.framing import TruncatedFrameError, iter_frames

GOLDEN = Path(__file__).parent / "fixtures" / "golden"


def three_msgs() -> bytes:
    return b"".join((GOLDEN / f"{t}.bin").read_bytes() for t in ("S", "A", "Q"))


def test_frames_from_bytes():
    buf = three_msgs()
    frames = list(iter_frames(buf))
    assert [m[0:1] for _, m in frames] == [b"S", b"A", b"Q"]
    assert [o for o, _ in frames] == [0, 14, 52]
    assert sum(2 + len(m) for _, m in frames) == len(buf)


def test_block_boundary_every_split():
    """A frame split at ANY block boundary must yield identical frames (never cut)."""
    buf = three_msgs()
    expected = list(iter_frames(buf))
    for bs in range(1, len(buf) + 2):
        assert list(iter_frames(buf, block_size=bs)) == expected, bs


def test_gz_and_bin_paths_equal(tmp_path):
    buf = three_msgs()
    (tmp_path / "x.bin").write_bytes(buf)
    with gzip.open(tmp_path / "x.gz", "wb") as fh:
        fh.write(buf)
    a = list(iter_frames(tmp_path / "x.bin", block_size=7))
    b = list(iter_frames(tmp_path / "x.gz", block_size=7))
    assert a == b == list(iter_frames(buf))


def test_start_offset(tmp_path):
    buf = three_msgs()
    (tmp_path / "x.bin").write_bytes(buf)
    frames = list(iter_frames(tmp_path / "x.bin", start_offset=14))
    assert [o for o, _ in frames] == [14, 52]


def test_truncated_last_frame_raises_with_offset():
    buf = three_msgs()[:-5]
    with pytest.raises(TruncatedFrameError) as ei:
        list(iter_frames(buf, block_size=10))
    assert ei.value.offset == 52


def test_unknown_type_is_framed_not_fatal():
    odd = (5).to_bytes(2, "big") + b"Z1234"
    buf = odd + three_msgs()
    frames = list(iter_frames(buf))
    assert frames[0] == (0, b"Z1234")
    assert len(frames) == 4

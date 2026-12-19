"""Length-prefixed framing for ITCH files: ``[2-byte big-endian length][message]``.

Framing never consults the message-type table: the length prefix alone says how far to skip,
so an unknown or mis-specified type can never desynchronise the frame chain.

:class:`BlockReader` owns the only block-boundary logic (a frame split across two reads is
carried over). Consumers walk the whole frames of each block and report how far they got.
"""

from __future__ import annotations

import gzip
import io
import os
from collections.abc import Iterator
from pathlib import Path

DEFAULT_BLOCK = 64 * 1024 * 1024
GZIP_MAGIC = b"\x1f\x8b"


class TruncatedFrameError(Exception):
    def __init__(self, offset: int, needed: int, available: int):
        super().__init__(
            f"truncated frame at byte offset {offset}: need {needed} bytes, {available} left"
        )
        self.offset = offset


def open_source(source: str | os.PathLike[str] | bytes, start_offset: int = 0):
    """Open a ``.bin`` path, a gzip path (sniffed by magic) or raw bytes, positioned at offset."""
    if isinstance(source, bytes | bytearray | memoryview):
        fh = io.BytesIO(bytes(source))
    else:
        p = Path(source)
        with p.open("rb") as probe:
            magic = probe.read(2)
        fh = gzip.open(p, "rb") if magic == GZIP_MAGIC else p.open("rb")
    if start_offset:
        if isinstance(fh, gzip.GzipFile):
            remaining = start_offset
            while remaining:
                chunk = fh.read(min(remaining, DEFAULT_BLOCK))
                if not chunk:
                    break
                remaining -= len(chunk)
        else:
            fh.seek(start_offset)
    return fh


class BlockReader:
    """Yield ``(base_offset, buf)`` blocks; the consumer sets ``consumed`` to the end of the
    last whole frame it processed (``buf[consumed:]`` is carried into the next block)."""

    def __init__(self, source, start_offset: int = 0, block_size: int = DEFAULT_BLOCK):
        self.source = source
        self.start_offset = start_offset
        self.block_size = block_size
        self.consumed = 0
        self.bytes_consumed = start_offset

    def __iter__(self) -> Iterator[tuple[int, bytes]]:
        fh = open_source(self.source, self.start_offset)
        try:
            carry = b""
            base = self.start_offset
            while True:
                chunk = fh.read(self.block_size)
                if not chunk:
                    break
                buf = carry + chunk if carry else chunk
                self.consumed = 0
                yield base, buf
                used = self.consumed
                self.bytes_consumed = base + used
                carry = buf[used:]
                base += used
            if carry:
                n = len(carry)
                need = 2 + ((carry[0] << 8) | carry[1]) if n >= 2 else 2
                raise TruncatedFrameError(base, need, n)
        finally:
            fh.close()


def walk(buf: bytes, pos: int = 0) -> Iterator[tuple[int, int]]:
    """Yield ``(start, end)`` of each whole frame in ``buf`` starting at ``pos``."""
    n = len(buf)
    while pos + 2 <= n:
        end = pos + 2 + ((buf[pos] << 8) | buf[pos + 1])
        if end > n:
            return
        yield pos, end
        pos = end


def iter_frames(
    source, start_offset: int = 0, block_size: int = DEFAULT_BLOCK
) -> Iterator[tuple[int, bytes]]:
    """Yield ``(file_offset, message_bytes)`` for every frame (message excludes the prefix)."""
    reader = BlockReader(source, start_offset, block_size)
    for base, buf in reader:
        pos = 0
        for start, end in walk(buf):
            yield base + start, buf[start + 2 : end]
            pos = end
        reader.consumed = pos

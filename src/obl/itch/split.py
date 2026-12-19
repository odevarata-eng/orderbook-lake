"""PASS 1: frame the whole file once, count every type (all symbols), copy target messages.

Output: ``data/raw/itch_parts/date=D/part-NNNNN.bin`` - one per ``part_messages`` full-file
messages - each record is ``[8-byte big-endian seq][2-byte length][message]``. Every part gets a
``_SUCCESS`` marker holding the resume state; ``manifest.json`` is written at the end.

The hot loop does no decoding and builds no per-message objects.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from lakekit.conventions import local_to_ns
from lakekit.storage import _atomic_write, is_done, marker_path, partition_path, read_marker
from obl.itch.framing import DEFAULT_BLOCK, BlockReader
from obl.util import peak_rss_mb

S_BYTE = ord("S")
R_BYTE = ord("R")


def part_path(cfg, i: int) -> Path:
    return partition_path(
        cfg.root, "raw", "itch_parts", filename=f"part-{i:05d}.bin", date=cfg.date
    )


def manifest_path(cfg) -> Path:
    return partition_path(cfg.root, "raw", "itch_parts", filename="manifest.json", date=cfg.date)


def part_paths(cfg) -> list[Path]:
    """Finished parts (with a valid marker), in order."""
    d = partition_path(cfg.root, "raw", "itch_parts", date=cfg.date)
    if not d.is_dir():
        return []
    return [p for p in sorted(d.glob("part-*.bin")) if is_done(p)]


def load_manifest(cfg) -> dict | None:
    p = manifest_path(cfg)
    if not p.is_file():
        return None
    return json.loads(p.read_text())


def load_locates(cfg) -> dict[int, str]:
    """locate -> symbol for targets, from the manifest or the newest part marker."""
    m = load_manifest(cfg)
    if m is None:
        parts = part_paths(cfg)
        if not parts:
            return {}
        m = read_marker(parts[-1])
    return {int(v): k for k, v in m["locates"].items()}


def _write_json_atomic(path: Path, payload: dict) -> None:
    data = json.dumps(payload, sort_keys=True, indent=1).encode()
    _atomic_write(path, lambda fh, _tmp: fh.write(data))


def _write_part(path: Path, data: bytearray, marker: dict) -> None:
    marker_path(path).unlink(missing_ok=True)
    _atomic_write(path, lambda fh, _tmp: fh.write(data))
    _write_json_atomic(marker_path(path), marker)


def _counts_dict(counts: list[int]) -> dict[str, int]:
    out = {}
    for b, n in enumerate(counts):
        if n:
            key = chr(b) if 32 < b < 127 else f"0x{b:02x}"
            out[key] = n
    return out


def _counts_list(d: dict[str, int]) -> list[int]:
    counts = [0] * 256
    for k, n in d.items():
        counts[int(k, 16) if k.startswith("0x") else ord(k)] = n
    return counts


def run_split(
    cfg,
    *,
    source: str | None = None,
    resume: bool = False,
    stop_after: str | None = None,
    block_size: int = DEFAULT_BLOCK,
    log_path: str | Path | None = None,
    max_parts: int | None = None,
) -> dict:
    """Run pass 1. ``max_parts`` stops after writing that many parts in this call (tests)."""
    src = source or (cfg.itch_bin if Path(cfg.itch_bin).is_file() else cfg.itch_gz)
    file_size = os.path.getsize(src) if not src.endswith(".gz") else None
    targets = {s.encode().ljust(8): s for s in cfg.targets}
    log_path = Path(log_path) if log_path else Path(cfg.root) / "logs" / "parse.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logf = log_path.open("a")

    def log(msg: str) -> None:
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {msg}"
        logf.write(line + "\n")
        logf.flush()

    P = cfg.part_messages
    counts = [0] * 256
    locates: dict[str, int] = {}
    tl: set[int] = set()
    seq = 0
    offset = 0
    part_i = 0
    if resume:
        done = part_paths(cfg)
        if done:
            mk = read_marker(done[-1])
            counts = _counts_list(mk["counts_so_far"])
            locates = dict(mk["locates"])
            tl = set(locates.values())
            seq = mk["last_seq"] + 1
            offset = mk["end_offset"]
            part_i = mk["part"] + 1
            log(f"resume from part {part_i} at offset {offset} seq {seq}")
    stop_ns = None
    if stop_after:
        midnight = local_to_ns(cfg.date, "00:00", cfg.tz)
        stop_ns = local_to_ns(cfg.date, stop_after, cfg.tz) - midnight

    out = bytearray()
    n_target = 0
    part_start_seq = seq
    part_start_off = offset
    last_s_seq = -1
    last_s_code = 0
    next_boundary = (seq // P + 1) * P
    t0 = time.time()
    seq0 = seq
    stopped = False
    written_now = 0
    reader = BlockReader(src, offset, block_size)

    def flush(end_off: int, last_ts: int) -> None:
        nonlocal out, n_target, part_start_seq, part_start_off, part_i, written_now
        marker = {
            "row_count": n_target,
            "ingested_at_ns": time.time_ns(),
            "part": part_i,
            "first_seq": part_start_seq,
            "last_seq": seq - 1,
            "start_offset": part_start_off,
            "end_offset": end_off,
            "last_ts_since_midnight_ns": last_ts,
            "n_target_messages": n_target,
            "counts_so_far": _counts_dict(counts),
            "locates": locates,
        }
        _write_part(part_path(cfg, part_i), out, marker)
        el = time.time() - t0
        rate = (seq - seq0) / el if el else 0.0
        pct = f"{100 * end_off / file_size:.1f}%" if file_size else "?"
        eta = (
            f"{(file_size - end_off) / max(end_off - reader.start_offset, 1) * el / 60:.1f} min"
            if file_size
            else "?"
        )
        log(
            f"part {part_i:05d} seq {part_start_seq}-{seq - 1} offset {end_off} ({pct}) "
            f"targets {n_target} rate {rate:,.0f} msg/s eta {eta} rss {peak_rss_mb():.0f}MB"
        )
        out = bytearray()
        n_target = 0
        part_start_seq = seq
        part_start_off = end_off
        part_i += 1
        written_now += 1

    base = offset
    buf = b""
    start = -1
    pos = 0
    for base, buf in reader:
        n = len(buf)
        pos = 0
        while pos + 2 <= n:
            end = pos + 2 + ((buf[pos] << 8) | buf[pos + 1])
            if end > n:
                break
            t = buf[pos + 2]
            if stop_ns is not None and t != S_BYTE:
                if int.from_bytes(buf[pos + 7 : pos + 13], "big") > stop_ns:
                    stopped = True
                    break
            counts[t] += 1
            loc = (buf[pos + 3] << 8) | buf[pos + 4]
            if loc in tl:
                out += seq.to_bytes(8, "big")
                out += buf[pos:end]
                n_target += 1
            elif t == S_BYTE:
                out += seq.to_bytes(8, "big")
                out += buf[pos:end]
                n_target += 1
                last_s_seq = seq
                last_s_code = buf[pos + 13]
            elif t == R_BYTE:
                sym = targets.get(bytes(buf[pos + 13 : pos + 21]))
                if sym is not None:
                    locates[sym] = loc
                    tl.add(loc)
                    out += seq.to_bytes(8, "big")
                    out += buf[pos:end]
                    n_target += 1
            seq += 1
            start = pos
            pos = end
            if seq == next_boundary:
                flush(base + pos, int.from_bytes(buf[start + 7 : start + 13], "big"))
                next_boundary += P
                if max_parts is not None and written_now >= max_parts:
                    break
        reader.consumed = pos
        if stopped or (max_parts is not None and written_now >= max_parts):
            break

    if max_parts is not None and written_now >= max_parts and not stopped:
        logf.close()
        return {"interrupted": True, "parts_written": written_now}

    end_off = base + pos if stopped else reader.bytes_consumed
    if seq > part_start_seq:
        last_ts = int.from_bytes(buf[start + 7 : start + 13], "big") if start >= 0 else 0
        flush(end_off, last_ts)
    el = time.time() - t0
    manifest = {
        "date": cfg.date,
        "source": str(src),
        "file_size": file_size,
        "bytes_framed": end_off,
        "total_messages": seq,
        "counts": _counts_dict(counts),
        "locates": locates,
        "targets": list(cfg.targets),
        "n_parts": part_i,
        "part_messages": P,
        "ended_with_end_of_messages": (last_s_seq == seq - 1 and last_s_code == ord("C")),
        "stopped_after": stop_after if stopped else None,
        "wall_s_this_run": round(el, 1),
        "rate_msgs_per_s_this_run": round((seq - seq0) / el) if el else None,
        "resumed": resume,
        "peak_rss_mb": round(peak_rss_mb()),
    }
    _write_json_atomic(manifest_path(cfg), manifest)
    log(f"DONE total {seq} msgs, bytes {end_off}, {el:.0f}s this run")
    logf.close()
    return manifest

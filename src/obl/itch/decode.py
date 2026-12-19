"""Decode ITCH 5.0 messages: one message -> dict (tests, probe), many -> Polars frames."""

from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path

import numpy as np
import polars as pl

from lakekit.conventions import local_to_ns
from obl.itch.spec import BY_BYTE, MESSAGE_SPECS, MessageSpec


def day_midnight_ns(date: str, tz: str = "America/New_York") -> int:
    """UTC ns of local midnight of ``date`` (ITCH timestamps count from here)."""
    return local_to_ns(date, "00:00", tz)


def to_utc_ns(ts_since_midnight_ns: int, midnight_ns: int) -> int:
    return midnight_ns + ts_since_midnight_ns


def _clean(name: str, code: str, value):
    if name == "ts_since_midnight_ns":
        return int.from_bytes(value, "big")
    if code == "c" or code.endswith("s"):
        return value.decode("ascii").rstrip(" ")
    return value


@lru_cache(maxsize=64)
def _codes(spec: MessageSpec) -> tuple[str, ...]:
    return ("c", "H", "H", "6s") + tuple(c for _, c in spec.body)


def decode(msg: bytes, midnight_ns: int | None = None) -> dict:
    """Decode one message (without its 2-byte length prefix). Never raises on unknown types."""
    spec = BY_BYTE.get(msg[0]) if msg else None
    if spec is None or len(msg) != spec.length:
        kind = f"unknown:{msg[0]:02x}" if msg else "unknown:empty"
        if spec is not None:
            kind = f"bad_length:{spec.type_char}"
        return {"msg_type": kind, "length": len(msg)}
    values = spec.struct.unpack(msg)
    out = {
        name: _clean(name, code, v)
        for name, code, v in zip(spec.fields, _codes(spec), values, strict=True)
    }
    if midnight_ns is not None:
        out["ts_ns"] = midnight_ns + out["ts_since_midnight_ns"]
    return out


# ---------------------------------------------------------------- vectorised (numpy) decode
_NP = {"c": "S1", "H": ">u2", "I": ">u4", "Q": ">u8"}


def numpy_dtype(spec: MessageSpec) -> np.dtype:
    fields = [("msg_type", "S1"), ("stock_locate", ">u2"), ("tracking", ">u2"), ("ts6", "u1", (6,))]
    for name, code in spec.body:
        if code in _NP:
            fields.append((name, _NP[code]))
        else:  # "Ns"
            fields.append((name, f"S{int(code[:-1])}"))
    dt = np.dtype(fields)
    assert dt.itemsize == spec.length, (spec.type_char, dt.itemsize, spec.length)
    return dt


def decode_array(
    spec: MessageSpec, raw: np.ndarray, seq: np.ndarray, midnight_ns: int
) -> pl.DataFrame:
    """``raw``: (n, length) uint8 rows of one type -> typed Polars frame (schema per spec)."""
    rec = np.ascontiguousarray(raw).view(numpy_dtype(spec)).reshape(-1)
    ts6 = rec["ts6"].astype(np.int64)
    ts = np.zeros(len(rec), dtype=np.int64)
    for i in range(6):
        ts = (ts << 8) | ts6[:, i]
    cols: dict[str, pl.Series] = {
        "seq": pl.Series("seq", seq.astype(np.int64)),
        "ts_ns": pl.Series("ts_ns", ts + midnight_ns),
        "ts_since_midnight_ns": pl.Series("ts_since_midnight_ns", ts),
        "stock_locate": pl.Series("stock_locate", rec["stock_locate"].astype(np.int32)),
        "tracking": pl.Series("tracking", rec["tracking"].astype(np.int32)),
    }
    for name, code in spec.body:
        a = rec[name]
        if code in ("I", "Q"):
            cols[name] = pl.Series(name, a.astype(np.int64))
        elif code == "H":
            cols[name] = pl.Series(name, a.astype(np.int32))
        else:
            s = pl.Series(name, a).cast(pl.Binary).cast(pl.String).str.strip_chars_end(" ")
            cols[name] = s
    return pl.DataFrame(cols)


def frame_schema(spec: MessageSpec) -> dict[str, pl.DataType]:
    sch: dict[str, pl.DataType] = {
        "seq": pl.Int64,
        "ts_ns": pl.Int64,
        "ts_since_midnight_ns": pl.Int64,
        "stock_locate": pl.Int32,
        "tracking": pl.Int32,
        "symbol": pl.String,
    }
    for name, code in spec.body:
        sch[name] = pl.Int64 if code in ("I", "Q") else pl.Int32 if code == "H" else pl.String
    sch["ingested_at_ns"] = pl.Int64
    return sch


# ---------------------------------------------------------------- parts -> clean/itch_messages
def read_part(path: str | Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, bytes]:
    """Index a pass-1 part file (``[8-byte seq][2-byte len][msg]``...).

    Returns (seq int64[n], msg_offset int64[n], length int32[n], raw bytes)."""
    data = Path(path).read_bytes()
    n_est = len(data) // 20 + 1
    seq = np.empty(n_est, dtype=np.int64)
    off = np.empty(n_est, dtype=np.int64)
    ln = np.empty(n_est, dtype=np.int32)
    i = 0
    pos = 0
    n = len(data)
    from_bytes = int.from_bytes
    while pos < n:
        if i == len(seq):
            seq.resize(i * 2, refcheck=False)
            off.resize(i * 2, refcheck=False)
            ln.resize(i * 2, refcheck=False)
        length = (data[pos + 8] << 8) | data[pos + 9]
        seq[i] = from_bytes(data[pos : pos + 8], "big")
        off[i] = pos + 10
        ln[i] = length
        i += 1
        pos += 10 + length
    if pos != n:
        raise ValueError(f"{path}: part ends mid-frame at {pos} != {n}")
    return seq[:i].copy(), off[:i].copy(), ln[:i].copy(), data


def decode_part_frames(path: str | Path, midnight_ns: int, locate_symbol: dict[int, str]):
    """Yield ``(type_char, frame)`` per message type present in a part (vectorised)."""
    seq, off, ln, data = read_part(path)
    buf = np.frombuffer(data, dtype=np.uint8)
    types = buf[off] if len(off) else np.empty(0, dtype=np.uint8)
    lookup = pl.DataFrame(
        {
            "stock_locate": pl.Series(list(locate_symbol), dtype=pl.Int32),
            "symbol": pl.Series(list(locate_symbol.values()), dtype=pl.String),
        }
    )
    for tb in np.unique(types):
        spec = BY_BYTE.get(int(tb))
        mask = types == tb
        if spec is None:
            yield f"unknown_{int(tb):02x}", pl.DataFrame({"seq": seq[mask]})
            continue
        o = off[mask]
        if not np.all(ln[mask] == spec.length):
            raise ValueError(f"{path}: {spec.type_char} with wrong length")
        L = spec.length
        joined = b"".join([data[x : x + L] for x in o.tolist()])
        raw = np.frombuffer(joined, dtype=np.uint8).reshape(-1, L)
        df = decode_array(spec, raw, seq[mask], midnight_ns)
        df = df.join(lookup, on="stock_locate", how="left")
        yield spec.type_char, df


def _type_dir(t: str) -> str:
    """Partition value for a type (``h`` and ``H`` would collide on case-insensitive disks)."""
    return "h_lower" if t == "h" else t


def decode_parts(cfg, *, log=print) -> dict[str, int]:
    """Decode every finished pass-1 part into data/clean/itch_messages/date=/msg_type=/."""
    from lakekit.quality import assert_schema
    from lakekit.storage import is_done, partition_path, write_parquet
    from obl.itch.split import load_locates, part_paths
    from obl.util import peak_rss_mb

    midnight = day_midnight_ns(cfg.date, cfg.tz)
    locs = load_locates(cfg)
    written = 0
    rows: dict[str, int] = {}
    t0 = time.time()
    for part in part_paths(cfg):
        name = part.stem  # part-00000
        probe_path = partition_path(
            cfg.root,
            "clean",
            "itch_messages",
            filename=f"{name}.parquet",
            date=cfg.date,
            msg_type="S",
        )
        if is_done(probe_path):
            continue  # S is in every part, so its marker marks the whole part done
        ingested = time.time_ns()
        s_frame = None
        for t, df in decode_part_frames(part, midnight, locs):
            if not t.startswith("unknown"):
                sch = frame_schema(MESSAGE_SPECS[t])
                df = df.with_columns(pl.lit(ingested, dtype=pl.Int64).alias("ingested_at_ns"))
                df = df.select(list(sch))
                assert_schema(df, sch)
            if t == "S":
                s_frame = df  # written last: its marker means "this part is fully decoded"
                continue
            p = partition_path(
                cfg.root,
                "clean",
                "itch_messages",
                filename=f"{name}.parquet",
                date=cfg.date,
                msg_type=_type_dir(t),
            )
            write_parquet(df, p, sort_by="seq", overwrite=True, ingested_at_ns=ingested)
            rows[t] = rows.get(t, 0) + df.height
        if s_frame is None:
            raise ValueError(f"{part}: no S message (pass 1 always keeps S)")
        write_parquet(s_frame, probe_path, sort_by="seq", overwrite=True, ingested_at_ns=ingested)
        rows["S"] = rows.get("S", 0) + s_frame.height
        written += 1
        log(f"decode: {name} done ({time.time() - t0:.1f}s, peak RSS {peak_rss_mb():.0f} MB)")
    log(f"decode: {written} part(s) decoded; rows {rows}; peak RSS {peak_rss_mb():.0f} MB")
    return rows

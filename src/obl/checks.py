"""Quality and reconciliation checks C1..C15 (PLAN section 7) on ``lakekit.quality``.

Every check returns ``(n_checked, failing_rows, note)``. Checks are never loosened to pass: an
unexplained mismatch stays a failure and is explained in reports/dq_report.md.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from lakekit.quality import Check
from lakekit.storage import is_done, partition_path, read_marker, read_raw_json
from obl.book.derive import book_run_marker
from obl.itch.decode import day_midnight_ns
from obl.itch.split import load_manifest, part_paths

NASDAQ_CATEGORIES = ("Q", "G", "S")
C6_REASONS = ("UNKNOWN_ORDER_REF", "DUPLICATE_ORDER_REF", "OVER_EXECUTION", "OVER_CANCEL")
S_ORDER = ["O", "S", "Q", "M", "E", "C"]


@dataclass
class Ctx:
    cfg: object
    manifest: dict | None = None
    runs: dict[str, dict] = field(default_factory=dict)
    midnight: int = 0
    _cache: dict = field(default_factory=dict)

    @classmethod
    def load(cls, cfg) -> Ctx:
        c = cls(cfg=cfg, manifest=load_manifest(cfg), midnight=day_midnight_ns(cfg.date, cfg.tz))
        for s in cfg.targets:
            p = book_run_marker(cfg, s)
            if is_done(p):
                c.runs[s] = read_raw_json(p)
        return c

    # ---------------------------------------------------------------- data access
    @property
    def root(self) -> Path:
        return Path(self.cfg.root)

    def clean(self, t: str) -> pl.LazyFrame | None:
        d = self.root / "clean" / "itch_messages" / f"date={self.cfg.date}"
        d = d / f"msg_type={'h_lower' if t == 'h' else t}"
        files = sorted(d.glob("*.parquet"))
        return pl.scan_parquet(files) if files else None

    def final(self, table: str, symbol: str | None = None) -> pl.LazyFrame | None:
        base = self.root / ("quarantine" if table == "book_anomalies" else "final") / table
        pat = f"symbol={symbol}/*.parquet" if symbol else "symbol=*/*.parquet"
        files = sorted(base.glob(pat))
        return pl.scan_parquet(files) if files else None

    def reference(self) -> pl.DataFrame | None:
        p = partition_path(
            self.root, "clean", "reference_daily", filename="reference.parquet", date=self.cfg.date
        )
        return pl.read_parquet(p) if p.is_file() else None

    def r_info(self) -> pl.DataFrame:
        r = self.clean("R")
        if r is None:
            return pl.DataFrame(schema={"symbol": pl.String, "market_category": pl.String})
        return r.select("symbol", "market_category", "round_lot_size").collect()

    def category(self, symbol: str) -> str | None:
        r = self.r_info().filter(pl.col("symbol") == symbol)
        return r["market_category"][0] if r.height else None

    def nasdaq_listed(self, symbol: str) -> bool:
        return self.category(symbol) in NASDAQ_CATEGORIES

    def q_crosses(self) -> pl.DataFrame:
        if "q" not in self._cache:
            q = self.clean("Q")
            self._cache["q"] = (
                q.select(
                    "symbol", "seq", "ts_ns", "cross_type", "shares", "cross_price_e4"
                ).collect()
                if q is not None
                else pl.DataFrame(
                    schema={
                        "symbol": pl.String,
                        "seq": pl.Int64,
                        "ts_ns": pl.Int64,
                        "cross_type": pl.String,
                        "shares": pl.Int64,
                        "cross_price_e4": pl.Int64,
                    }
                )
            )
        return self._cache["q"]

    def et(self, clock: str) -> int:
        h, m, *s = (int(x) for x in clock.split(":"))
        return self.midnight + ((h * 60 + m) * 60 + (s[0] if s else 0)) * 10**9


def _df(rows: list[dict], schema: dict | None = None) -> pl.DataFrame:
    if not rows:
        return pl.DataFrame(schema=schema) if schema else pl.DataFrame()
    return pl.DataFrame(rows, schema=schema) if schema else pl.DataFrame(rows)


def clock_et(ctx: Ctx, ts_ns: int | None) -> str:
    if ts_ns is None:
        return "-"
    ns = ts_ns - ctx.midnight
    s, frac = divmod(ns, 10**9)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}.{frac:09d}"


# ================================================================== C1-C3 completeness
def c1_bytes(ctx: Ctx):
    m = ctx.manifest
    if m is None:
        return 1, _df([{"problem": "no pass-1 manifest"}])
    size_file = Path(ctx.cfg.itch_bin).with_suffix(".bin.size")
    recorded = int(size_file.read_text()) if size_file.is_file() else None
    bad = []
    if m["bytes_framed"] != m["file_size"]:
        bad.append({"problem": "bytes_framed != file_size", "value": str(m["bytes_framed"])})
    if recorded is not None and recorded != m["file_size"]:
        bad.append({"problem": "file_size != size recorded at decompress", "value": str(recorded)})
    if not m.get("ended_with_end_of_messages"):
        bad.append({"problem": "last message is not S/C", "value": ""})
    if m.get("stopped_after"):
        bad.append({"problem": "pass 1 stopped early (window cut)", "value": m["stopped_after"]})
    # every pass-1 part must frame cleanly to its last byte (catches a truncated part)
    for p in part_paths(ctx.cfg):
        err = _walk_part(p)
        if err:
            bad.append({"problem": f"truncated frame in {p.name}", "value": err})
    note = (
        f"{m['total_messages']:,} frames; bytes framed {m['bytes_framed']:,} vs file "
        f"{m['file_size']:,}; last message S/C: {m['ended_with_end_of_messages']}"
    )
    return m["total_messages"], _df(bad), note


def _walk_part(path) -> str:
    data = Path(path).read_bytes()
    pos, n = 0, len(data)
    while pos + 10 <= n:
        pos += 10 + ((data[pos + 8] << 8) | data[pos + 9])
    return "" if pos == n else f"frame chain ends at {pos} of {n} bytes"


def c2_source(ctx: Ctx):
    gz = Path(ctx.cfg.itch_gz)
    bad = []
    size = gz.stat().st_size if gz.is_file() else None
    if size != ctx.cfg.expected_gz_bytes:
        bad.append({"problem": "gz size", "value": str(size)})
    sha_file = Path(str(gz) + ".sha256")
    sha = sha_file.read_text().split()[0] if sha_file.is_file() else ""
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        bad.append({"problem": "sha256 not recorded", "value": sha})
    log = Path(ctx.cfg.root) / "logs" / "decompress.log"
    crc_ok = log.is_file() and "DECOMPRESS_OK" in log.read_text()
    if not crc_ok:
        bad.append({"problem": "gzip -dc CRC not confirmed (no DECOMPRESS_OK)", "value": ""})
    note = f"gz {size:,} bytes; sha256 {sha[:16]}...; gzip CRC OK: {crc_ok}" if size else ""
    return 3, _df(bad), note


def c3_counts(ctx: Ctx):
    m = ctx.manifest
    bad = []
    if m is None:
        return 0, _df([{"identity": "manifest missing", "left": "", "right": ""}])
    total_types = sum(m["counts"].values())
    if total_types != m["total_messages"]:
        bad.append(
            {
                "identity": "sum(per-type) == frames",
                "left": str(total_types),
                "right": str(m["total_messages"]),
            }
        )
    unknown = [k for k in m["counts"] if k.startswith("0x") or k not in _KNOWN]
    parts = part_paths(ctx.cfg)
    if len(parts) != m["n_parts"]:
        bad.append(
            {
                "identity": "finished parts == manifest n_parts",
                "left": str(len(parts)),
                "right": str(m["n_parts"]),
            }
        )
    in_parts = sum(read_marker(p)["n_target_messages"] for p in parts)
    dec = 0
    for p in parts:
        mk = partition_path(
            ctx.root, "clean", "itch_decode_runs", filename=f"{p.stem}.json", date=ctx.cfg.date
        )
        if is_done(mk):
            dec += sum(read_raw_json(mk).values())
    if dec != in_parts:
        bad.append(
            {
                "identity": "target msgs in parts == decoded rows",
                "left": str(in_parts),
                "right": str(dec),
            }
        )
    # per symbol: decoded rows by type == book input counts; book rows identities
    for sym in ctx.cfg.targets:
        run = ctx.runs.get(sym)
        if run is None:
            bad.append({"identity": f"{sym}: book run present", "left": "missing", "right": ""})
            continue
        if run["book_messages"] != run["mbo_msgs"] + run["q_only"]:
            bad.append(
                {
                    "identity": f"{sym}: book msgs == msgs with mbo + quarantine-only",
                    "left": str(run["book_messages"]),
                    "right": str(run["mbo_msgs"] + run["q_only"]),
                }
            )
        if run["rows"]["mbo_events"] != run["mbo_msgs"] + run["replace_in_rows"]:
            bad.append(
                {
                    "identity": f"{sym}: mbo rows == mbo msgs + replace-in rows",
                    "left": str(run["rows"]["mbo_events"]),
                    "right": str(run["mbo_msgs"] + run["replace_in_rows"]),
                }
            )
        mbo = ctx.final("mbo_events", sym)
        n_exec = (
            mbo.filter(pl.col("action").is_in(["EXEC", "EXEC_PX"]))
            .select(pl.len())
            .collect()
            .item()
            if mbo is not None
            else 0
        )
        mc = run["msg_counts"]
        exp_trades = n_exec + mc.get("P", 0) + mc.get("Q", 0)
        if run["rows"]["trades"] != exp_trades:
            bad.append(
                {
                    "identity": f"{sym}: trade rows == executions + P + Q",
                    "left": str(run["rows"]["trades"]),
                    "right": str(exp_trades),
                }
            )
        for t, n in mc.items():
            if t == "S":
                continue
            lf = ctx.clean(t)
            got = (
                lf.filter(pl.col("symbol") == sym).select(pl.len()).collect().item()
                if lf is not None
                else 0
            )
            if got != n:
                bad.append(
                    {
                        "identity": f"{sym}: decoded {t} rows == book input {t}",
                        "left": str(got),
                        "right": str(n),
                    }
                )
    note = (
        f"{m['total_messages']:,} messages, {len(m['counts'])} types, unknown types: "
        f"{unknown or 'none'}; {in_parts:,} target+S messages in parts = {dec:,} decoded rows"
    )
    return 3 + 4 * len(ctx.cfg.targets), _df(bad), note


_KNOWN = set("SRHAFECXDUPQBIYLVWKJhN")


# ================================================================== C4 session
def _s_events(ctx: Ctx) -> pl.DataFrame:
    s = ctx.clean("S")
    return s.select("seq", "event_code", "ts_ns").sort("seq").collect() if s is not None else None


def c4_order(ctx: Ctx):
    s = _s_events(ctx)
    codes = s["event_code"].to_list() if s is not None else []
    bad = [] if codes == S_ORDER else [{"expected": ",".join(S_ORDER), "got": ",".join(codes)}]
    note = "; ".join(f"{c} {clock_et(ctx, t)}" for c, t in zip(codes, s["ts_ns"], strict=True))
    return 1, _df(bad), note


def c4_times(ctx: Ctx):
    s = _s_events(ctx)
    bad = []
    for code, clock in (("Q", "09:30"), ("M", "16:00")):
        r = s.filter(pl.col("event_code") == code)
        t = r["ts_ns"][0] if r.height else None
        if t is None or not ctx.et(clock) <= t < ctx.et(clock) + 10**9:
            bad.append({"event": code, "expected": f"{clock}:00.x ET", "got": clock_et(ctx, t)})
    return 2, _df(bad), "S/Q and S/M must fall within their stated second"


# ================================================================== C5-C8 book
def c5_conservation(ctx: Ctx):
    bad, notes = [], []
    for sym in ctx.cfg.targets:
        run = ctx.runs.get(sym)
        if run is None:
            bad.append({"symbol": sym, "problem": "no full-day book run"})
            continue
        c = run["conservation"]
        rhs = c["executed"] + c["cancelled"] + c["deleted"] + c["replaced_out"] + c["live"]
        if not (c["identity_ok"] and c["requested_identity_ok"] and c["clamped"] == 0):
            bad.append(
                {
                    "symbol": sym,
                    "problem": f"added {c['added']} vs {rhs}; requested "
                    f"{c['requested']} vs {c['executed'] + c['cancelled'] + c['clamped']}; "
                    f"clamped {c['clamped']}",
                }
            )
        notes.append(f"{sym} {c['added']:,}={rhs:,}")
    return (
        len(ctx.cfg.targets),
        _df(bad),
        "added = exec+cancel+delete+replaced+live: " + "; ".join(notes),
    )


def _anomaly_counts(ctx: Ctx) -> pl.DataFrame:
    a = ctx.final("book_anomalies")
    if a is None:
        return pl.DataFrame(schema={"symbol": pl.String, "reason": pl.String, "n": pl.UInt32})
    return a.group_by("symbol", "reason").agg(pl.len().alias("n")).collect()


def c6_anomalies(ctx: Ctx):
    a = _anomaly_counts(ctx).filter(pl.col("reason").is_in(C6_REASONS)).sort("symbol", "reason")
    missing = [s for s in ctx.cfg.targets if s not in ctx.runs]
    if missing:
        a = pl.concat(
            [
                a,
                pl.DataFrame(
                    {
                        "symbol": missing,
                        "reason": ["NO_BOOK_RUN"] * len(missing),
                        "n": [0] * len(missing),
                    },
                    schema=a.schema,
                ),
            ]
        )
    other = _anomaly_counts(ctx).filter(~pl.col("reason").is_in(C6_REASONS))
    note = f"other quarantine reasons: {other.rows() or 'none'}"
    return len(ctx.cfg.targets) * len(C6_REASONS), a, note


def c7_time(ctx: Ctx):
    bad = []
    n = 0
    for sym in ctx.cfg.targets:
        frames = []
        for t in "RHAFECXDUPQBIYLJNKh":
            lf = ctx.clean(t)
            if lf is not None:
                frames.append(lf.filter(pl.col("symbol") == sym).select("seq", "ts_ns"))
        if not frames:
            continue
        df = pl.concat(frames).sort("seq").collect()
        n += df.height
        dup = df.height - df["seq"].n_unique()
        back = (df["ts_ns"].diff() < 0).sum()
        if dup or back:
            bad.append({"symbol": sym, "repeated_seq": dup, "ts_decreases": back})
        del df
    s = _s_events(ctx)
    if s is not None and (s["ts_ns"].diff() < 0).sum():
        bad.append({"symbol": "(S events)", "repeated_seq": 0, "ts_decreases": 1})
    return n, _df(bad), "per symbol, in seq order"


def c8_crossed(ctx: Ctx):
    bad, n = [], 0
    for sym in ctx.cfg.targets:
        b = ctx.final("bbo", sym)
        if b is None:
            continue
        df = (
            b.filter(pl.col("crossed") & (pl.col("session") == "regular"))
            .select("symbol", "seq", "ts_ns", "bid_px_e4", "ask_px_e4")
            .collect()
        )
        n += b.select(pl.len()).collect().item()
        if df.height:
            bad.append(df)
    out = pl.concat(bad) if bad else pl.DataFrame()
    return n, out, "bbo rows checked; crossed (bid > ask) during the regular session"


def c8_locked(ctx: Ctx):
    rows, n = [], 0
    for sym in ctx.cfg.targets:
        b = ctx.final("bbo", sym)
        if b is None:
            continue
        g = (
            b.group_by("session")
            .agg(pl.col("locked").sum().alias("locked"), pl.col("crossed").sum().alias("crossed"))
            .collect()
        )
        n += 1
        for r in g.iter_rows(named=True):
            if r["locked"] or (r["crossed"] and r["session"] != "regular"):
                rows.append({"symbol": sym, **r})
    return n, _df(rows), "locked (bid == ask) and crossed-outside-regular top-of-book rows"


# ================================================================== C9/C10 reconciliation
def cross_rows(ctx: Ctx, cross_type: str) -> list[dict]:
    """One row per target: Q cross facts, reference, diff, verdict."""
    ref = ctx.reference()
    q = ctx.q_crosses()
    out = []
    for sym in ctx.cfg.targets:
        cat = ctx.category(sym)
        nas = cat in NASDAQ_CATEGORIES
        qs = q.filter((pl.col("symbol") == sym) & (pl.col("cross_type") == cross_type))
        qpos = qs.filter(pl.col("shares") > 0)
        r = ref.filter(pl.col("symbol") == sym) if ref is not None else pl.DataFrame()
        col = "close_unadj_e4" if cross_type == "C" else "open_unadj_e4"
        ref_px = r[col][0] if r.height else None
        px = qpos["cross_price_e4"][0] if qpos.height == 1 else None
        diff = px - ref_px if (px is not None and ref_px is not None) else None
        row = {
            "symbol": sym,
            "category": cat,
            "listing": "Nasdaq" if nas else ("NYSE Arca" if cat == "P" else f"other ({cat})"),
            "q_all": "; ".join(
                f"{t} {s:,} sh @ {p}"
                for t, s, p in q.filter(pl.col("symbol") == sym)
                .sort("seq")
                .select("cross_type", "shares", "cross_price_e4")
                .iter_rows()
            )
            or "none",
            "n_q_pos": qpos.height,
            "cross_px_e4": px,
            "cross_shares": qpos["shares"][0] if qpos.height == 1 else 0,
            "cross_ts_ns": qpos["ts_ns"][0] if qpos.height == 1 else None,
            "ref_px_e4": ref_px,
            "split_factor": r["split_factor_exact"][0] if r.height else None,
            "diff_e4": diff,
            "diff_pct": round(100 * diff / ref_px, 4) if diff is not None and ref_px else None,
        }
        if nas:
            row["verdict"] = "MATCH" if diff == 0 else "FAIL"
            if ref_px is None:
                row["verdict"] = "NOT RUN (no reference)"
        else:
            row["verdict"] = "REPORTED"
        out.append(row)
    return out


def last_regular_print(ctx: Ctx, sym: str) -> dict:
    t = ctx.final("trades", sym)
    if t is None:
        return {}
    df = (
        t.filter(
            (pl.col("session") == "regular")
            & pl.col("printable")
            & ~pl.col("broken")
            & (pl.col("ts_ns") <= ctx.et("16:00"))
            & ~pl.col("trade_type").str.ends_with("cross")
        )
        .sort("seq")
        .tail(1)
        .collect()
    )
    if not df.height:
        return {}
    r = df.row(0, named=True)
    return {
        "price_e4": r["price_e4"],
        "ts_ns": r["ts_ns"],
        "trade_type": r["trade_type"],
        "shares": r["shares"],
    }


def c9_close(ctx: Ctx):
    rows = cross_rows(ctx, "C")
    nas = [r for r in rows if r["verdict"] != "REPORTED"]
    bad = [
        {k: r[k] for k in ("symbol", "n_q_pos", "cross_px_e4", "ref_px_e4", "diff_e4", "verdict")}
        for r in nas
        if r["verdict"] != "MATCH" or r["n_q_pos"] != 1
    ]
    arca = [r["symbol"] for r in rows if r["verdict"] == "REPORTED"]
    note = (
        "Nasdaq-listed: "
        + "; ".join(
            f"{r['symbol']} {r['cross_px_e4']} vs {r['ref_px_e4']} {r['verdict']}" for r in nas
        )
        + f". REPORTED (Arca-listed, see reconciliation.md): {', '.join(arca) or 'none'}"
    )
    return len(nas), _df(bad), note


def c10_open(ctx: Ctx):
    rows = cross_rows(ctx, "O")
    nas = [r for r in rows if r["verdict"] != "REPORTED"]
    bad = [
        {k: r[k] for k in ("symbol", "cross_px_e4", "ref_px_e4", "diff_e4", "diff_pct")}
        for r in nas
        if r["verdict"] != "MATCH"
    ]
    note = "; ".join(f"{r['symbol']} {r['cross_px_e4']} vs {r['ref_px_e4']}" for r in nas)
    return len(nas), _df(bad), note


# ================================================================== C11-C13
def c11_gaps(ctx: Ctx):
    rows = []
    start, end = ctx.et(ctx.cfg.regular_hours[0]), ctx.et(ctx.cfg.regular_hours[1])
    n_min = (end - start) // (60 * 10**9)
    halts = ctx.clean("H")
    hdf = halts.collect() if halts is not None else None
    for sym in ctx.cfg.targets:
        frames = []
        for t in "AFECXDUPQ":
            lf = ctx.clean(t)
            if lf is not None:
                frames.append(lf.filter(pl.col("symbol") == sym).select("ts_ns"))
        if not frames:
            continue
        mins = (
            pl.concat(frames)
            .filter((pl.col("ts_ns") >= start) & (pl.col("ts_ns") < end))
            .select(((pl.col("ts_ns") - start) // (60 * 10**9)).alias("m"))
            .unique()
            .collect()["m"]
        )
        gaps = sorted(set(range(n_min)) - set(mins.to_list()))
        if gaps:
            halted = (
                hdf.filter((pl.col("symbol") == sym) & (pl.col("trading_state") != "T")).height
                if hdf is not None
                else 0
            )
            rows.append(
                {
                    "symbol": sym,
                    "gap_minutes": len(gaps),
                    "first_gaps_et": ", ".join(
                        clock_et(ctx, start + g * 60 * 10**9)[:5] for g in gaps[:8]
                    ),
                    "covered_by_halt": "yes" if halted else "no H halt",
                }
            )
    return len(ctx.cfg.targets) * n_min, _df(rows), f"{n_min} regular-hours minutes per symbol"


def c12_halts(ctx: Ctx):
    h = ctx.clean("H")
    df = (
        h.filter(pl.col("symbol").is_in(list(ctx.cfg.targets)))
        .select("symbol", "ts_ns", "trading_state", "reason")
        .collect()
        if h is not None
        else pl.DataFrame()
    )
    bad = df.filter(pl.col("trading_state") != "T") if df.height else df
    note = "; ".join(f"{s} {st} at {clock_et(ctx, t)}" for s, t, st, _ in df.iter_rows())
    return df.height, bad, note


def c13_corrections(ctx: Ctx):
    a = _anomaly_counts(ctx).filter(pl.col("reason") == "ORPHAN_BROKEN_TRADE")
    b = ctx.clean("B")
    tgt_b = b.select(pl.len()).collect().item() if b is not None else 0
    file_b = (ctx.manifest or {}).get("counts", {}).get("B", 0)
    per = {s: ctx.runs[s]["msg_counts"].get("B", 0) for s in ctx.runs}
    vols = {s: (ctx.runs[s]["printed_volume"], ctx.runs[s]["corrected_volume"]) for s in ctx.runs}
    note = (
        f"B messages for targets: {tgt_b} ({per}); file-wide B count (pass-1 manifest): "
        f"{file_b:,}. Printed vs corrected volume: "
        + "; ".join(f"{s} {p:,}/{c:,}" for s, (p, c) in vols.items())
    )
    if tgt_b == 0:
        note += (
            ". Corrections are demonstrated by the test scenario (PLAN 4.3 step 9), not by this "
            "day's target data."
        )
    return tgt_b, a, note


# ================================================================== C14/C15 volume
def printed_volume(ctx: Ctx, sym: str) -> int:
    t = ctx.final("trades", sym)
    if t is None:
        return 0
    return (
        t.filter(pl.col("printable") & ~pl.col("broken"))
        .select(pl.col("shares").sum())
        .collect()
        .item()
        or 0
    )


def c14_volume(ctx: Ctx):
    ref = ctx.reference()
    rows, bad = [], []
    for sym in ctx.cfg.targets:
        r = ref.filter(pl.col("symbol") == sym) if ref is not None else pl.DataFrame()
        if not r.height:
            bad.append(
                {"symbol": sym, "nasdaq_volume": None, "volume_unadj": None, "share_pct": None}
            )
            continue
        v = printed_volume(ctx, sym)
        share = 100 * v / r["volume_unadj"][0]
        rows.append(f"{sym} {share:.1f}%")
        if not 5 <= share <= 50:
            bad.append(
                {
                    "symbol": sym,
                    "nasdaq_volume": v,
                    "volume_unadj": r["volume_unadj"][0],
                    "share_pct": round(share, 2),
                }
            )
    return (
        len(ctx.cfg.targets),
        _df(bad),
        "Nasdaq printed / consolidated (unadj): " + "; ".join(rows),
    )


def cross_consistency_rows(ctx: Ctx) -> list[dict]:
    q = ctx.q_crosses()
    c = ctx.clean("C")
    rows = []
    for r in q.sort("symbol", "seq").iter_rows(named=True):
        sym, ts = r["symbol"], r["ts_ns"]
        if c is not None:
            cn = c.filter((pl.col("symbol") == sym) & (pl.col("printable") == "N"))
            at = cn.filter(pl.col("ts_ns") == ts).select(pl.col("executed_shares").sum())
            at = at.collect().item() or 0
            win = (
                cn.filter((pl.col("ts_ns") - ts).abs() <= 10**9)
                .select(pl.col("executed_shares").sum())
                .collect()
                .item()
                or 0
            )
        else:
            at = win = 0
        t = ctx.final("trades", sym)
        lit_at = (
            t.filter(
                (pl.col("ts_ns") == ts) & pl.col("trade_type").is_in(["lit", "lit_px", "hidden"])
            )
            .select(pl.col("shares").sum())
            .collect()
            .item()
            or 0
            if t is not None
            else 0
        )
        m = ctx.final("mbo_events", sym)
        dels = (
            m.filter((pl.col("action") == "DELETE") & ((pl.col("ts_ns") - ts).abs() <= 10**9))
            .select(pl.len(), -pl.col("shares_delta").sum())
            .collect()
            .row(0)
            if m is not None
            else (0, 0)
        )
        rows.append(
            {
                "symbol": sym,
                "nasdaq_listed": ctx.nasdaq_listed(sym),
                "cross_type": r["cross_type"],
                "q_shares": r["shares"],
                "c_n_shares_at_ts": at,
                "c_n_shares_1s": win,
                "printable_execs_at_ts": lit_at,
                "deletes_1s": dels[0],
                "deleted_shares_1s": dels[1] or 0,
                "result": "OK" if at == r["shares"] else "MISMATCH",
            }
        )
    return rows


def c15_cross_volume(ctx: Ctx):
    rows = cross_consistency_rows(ctx)
    bad = [
        {
            k: r[k]
            for k in (
                "symbol",
                "cross_type",
                "q_shares",
                "c_n_shares_at_ts",
                "c_n_shares_1s",
                "printable_execs_at_ts",
            )
        }
        for r in rows
        if r["nasdaq_listed"] and r["result"] != "OK"
    ]
    other = [
        f"{r['symbol']} {r['cross_type']} {r['result']}" for r in rows if not r["nasdaq_listed"]
    ]
    n_exec = sum(r["printable_execs_at_ts"] for r in rows)
    note = (
        f"report-only (Arca-listed): {'; '.join(other)}. Printable E/C/P shares at the cross "
        f"timestamps (all crosses): {n_exec}"
    )
    return sum(r["nasdaq_listed"] for r in rows), _df(bad), note


# ================================================================== registry
def all_checks() -> list[Check]:
    return [
        Check(
            "C1 bytes framed == file size",
            "error",
            "Sum(2 + length) over all frames == itch.bin size; last message S/C.",
            c1_bytes,
        ),
        Check("C2 source file", "error", ".gz size, sha256 recorded, gzip CRC OK.", c2_source),
        Check(
            "C3 count identities",
            "error",
            "Per-type counts sum to frames; parts == decoded rows; book row identities.",
            c3_counts,
        ),
        Check("C4 session order", "error", "Exactly S O,S,Q,M,E,C in that order.", c4_order),
        Check("C4b session times", "warn", "S/Q at 09:30:00.x ET, S/M at 16:00:00.x ET.", c4_times),
        Check(
            "C5 share conservation",
            "error",
            "added = executed + cancelled + deleted + replaced-out + live; requested = "
            "executed + cancelled + clamped; clamped 0.",
            c5_conservation,
        ),
        Check(
            "C6 referential integrity",
            "error",
            "UNKNOWN_ORDER_REF / DUPLICATE_ORDER_REF / OVER_EXECUTION / OVER_CANCEL = 0.",
            c6_anomalies,
        ),
        Check("C7 time order", "error", "ts non-decreasing and seq unique per symbol.", c7_time),
        Check(
            "C8 crossed book (regular)", "error", "No bid > ask in the regular session.", c8_crossed
        ),
        Check(
            "C8b locked / crossed outside regular",
            "warn",
            "Locked top of book, and crossed moments outside regular hours, reported.",
            c8_locked,
        ),
        Check(
            "C9 closing cross vs official close",
            "error",
            "Nasdaq-listed: one Q 'C' with shares > 0 whose price == reference unadjusted "
            "close. Arca-listed: REPORTED in reconciliation.md.",
            c9_close,
        ),
        Check(
            "C10 opening cross vs reference open",
            "warn",
            "Nasdaq-listed Q 'O' price == reference unadjusted open.",
            c10_open,
        ),
        Check(
            "C11 gap minutes (regular hours)",
            "warn",
            "Regular-hours minutes with zero book/trade messages, per symbol.",
            c11_gaps,
        ),
        Check("C12 halts", "warn", "Target trading states from H messages are all T.", c12_halts),
        Check(
            "C13 corrections",
            "error",
            "Every B refers to an earlier trade (orphans = 0).",
            c13_corrections,
        ),
        Check(
            "C14 volume share sanity",
            "warn",
            "Nasdaq printed volume / consolidated volume_unadj in the 5-50% band.",
            c14_volume,
        ),
        Check(
            "C15 cross volume consistency",
            "error",
            "Nasdaq-listed crosses: sum of printable-N C shares at the Q ts == Q shares.",
            c15_cross_volume,
        ),
    ]


def gz_sha256(cfg) -> str:
    p = Path(str(cfg.itch_gz) + ".sha256")
    return p.read_text().split()[0] if p.is_file() else "(not recorded)"


def gz_size(cfg) -> int | None:
    return os.path.getsize(cfg.itch_gz) if Path(cfg.itch_gz).is_file() else None

"""Reference daily bars -> ``data/clean/reference_daily`` (unadjusted), PLAN section 4.5.

Source (P5 evidence, CLAUDE.md): Yahoo's chart API, the endpoint the yfinance package wraps,
fetched as raw JSON (the yfinance package itself times out through this VM's proxy; Stooq
answers with a JavaScript bot-challenge page). ``close``/``open``/``volume`` there are
split-adjusted only (``adjclose`` is the dividend-adjusted one and is not used).

Unadjusting: split_factor = product of (numerator / denominator) over split events after the
trading day, read from the same API (never typed in). close_unadj = close x split_factor;
volume_unadj = volume / split_factor (volume is split-adjusted the opposite way to price).
All arithmetic is exact (Fraction); a non-integer result is recorded in ``note``, never rounded
silently.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from fractions import Fraction
from pathlib import Path

import polars as pl

from lakekit.conventions import dollars_str_to_e4
from lakekit.quality import assert_schema
from lakekit.storage import partition_path, write_parquet

SOURCE = "yahoo_chart_v8 (yfinance endpoint, auto_adjust=False equivalent)"
REF_SCHEMA = {
    "symbol": pl.String,
    "date": pl.String,
    "source": pl.String,
    "open_e4": pl.Int64,
    "close_e4": pl.Int64,
    "volume": pl.Int64,
    "split_factor": pl.Float64,
    "split_factor_exact": pl.String,
    "close_unadj_e4": pl.Int64,
    "open_unadj_e4": pl.Int64,
    "volume_unadj": pl.Int64,
    "note": pl.String,
    "fetched_at_ns": pl.Int64,
}
QUAR_SCHEMA = {"symbol": pl.String, "date": pl.String, "reason": pl.String, "detail": pl.String}
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"


def float_to_e4(x: float) -> tuple[int, str]:
    """Float -> e4 via its shortest repr, rounded half-even to 4 dp; returns (e4, note)."""
    d = Decimal(repr(x))
    q = d.quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)
    note = "" if q == d else f"{repr(x)} rounded to {q}"
    return dollars_str_to_e4(str(q)), note


def split_factor_after(splits: dict, day: str) -> Fraction:
    cutoff = datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp() + 86400
    f = Fraction(1)
    for ev in splits.values():
        if ev["date"] >= cutoff:
            f *= Fraction(int(ev["numerator"]), int(ev["denominator"]))
    return f


def build_rows(sym: str, day_json: dict, splits_json: dict, day: str, fetched_ns: int):
    """Return (row | None, quarantine row | None) for one symbol."""
    res = day_json["chart"]["result"][0]
    dates = [datetime.fromtimestamp(t, UTC).date().isoformat() for t in res.get("timestamp", [])]
    if day not in dates:
        return None, {"symbol": sym, "date": day, "reason": "MISSING_DATE", "detail": str(dates)}
    i = dates.index(day)
    q = res["indicators"]["quote"][0]
    if q["close"][i] is None or q["open"][i] is None or q["volume"][i] is None:
        return None, {"symbol": sym, "date": day, "reason": "NULL_VALUE", "detail": str(q)}
    close_e4, n1 = float_to_e4(q["close"][i])
    open_e4, n2 = float_to_e4(q["open"][i])
    volume = int(q["volume"][i])
    splits = splits_json["chart"]["result"][0].get("events", {}).get("splits", {})
    f = split_factor_after(splits, day)
    notes = [n for n in (n1 and f"close {n1}", n2 and f"open {n2}") if n]
    cu, ou, vu = close_e4 * f, open_e4 * f, Fraction(volume) / f
    for name, v in (("close_unadj_e4", cu), ("open_unadj_e4", ou), ("volume_unadj", vu)):
        if v.denominator != 1:
            notes.append(f"{name} not an integer ({v}); floored")
    return {
        "symbol": sym,
        "date": day,
        "source": SOURCE,
        "open_e4": open_e4,
        "close_e4": close_e4,
        "volume": volume,
        "split_factor": float(f),
        "split_factor_exact": str(f),
        "close_unadj_e4": cu.numerator // cu.denominator,
        "open_unadj_e4": ou.numerator // ou.denominator,
        "volume_unadj": vu.numerator // vu.denominator,
        "note": "; ".join(notes),
        "fetched_at_ns": fetched_ns,
    }, None


def _fetch_if_missing(raw: Path, sym: str) -> None:
    from lakekit.http import HttpClient
    from obl.netenv import env_transport

    base = URL.format(sym=sym)
    targets = {
        raw / f"yahoo_chart_{sym}_day.json": {
            "period1": 1548633600,
            "period2": 1549065600,
            "interval": "1d",
        },
        raw / f"yahoo_chart_{sym}_splits.json": {
            "period1": 1548633600,
            "period2": int(time.time()),
            "interval": "3mo",
            "events": "split",
        },
    }
    for path, params in targets.items():
        if path.is_file():
            continue
        with HttpClient(
            base, 0.5, headers={"User-Agent": "Mozilla/5.0"}, transport=env_transport(base)
        ) as c:
            path.write_text(json.dumps(c.get_json("", params)))


def reference_path(cfg) -> Path:
    return partition_path(
        cfg.root, "clean", "reference_daily", filename="reference.parquet", date=cfg.date
    )


def run_reference(cfg, *, raw_dir: str | Path | None = None, force: bool = False, log=print) -> int:
    """Build clean/reference_daily from data/raw/reference (fetching only missing raw files).
    Skipped when already built, so `obl all` never touches the network after the first run."""
    from lakekit.storage import is_done

    if is_done(reference_path(cfg)) and not force:
        log("reference: skipped (clean/reference_daily done)")
        return 0
    raw = Path(raw_dir) if raw_dir else Path(cfg.root) / "raw" / "reference"
    rows, quar = [], []
    for sym in cfg.targets:
        try:
            _fetch_if_missing(raw, sym)
            dj = json.loads((raw / f"yahoo_chart_{sym}_day.json").read_text())
            sj = json.loads((raw / f"yahoo_chart_{sym}_splits.json").read_text())
            fetched = int((raw / f"yahoo_chart_{sym}_day.json").stat().st_mtime * 1e9)
            row, q = build_rows(sym, dj, sj, cfg.date, fetched)
        except Exception as exc:  # unreachable source -> quarantine, never a silent pass
            row, q = (
                None,
                {
                    "symbol": sym,
                    "date": cfg.date,
                    "reason": "SOURCE_UNAVAILABLE",
                    "detail": f"{type(exc).__name__}: {exc}",
                },
            )
        if row:
            rows.append(row)
        if q:
            quar.append(q)
    df = pl.DataFrame(rows, schema=REF_SCHEMA)
    assert_schema(df, REF_SCHEMA)
    write_parquet(df, reference_path(cfg), sort_by="symbol", overwrite=True)
    qp = partition_path(
        cfg.root, "quarantine", "reference_daily", filename="reference.parquet", date=cfg.date
    )
    write_parquet(pl.DataFrame(quar, schema=QUAR_SCHEMA), qp, overwrite=True)
    for r in rows:
        log(
            f"reference {r['symbol']}: close {r['close_e4']} x {r['split_factor_exact']} -> "
            f"unadj {r['close_unadj_e4']}; open unadj {r['open_unadj_e4']}; volume "
            f"{r['volume']:,} -> unadj {r['volume_unadj']:,} {r['note']}"
        )
    for q in quar:
        log(f"reference {q['symbol']}: QUARANTINED {q['reason']} {q['detail'][:200]}")
    return 0

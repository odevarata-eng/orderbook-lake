"""1-minute bars + VWAP from ``final/trades`` (B3), Polars, one symbol at a time.

Printable, non-broken trades only. Minutes are aligned to ET midnight (UTC offsets are whole
hours, so epoch-aligned 1-minute windows are ET-aligned). ``vwap_e4`` is
round-half-even(sum(price_e4 * shares) / sum(shares)) computed in int64 - no float output.
Empty minutes produce no row.
"""

from __future__ import annotations

import time
from pathlib import Path

import polars as pl

from lakekit.quality import assert_schema
from lakekit.storage import is_done, partition_path, write_parquet

MINUTE_NS = 60 * 10**9
BARS_SCHEMA = {
    "symbol": pl.String,
    "minute_start_ns": pl.Int64,
    "session": pl.String,
    "trade_type": pl.String,
    "open_e4": pl.Int64,
    "high_e4": pl.Int64,
    "low_e4": pl.Int64,
    "close_e4": pl.Int64,
    "volume": pl.Int64,
    "n_trades": pl.UInt32,
    "vwap_e4": pl.Int64,
}


def half_even_div(num: pl.Expr, den: pl.Expr) -> pl.Expr:
    q = num // den
    r = num - q * den
    up = (2 * r > den) | ((2 * r == den) & (q % 2 == 1))
    return q + up.cast(pl.Int64)


def bars_frame(trades: pl.LazyFrame) -> pl.DataFrame:
    t = (
        trades.filter(pl.col("printable") & ~pl.col("broken") & (pl.col("shares") > 0))
        .select("symbol", "seq", "ts_ns", "session", "trade_type", "price_e4", "shares")
        .sort("ts_ns", "seq")
        .collect()
    )
    if not t.height:
        return pl.DataFrame(schema=BARS_SCHEMA)
    out = (
        t.group_by_dynamic(
            "ts_ns",
            every=f"{MINUTE_NS}i",
            group_by=["symbol", "session", "trade_type"],
            start_by="window",
        )
        .agg(
            pl.col("price_e4").first().alias("open_e4"),
            pl.col("price_e4").max().alias("high_e4"),
            pl.col("price_e4").min().alias("low_e4"),
            pl.col("price_e4").last().alias("close_e4"),
            pl.col("shares").sum().alias("volume"),
            pl.len().alias("n_trades"),
            (pl.col("price_e4") * pl.col("shares")).sum().alias("_pv"),
        )
        .rename({"ts_ns": "minute_start_ns"})
        .with_columns(half_even_div(pl.col("_pv"), pl.col("volume")).alias("vwap_e4"))
        .drop("_pv")
        .select(list(BARS_SCHEMA))
        .sort("symbol", "minute_start_ns", "session", "trade_type")
    )
    assert_schema(out, BARS_SCHEMA)
    return out


def bars_path(cfg, symbol: str) -> Path:
    return partition_path(
        cfg.root, "final", "bars_1m", filename="bars.parquet", date=cfg.date, symbol=symbol
    )


def run_bars(cfg, *, force: bool = False, log=print) -> int:
    from obl.book.derive import symbol_done
    from obl.itch.split import load_manifest

    manifest = load_manifest(cfg)
    for sym in cfg.targets:
        p = bars_path(cfg, sym)
        files = sorted(Path(cfg.root, "final", "trades", f"symbol={sym}").glob("*.parquet"))
        if not files or not symbol_done(cfg, sym, manifest):
            log(f"bars {sym}: no full-day trades; not built")
            continue
        if is_done(p) and not force:
            log(f"bars {sym}: skipped (done)")
            continue
        df = bars_frame(pl.scan_parquet(files))
        write_parquet(df, p, overwrite=True, ingested_at_ns=time.time_ns())
        log(f"bars {sym}: {df.height:,} bars, volume {df['volume'].sum():,}")
    return 0


def demo_bars(cfg, *, symbol: str = "AAPL", out=print) -> None:
    from obl.itch.decode import day_midnight_ns

    p = bars_path(cfg, symbol)
    if not p.is_file():
        return
    mid = day_midnight_ns(cfg.date, cfg.tz)
    lo, hi = mid + (9 * 60 + 30) * MINUTE_NS, mid + (9 * 60 + 35) * MINUTE_NS
    df = (
        pl.read_parquet(p)
        .filter((pl.col("minute_start_ns") >= lo) & (pl.col("minute_start_ns") < hi))
        .group_by("minute_start_ns")
        .agg(
            pl.col("volume").sum(),
            pl.col("n_trades").sum(),
            pl.col("high_e4").max(),
            pl.col("low_e4").min(),
        )
        .sort("minute_start_ns")
    )
    out(f"{symbol} 1-minute bars 09:30-09:35 ET (all trade types; per-type rows in bars_1m):")
    for r in df.iter_rows(named=True):
        m = (r["minute_start_ns"] - mid) // MINUTE_NS
        out(
            f"  {m // 60:02d}:{m % 60:02d}  high {r['high_e4'] / 1e4:.4f}  low "
            f"{r['low_e4'] / 1e4:.4f}  volume {r['volume']:>9,}  trades {r['n_trades']:,}"
        )

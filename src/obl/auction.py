"""Closing-auction diagnostics from NOII (B1): ``final/noii_close`` + reconciliation section.

Nasdaq-listed targets only (R category Q/G/S), cross type ``C``, from ``auction_window`` start
(15:50 ET) to 16:00. Polars only, one symbol at a time. Reports what the file shows; no expected
outcome is typed in.
"""

from __future__ import annotations

import time
from pathlib import Path

import polars as pl

from lakekit.quality import assert_schema
from lakekit.storage import partition_path, write_parquet

NOII_SCHEMA = {
    "seq": pl.Int64,
    "ts_ns": pl.Int64,
    "symbol": pl.String,
    "paired_shares": pl.Int64,
    "imbalance_shares": pl.Int64,
    "imbalance_dir": pl.String,
    "far_px_e4": pl.Int64,
    "near_px_e4": pl.Int64,
    "ref_px_e4": pl.Int64,
    "cross_type": pl.String,
    "ingested_at_ns": pl.Int64,
}
POINTS = ("15:50", "15:55", "15:59")


def noii_close_frame(noii: pl.LazyFrame, symbol: str, start_ns: int, end_ns: int, ingested: int):
    return (
        noii.filter(
            (pl.col("symbol") == symbol)
            & (pl.col("cross_type") == "C")
            & (pl.col("ts_ns") >= start_ns)
            & (pl.col("ts_ns") <= end_ns)
        )
        .select(
            "seq",
            "ts_ns",
            "symbol",
            "paired_shares",
            "imbalance_shares",
            pl.col("imbalance_direction").alias("imbalance_dir"),
            pl.col("far_price_e4").alias("far_px_e4"),
            pl.col("near_price_e4").alias("near_px_e4"),
            pl.col("current_ref_price_e4").alias("ref_px_e4"),
            "cross_type",
            pl.lit(ingested, dtype=pl.Int64).alias("ingested_at_ns"),
        )
        .sort("seq")
        .collect()
    )


def diagnostics(df: pl.DataFrame, et, q_px: int | None, q_shares: int | None, q_ts: int | None):
    """Rows at 15:50 / 15:55 / 15:59 (first NOII at or after each time) and the last NOII
    before the cross, with |near - Q| and |far - Q| in e4."""
    out = []
    picks = [(p, df.filter(pl.col("ts_ns") >= et(p)).head(1)) for p in POINTS]
    before = df.filter(pl.col("ts_ns") < q_ts) if q_ts is not None else df
    picks.append(("last before cross", before.tail(1)))
    for label, r in picks:
        if not r.height:
            out.append({"point": label, "ts": None})
            continue
        row = r.row(0, named=True)
        out.append(
            {
                "point": label,
                "ts": row["ts_ns"],
                "paired": row["paired_shares"],
                "imbalance": row["imbalance_shares"],
                "dir": row["imbalance_dir"],
                "near": row["near_px_e4"],
                "far": row["far_px_e4"],
                "ref": row["ref_px_e4"],
                "near_diff": abs(row["near_px_e4"] - q_px) if q_px and row["near_px_e4"] else None,
                "far_diff": abs(row["far_px_e4"] - q_px) if q_px and row["far_px_e4"] else None,
                "paired_vs_q": (row["paired_shares"] - q_shares) if q_shares is not None else None,
            }
        )
    return out


def run_auction(ctx, *, log=print) -> dict:
    """Write final/noii_close per Nasdaq-listed target; return the diagnostics per symbol."""
    from obl.checks import NASDAQ_CATEGORIES

    cfg = ctx.cfg
    noii = ctx.clean("I")
    q = ctx.q_crosses()
    start, end = ctx.et(cfg.auction_window[0]), ctx.et(cfg.auction_window[1])
    ingested = time.time_ns()
    res: dict = {"nasdaq": {}, "other": {}}
    for sym in cfg.targets:
        cat = ctx.category(sym)
        if noii is None:
            break
        if cat not in NASDAQ_CATEGORIES:
            n = noii.filter(pl.col("symbol") == sym).select(pl.len()).collect().item()
            res["other"][sym] = {"category": cat, "n_noii": n}
            continue
        df = noii_close_frame(noii, sym, start, end, ingested)
        assert_schema(df, NOII_SCHEMA)
        p = partition_path(
            cfg.root, "final", "noii_close", filename="noii.parquet", date=cfg.date, symbol=sym
        )
        write_parquet(df, p, sort_by="seq", overwrite=True, ingested_at_ns=ingested)
        qc = q.filter((pl.col("symbol") == sym) & (pl.col("cross_type") == "C"))
        q_px = qc["cross_price_e4"][0] if qc.height else None
        q_sh = qc["shares"][0] if qc.height else None
        q_ts = qc["ts_ns"][0] if qc.height else None
        res["nasdaq"][sym] = {
            "n_noii": df.height,
            "q_px": q_px,
            "q_shares": q_sh,
            "rows": diagnostics(df, ctx.et, q_px, q_sh, q_ts),
        }
        log(f"auction {sym}: {df.height} closing NOII rows 15:50-16:00 -> {Path(p).name}")
    return res


def render(ctx, res: dict) -> str:
    from obl.checks import clock_et

    lines = [
        "## Closing-auction diagnostics from NOII (B1)",
        "",
        "Closing (`C`) NOII messages from 15:50 ET to 16:00 ET for Nasdaq-listed targets "
        "(`final/noii_close`). Each point is the first NOII at or after that time; the last row "
        "is the last NOII before the Q cross. Prices in e4 (1/10,000 $). `|near-Q|` and "
        "`|far-Q|` are distances to the Q closing-cross price; `paired-Q` is paired shares "
        "minus Q cross shares.",
        "",
    ]
    for sym, d in res["nasdaq"].items():
        lines += [
            f"### {sym} (Q close {d['q_px']} e4, {d['q_shares']:,} shares; {d['n_noii']} NOII)",
            "",
            "| Point | Time ET | Paired | Imbalance | Dir | Near | Far | Ref | abs(near-Q) "
            "| abs(far-Q) | paired-Q |",
            "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for r in d["rows"]:
            if r["ts"] is None:
                lines.append(f"| {r['point']} | none | | | | | | | | | |")
                continue
            lines.append(
                f"| {r['point']} | {clock_et(ctx, r['ts'])} | {r['paired']:,} | "
                f"{r['imbalance']:,} | {r['dir']} | {r['near']} | {r['far']} | {r['ref']} | "
                f"{r['near_diff']} | {r['far_diff']} | {r['paired_vs_q']:,} |"
            )
        lines.append("")
    if res["other"]:
        lines.append(
            "Arca-listed targets (not diagnosed): "
            + "; ".join(
                f"{s} has {v['n_noii']} NOII messages in the file (R category {v['category']})"
                for s, v in res["other"].items()
            )
            + "."
        )
        lines.append("")
    return "\n".join(lines)

"""``obl check`` -> reports/dq_report.md + reports/reconciliation.md; ``obl demo``."""

from __future__ import annotations

import json
import time
from pathlib import Path

from lakekit.quality import has_errors, render_markdown, run_checks
from obl import checks as C
from obl.auction import render as render_auction
from obl.auction import run_auction


def _fmt_px(e4) -> str:
    return "-" if e4 is None else f"{e4 / 10_000:,.4f}"


def _status(r) -> str:
    if r.passed:
        return "PASS"
    return "WARN" if r.severity == "warn" else "FAIL"


def reconciliation_md(ctx: C.Ctx, auction_res: dict) -> tuple[str, list[dict]]:
    close = C.cross_rows(ctx, "C")
    opens = {r["symbol"]: r for r in C.cross_rows(ctx, "O")}
    cc = C.cross_consistency_rows(ctx)
    ref = ctx.reference()
    rows_out = []
    lines = [
        "# Reconciliation: Nasdaq ITCH 2019-01-30 vs reference daily bars",
        "",
        f"Generated {time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())} by `obl check`. "
        "Reference: Yahoo chart API (the yfinance endpoint), split-adjusted close/open/volume "
        "unadjusted "
        "with split factors read from the same API (`clean/reference_daily`). Prices in $ "
        "(exact e4 / 10,000).",
        "",
        "## Closing cross (C9) and volume share (C14)",
        "",
        "| Symbol | Listing (R cat) | Nasdaq Q crosses in file | Nasdaq close cross | Last "
        "regular print <= 16:00 ET | Reference close (unadj) | Split factor | Diff (e4) | Diff % "
        "| Nasdaq printed volume | Consolidated volume_unadj | Nasdaq share % | C15 (close) "
        "| Verdict |",
        "| --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- "
        "| --- |",
    ]
    for r in close:
        sym = r["symbol"]
        lp = C.last_regular_print(ctx, sym)
        rr = ref.filter(ref["symbol"] == sym) if ref is not None else None
        vu = rr["volume_unadj"][0] if rr is not None and rr.height else None
        vol = C.printed_volume(ctx, sym)
        c15 = next((x for x in cc if x["symbol"] == sym and x["cross_type"] == "C"), None)
        lp_txt = (
            f"{_fmt_px(lp['price_e4'])} ({lp['trade_type']}, {lp['shares']} sh, "
            f"{C.clock_et(ctx, lp['ts_ns'])})"
            if lp
            else "none"
        )
        if r["verdict"] == "REPORTED":
            # Arca-listed: compare what the file has to the Arca official close; no outcome
            # assumed (an exact match would be "unexplained so far", not a pass)
            px = r["cross_px_e4"]
            d_cross = (px - r["ref_px_e4"]) if px is not None and r["ref_px_e4"] else None
            d_last = (lp["price_e4"] - r["ref_px_e4"]) if lp and r["ref_px_e4"] else None
            diff_txt = f"cross {d_cross if d_cross is not None else 'n/a'}; last print {d_last}"
            pct_txt = (
                f"last print {100 * d_last / r['ref_px_e4']:.4f}" if d_last is not None else "-"
            )
            cross_txt = (
                f"{_fmt_px(px)} x {r['cross_shares']:,}" if px is not None else "no Q with shares"
            )
        else:
            diff_txt = str(r["diff_e4"])
            pct_txt = str(r["diff_pct"])
            cross_txt = f"{_fmt_px(r['cross_px_e4'])} x {r['cross_shares']:,}"
        share = f"{100 * vol / vu:.2f}" if vu else "-"
        lines.append(
            f"| {sym} | {r['listing']} ({r['category']}) | {r['q_all']} | {cross_txt} | {lp_txt} "
            f"| {_fmt_px(r['ref_px_e4'])} | {r['split_factor']} | {diff_txt} | {pct_txt} | "
            f"{vol:,} | {f'{vu:,}' if vu is not None else '-'} | {share} | "
            f"{c15['result'] + ' (' + str(c15['c_n_shares_at_ts']) + ' vs ' + str(c15['q_shares']) + ')' if c15 else '-'} "  # noqa: E501
            f"| **{r['verdict']}** |"
        )
        rows_out.append(
            {
                "symbol": sym,
                "listing": r["listing"],
                "cross_px_e4": r["cross_px_e4"],
                "ref_close_unadj_e4": r["ref_px_e4"],
                "diff_e4": r["diff_e4"],
                "verdict": r["verdict"],
                "last_print_e4": lp.get("price_e4") if lp else None,
                "nasdaq_volume": vol,
                "volume_unadj": vu,
            }
        )
    lines += [
        "",
        "Verdict rule (PLAN section 7): Nasdaq-listed (R category Q/G/S) -> MATCH only if the "
        "single Q `C` cross with shares > 0 equals the reference unadjusted close exactly, else "
        "FAIL. Arca-listed (R category P) -> REPORTED: the facts in the file, no outcome assumed "
        "(the official close for these names comes from NYSE Arca's own closing auction).",
        "",
        "## Opening cross (C10)",
        "",
        "| Symbol | Listing | Nasdaq Q open cross | Reference open (unadj) | Diff (e4) | Diff % "
        "| Verdict |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for sym, r in opens.items():
        px = r["cross_px_e4"]
        cross_txt = (
            f"{_fmt_px(px)} x {r['cross_shares']:,}" if px is not None else "no Q with shares"
        )
        v = r["verdict"]
        lines.append(
            f"| {sym} | {r['listing']} | {cross_txt} | {_fmt_px(r['ref_px_e4'])} | "
            f"{r['diff_e4'] if r['diff_e4'] is not None else '-'} | "
            f"{r['diff_pct'] if r['diff_pct'] is not None else '-'} | {v} |"
        )
    lines += [
        "",
        "## Cross volume consistency (C15)",
        "",
        "Per Q cross: shares on printable-N `C` executions at the cross timestamp (the check), "
        "the same within +/-1 s (diagnostic), printable E/C/P execution shares at the cross "
        "timestamp, and order deletes within +/-1 s of the cross.",
        "",
        "| Symbol | Nasdaq-listed | Cross | Q shares | C(N) shares at ts | C(N) shares +/-1 s "
        "| Printable exec shares at ts | Deletes +/-1 s (orders / shares) | Result |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for x in cc:
        lines.append(
            f"| {x['symbol']} | {x['nasdaq_listed']} | {x['cross_type']} | {x['q_shares']:,} | "
            f"{x['c_n_shares_at_ts']:,} | {x['c_n_shares_1s']:,} | {x['printable_execs_at_ts']:,}"
            f" | {x['deletes_1s']:,} / {x['deleted_shares_1s']:,} | {x['result']} |"
        )
    lines += ["", render_auction(ctx, auction_res)]
    return "\n".join(lines) + "\n", rows_out


EXPLAIN_FACTS = {
    "C15 cross volume consistency": (
        "The file has NO printable-N `C` executions at the Nasdaq-listed cross timestamps "
        "(and no printable E/C/P executions there either), so the Q message is the only report "
        "of the cross volume. Resting book orders that took part leave the book through `D` "
        "deletes around the cross (see the C15 table in reconciliation.md). The PLAN's "
        "assumption (cross volume mirrored by printable-N C messages) does not hold on this "
        "file; the no-double-count property of the volume formula holds for a different reason."
    ),
}


def dq_report_md(ctx: C.Ctx, results, window: str) -> str:
    cfg = ctx.cfg
    head = [
        "# Data-quality report: Nasdaq TotalView-ITCH 5.0, 2019-01-30",
        "",
        f"- File: `{Path(cfg.itch_gz).name}` ({C.gz_size(cfg):,} bytes gz; "
        f"{(ctx.manifest or {}).get('file_size', 0):,} bytes decompressed)",
        f"- sha256: `{C.gz_sha256(cfg)}`",
        f"- Trading date: {cfg.date} ({cfg.tz})",
        f"- Targets: {', '.join(cfg.targets)}",
        f"- Window: {window}",
        f"- Run: {time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())} (`obl check`)",
        "",
    ]
    body = render_markdown(results, "Checks C1-C15", level=2)
    expl = [
        "",
        "## Explanations",
        "",
        "One entry per non-passing check. The interpretation is Devarata's to write (PLAN Block "
        "D); the pipeline only lists facts from the lake under each.",
        "",
    ]
    for r in results:
        if r.passed:
            continue
        expl.append(f"- **{r.name}** ({_status(r)}): _explanation to be written by Devarata_")
        fact = EXPLAIN_FACTS.get(r.name)
        expl.append(f"  - Facts from the lake: {fact or r.note or 'see the failure rows above'}")
    return "\n".join(head) + "\n" + body + "\n".join(expl) + "\n"


def run_check(cfg, reports_dir: str | Path = "reports", *, log=print) -> int:
    ctx = C.Ctx.load(cfg)
    results = run_checks(C.all_checks(), ctx)
    by = {r.name: r for r in results}
    c14, c15 = by.get("C14 volume share sanity"), by.get("C15 cross volume consistency")
    if c14 is not None and c15 is not None and not c15.passed:
        # PLAN section 7: if C15 fails, C14's volume formula is suspect and says so
        c14.note += (
            ". C15 FAILED, so the formula's no-double-count assumption (cross volume mirrored "
            "by printable-N C executions) is NOT confirmed on this file; see C15"
        )
    window = (
        "full day (pass 1 to end of file; book over all 15 parts)"
        if ctx.manifest and not ctx.manifest.get("stopped_after")
        else f"cut at {ctx.manifest.get('stopped_after') if ctx.manifest else '?'}"
    )
    auction_res = run_auction(ctx, log=log)
    out = Path(reports_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "dq_report.md").write_text(dq_report_md(ctx, results, window))
    recon, recon_rows = reconciliation_md(ctx, auction_res)
    (out / "reconciliation.md").write_text(recon)
    summary = {
        "checks": [
            {
                "name": r.name,
                "severity": r.severity,
                "status": _status(r),
                "n_checked": r.n_checked,
                "n_failed": r.n_failed,
                "note": r.note,
            }
            for r in results
        ],
        "reconciliation": recon_rows,
        "window": window,
    }
    (out / "checks_summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n")
    for r in results:
        log(f"{_status(r):4} {r.name}: {r.n_failed}/{r.n_checked} {r.note[:160]}")
    rc = 1 if has_errors(results) else 0
    log(f"obl check: exit {rc} (reports in {out}/)")
    return rc


def run_demo(cfg, reports_dir: str | Path = "reports", *, out=print) -> int:
    """One-screen proof from the committed reports + lake run markers (no heavy recompute)."""
    ctx = C.Ctx.load(cfg)
    m = ctx.manifest or {}
    summ_p = Path(reports_dir) / "checks_summary.json"
    summ = (
        json.loads(summ_p.read_text()) if summ_p.is_file() else {"checks": [], "reconciliation": []}
    )
    sha = C.gz_sha256(cfg)
    out("== OrderBook Lake demo: Nasdaq TotalView-ITCH 5.0, 2019-01-30")
    out(
        f"File:      {Path(cfg.itch_gz).name}  {C.gz_size(cfg) or 0:,} bytes gz  sha256 "
        f"{sha[:12]}..."
    )
    out(
        f"Framed:    {m.get('total_messages', 0):,} messages (all symbols); bytes framed "
        f"{m.get('bytes_framed', 0):,} == file size {m.get('file_size', 0):,}: "
        f"{m.get('bytes_framed') == m.get('file_size')}"
    )
    out("Per target (full-day book):")
    out(f"  {'sym':5} {'orders':>10} {'printed vol':>12} {'bbo rows':>9} {'anom':>5}  trades")
    for sym in cfg.targets:
        r = ctx.runs.get(sym)
        if not r:
            out(f"  {sym:5} (no book run)")
            continue
        anom = sum(r["anomalies"].values()) if r["anomalies"] else 0
        tt = ", ".join(f"{k} {v:,}" for k, v in sorted(r["trades_by_type"].items()))
        out(
            f"  {sym:5} {r['orders_added']:>10,} {r['corrected_volume']:>12,} "
            f"{r['rows']['bbo']:>9,} {anom:>5}  {tt}"
        )
    out("Closing cross vs official close (unadjusted):")
    for x in summ["reconciliation"]:
        px = _fmt_px(x["cross_px_e4"]) if x["cross_px_e4"] is not None else "no Q w/ shares"
        out(
            f"  {x['symbol']:5} {x['listing']:9} Nasdaq cross {px:>14}  official "
            f"{_fmt_px(x['ref_close_unadj_e4']):>9}  -> {x['verdict']}"
        )
    st = [c["status"] for c in summ["checks"]]
    out(
        f"Checks:    {len(st)} total: {st.count('PASS')} pass, {st.count('WARN')} warn, "
        f"{st.count('FAIL')} fail"
    )
    for c in summ["checks"]:
        if c["status"] != "PASS":
            out(f"  {c['status']} {c['name']}")
    if "FAIL" in st:
        out(
            "  (`obl check` exits 1 because an error-severity check failed; see "
            "reports/dq_report.md. demo exits 0.)"
        )
    bars = Path(cfg.root) / "final" / "bars_1m"
    if bars.exists():
        from obl.bars import demo_bars

        demo_bars(cfg, out=out)
    out("Reports:   reports/dq_report.md, reports/reconciliation.md")
    return 0

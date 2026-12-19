"""``obl probe``: inventory + benchmark over the first N messages of the real file.

Prints only what it saw. With ``write`` it appends facts to CLAUDE.md ("Verified source facts")
and rates to benchmarks/parse_rate.md; with ``capture`` it saves the first real message of each
core type for a target symbol into tests/fixtures/real/.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from obl.itch.decode import day_midnight_ns, decode
from obl.itch.framing import BlockReader
from obl.itch.spec import BY_BYTE, CORE_TYPES
from obl.util import peak_rss_mb

S_BYTE, R_BYTE = ord("S"), ord("R")


def _src(cfg) -> str:
    return cfg.itch_bin if Path(cfg.itch_bin).is_file() else cfg.itch_gz


def _clock(ts: int) -> str:
    s, ns = divmod(ts, 10**9)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}.{ns:09d}"


def _limit(n: int) -> float:
    return float("inf") if n == 0 else n


def rate_framing(src, n_max) -> tuple[int, float]:
    t0 = time.perf_counter()
    reader = BlockReader(src)
    seq = 0
    lim = _limit(n_max)
    for _base, buf in reader:
        n = len(buf)
        pos = 0
        while pos + 2 <= n:
            end = pos + 2 + ((buf[pos] << 8) | buf[pos + 1])
            if end > n:
                break
            seq += 1
            pos = end
            if seq >= lim:
                break
        reader.consumed = pos
        if seq >= lim:
            break
    return seq, time.perf_counter() - t0


def rate_filter(src, n_max, targets) -> tuple[int, float, int]:
    """Framing + per-type count + locate filter (the pass-1 hot loop without writing)."""
    t0 = time.perf_counter()
    tgt = {s.encode().ljust(8) for s in targets}
    tl: set[int] = set()
    counts = [0] * 256
    kept = 0
    seq = 0
    lim = _limit(n_max)
    reader = BlockReader(src)
    for _base, buf in reader:
        n = len(buf)
        pos = 0
        while pos + 2 <= n:
            end = pos + 2 + ((buf[pos] << 8) | buf[pos + 1])
            if end > n:
                break
            t = buf[pos + 2]
            counts[t] += 1
            loc = (buf[pos + 3] << 8) | buf[pos + 4]
            if loc in tl or t == S_BYTE:
                kept += 1
            elif t == R_BYTE and bytes(buf[pos + 13 : pos + 21]) in tgt:
                tl.add(loc)
                kept += 1
            seq += 1
            pos = end
            if seq >= lim:
                break
        reader.consumed = pos
        if seq >= lim:
            break
    return seq, time.perf_counter() - t0, kept


def run_probe(cfg, n_messages: int, *, capture: bool = False, write: bool = True) -> int:
    src = _src(cfg)
    size = os.path.getsize(src)
    midnight = day_midnight_ns(cfg.date, cfg.tz)
    targets = {s.encode().ljust(8): s for s in cfg.targets}
    lim = _limit(n_messages)
    counts: dict[str, int] = {}
    s_events: list[tuple[int, str, str]] = []
    r_info: dict[str, dict] = {}
    n_r = 0
    first_seen: dict[int, int] = {}
    tl: dict[int, str] = {}
    p_sides: dict[str, int] = {}
    p_ref_zero = 0
    p_total = 0
    q_types: dict[str, int] = {}
    q_zero = 0
    q_rows: list[dict] = []
    non_mono = 0
    last_ts = -1
    nbytes = 0
    seq = 0
    captured: dict[str, tuple[bytes, dict]] = {}
    target_decode_n = 0

    t0 = time.perf_counter()
    reader = BlockReader(src)
    for _base, buf in reader:
        n = len(buf)
        pos = 0
        while pos + 2 <= n:
            end = pos + 2 + ((buf[pos] << 8) | buf[pos + 1])
            if end > n:
                break
            t = buf[pos + 2]
            tc = chr(t)
            counts[tc] = counts.get(tc, 0) + 1
            loc = (buf[pos + 3] << 8) | buf[pos + 4]
            ts = int.from_bytes(buf[pos + 7 : pos + 13], "big")
            if ts < last_ts:
                non_mono += 1
            last_ts = ts
            if loc and loc not in first_seen:
                first_seen[loc] = seq
            nbytes += end - pos
            if t == S_BYTE:
                d = decode(bytes(buf[pos + 2 : end]))
                s_events.append((seq, d["event_code"], _clock(ts)))
            elif t == R_BYTE:
                n_r += 1
                sym = targets.get(bytes(buf[pos + 13 : pos + 21]))
                if sym:
                    d = decode(bytes(buf[pos + 2 : end]))
                    tl[loc] = sym
                    r_info[sym] = {
                        "locate": loc,
                        "r_seq": seq,
                        "market_category": d["market_category"],
                        "round_lot_size": d["round_lot_size"],
                        "etp_flag": d["etp_flag"],
                        "issue_classification": d["issue_classification"],
                    }
            elif tc == "P":
                d = decode(bytes(buf[pos + 2 : end]))
                p_total += 1
                p_sides[d["side"]] = p_sides.get(d["side"], 0) + 1
                p_ref_zero += d["order_ref"] == 0
            elif tc == "Q":
                d = decode(bytes(buf[pos + 2 : end]))
                q_types[d["cross_type"]] = q_types.get(d["cross_type"], 0) + 1
                q_zero += d["shares"] == 0
                if d["stock"] in cfg.targets:
                    q_rows.append(
                        {k: d[k] for k in ("stock", "cross_type", "shares", "cross_price_e4")}
                        | {"clock": _clock(ts)}
                    )
            if loc in tl or t == S_BYTE:
                target_decode_n += 1
                if capture and tc in CORE_TYPES and tc not in captured:
                    msg = bytes(buf[pos + 2 : end])
                    captured[tc] = (msg, decode(msg, midnight))
            seq += 1
            pos = end
            if seq >= lim:
                break
        reader.consumed = pos
        if seq >= lim:
            break
    inv_s = time.perf_counter() - t0
    rss_inv = peak_rss_mb()

    n_a, s_a = rate_framing(src, seq)
    rss_a = peak_rss_mb()
    n_b, s_b, kept = rate_filter(src, seq, cfg.targets)
    rss_b = peak_rss_mb()
    # (c) full decode of target messages, timed alone
    msgs = []
    reader = BlockReader(src)
    tlocs = set(tl)
    k = 0
    for _base, buf in reader:
        n = len(buf)
        pos = 0
        while pos + 2 <= n and k < seq:
            end = pos + 2 + ((buf[pos] << 8) | buf[pos + 1])
            if end > n:
                break
            loc = (buf[pos + 3] << 8) | buf[pos + 4]
            if loc in tlocs or buf[pos + 2] == S_BYTE:
                msgs.append(bytes(buf[pos + 2 : end]))
                if len(msgs) >= 2_000_000:
                    break
            k += 1
            pos = end
        reader.consumed = pos
        if k >= seq or len(msgs) >= 2_000_000:
            break
    t0 = time.perf_counter()
    for m in msgs:
        decode(m, midnight)
    s_c = time.perf_counter() - t0
    n_c = len(msgs)
    del msgs
    rss_c = peak_rss_mb()

    avg = nbytes / seq
    est_total = size / avg
    rate_a, rate_b = n_a / s_a, n_b / s_b
    rate_c = n_c / s_c if s_c else float("nan")
    proj_min = est_total / rate_b / 60
    r_before = {
        sym: first_seen.get(info["locate"]) == info["r_seq"] for sym, info in r_info.items()
    }

    lines = [
        f"probe of {src} ({size:,} bytes), first {seq:,} messages ({inv_s:.1f}s inventory)",
        f"counts per type: {json.dumps(dict(sorted(counts.items())))}",
        "S events: " + "; ".join(f"seq {s} {c} at {clk} ET" for s, c, clk in s_events),
        f"R messages: {n_r:,}",
    ]
    for sym in cfg.targets:
        info = r_info.get(sym)
        lines.append(f"  {sym}: {info if info else 'NO R MESSAGE SEEN'}")
    lines += [
        f"every target's R precedes its first message: {r_before}",
        f"P messages: {p_total:,}; sides {p_sides}; order_ref == 0 in {p_ref_zero:,}",
        f"Q messages: cross types {q_types}; shares == 0 in {q_zero}; targets {q_rows}",
        f"timestamp monotonicity violations (all messages): {non_mono}",
        f"avg bytes/message (incl. 2-byte prefix): {avg:.3f}; est. total messages {est_total:,.0f}",
        f"target+S messages kept: {target_decode_n:,} ({100 * target_decode_n / seq:.2f}%)",
        f"rate (a) framing only: {rate_a:,.0f} msg/s (peak RSS {rss_a:.0f} MB)",
        f"rate (b) framing+count+locate filter: {rate_b:,.0f} msg/s (peak RSS {rss_b:.0f} MB)",
        f"rate (c) full decode of target msgs: {rate_c:,.0f} msg/s over {n_c:,} msgs "
        f"(peak RSS {rss_c:.0f} MB)",
        "rate (d) book: n/a: book not built yet",
        f"projected pass-1 time: {proj_min:.1f} min (est. msgs / rate (b))",
        f"inventory pass peak RSS {rss_inv:.0f} MB",
    ]
    print("\n".join(lines))

    if capture:
        out = Path("tests/fixtures/real")
        out.mkdir(parents=True, exist_ok=True)
        for tc, (msg, d) in sorted(captured.items()):
            (out / f"{tc}.bin").write_bytes(len(msg).to_bytes(2, "big") + msg)
            (out / f"{tc}.json").write_text(json.dumps(d, indent=1, sort_keys=True) + "\n")
        print(f"captured real fixtures: {sorted(captured)}")

    if write:
        tag = f"(probe 2026-12-19, first {seq:,} messages)"
        facts = [
            "",
            f"### Probe {tag}",
            "",
            f"- Counts per type: `{json.dumps(dict(sorted(counts.items())))}`.",
            "- S events seen: "
            + "; ".join(f"`{c}` seq {s} at {clk} ET" for s, c, clk in s_events)
            + ".",
            f"- {n_r:,} R messages. Target R facts (locate, market category, round lot, ETP flag):",
        ]
        for sym in cfg.targets:
            i = r_info.get(sym)
            facts.append(
                f"  - {sym}: locate {i['locate']}, category `{i['market_category']}`, round lot "
                f"{i['round_lot_size']}, ETP flag `{i['etp_flag']}`, R at seq {i['r_seq']}"
                if i
                else f"  - {sym}: no R seen"
            )
        facts += [
            f"- Every target's R is the first message carrying its locate: {r_before}.",
            f"- P messages: {p_total:,}; side values {p_sides}; order_ref == 0 in {p_ref_zero:,}.",
            f"- Q messages: cross types {q_types}; shares == 0 in {q_zero}.",
            f"- Timestamp monotonicity violations (all symbols): {non_mono}.",
            f"- Average bytes per message incl. prefix: {avg:.3f} -> est. {est_total:,.0f} "
            "messages in the file.",
            f"- Target + S share of messages: {100 * target_decode_n / seq:.2f}%.",
            f"- Rates: (a) framing {rate_a:,.0f} msg/s; (b) framing+count+filter "
            f"{rate_b:,.0f} msg/s; (c) target decode {rate_c:,.0f} msg/s. Projected pass 1: "
            f"{proj_min:.1f} min.",
        ]
        with open("CLAUDE.md", "a", encoding="utf-8") as fh:
            fh.write("\n".join(facts) + "\n")
        bench = Path("benchmarks/parse_rate.md")
        bench.parent.mkdir(exist_ok=True)
        if not bench.exists():
            bench.write_text(
                "# Parse rates (measured on this VM: 4 cores, 8 GB shared RAM, pure Python)\n\n"
            )
        with bench.open("a") as fh:
            fh.write(
                f"## Probe {tag}\n\n"
                "| Rate | msgs/s | Peak RSS (MB) |\n| --- | ---: | ---: |\n"
                f"| (a) framing only | {rate_a:,.0f} | {rss_a:.0f} |\n"
                f"| (b) framing + type count + locate filter | {rate_b:,.0f} | {rss_b:.0f} |\n"
                f"| (c) full decode of target messages (`decode()` per message) "
                f"| {rate_c:,.0f} | {rss_c:.0f} |\n"
                "| (d) book | n/a: book not built yet | |\n\n"
                f"Average {avg:.3f} bytes/message -> est. {est_total:,.0f} messages; projected "
                f"pass 1 = {proj_min:.1f} min.\n\n"
            )
    return 0


def run_book_probe(cfg, *, write: bool = True) -> int:
    """Rate (d): replay part 0 through the book; projection from the manifest-so-far."""
    from obl.book.derive import book_rate_probe

    return book_rate_probe(cfg, write=write)


__all__ = ["run_probe", "run_book_probe", "BY_BYTE"]

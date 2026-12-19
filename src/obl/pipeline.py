"""``obl all``: parse -> decode -> book -> reference -> bars -> check; each skips if done."""

from __future__ import annotations

from pathlib import Path

from obl.itch.split import load_manifest, part_paths


def run_all(cfg, reports_dir: str | Path = "reports", *, log=print) -> int:
    from obl.bars import run_bars
    from obl.book.derive import run_book
    from obl.itch.decode import decode_parts
    from obl.itch.split import run_split
    from obl.reference import run_reference
    from obl.report import run_check

    m = load_manifest(cfg)
    if m is not None and m.get("n_parts") == len(part_paths(cfg)):
        log(f"parse: skipped (manifest complete: {m['total_messages']:,} messages)")
    else:
        run_split(cfg, resume=True)
    decode_parts(cfg, log=log)  # per part, marker-skipped
    log("decode: done (finished parts are skipped)")
    run_book(cfg, log=log)  # per symbol, skipped when the final marker matches the manifest
    run_reference(cfg, log=log)  # reads the raw files already on disk (offline)
    run_bars(cfg, log=log)
    return run_check(cfg, reports_dir, log=log)

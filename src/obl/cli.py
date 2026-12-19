"""Command-line entry point: ``obl <subcommand>``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

SUBCOMMANDS = ("probe", "parse", "book", "reference", "check", "report", "demo", "all", "bars")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="obl",
        description="OrderBook Lake: Nasdaq TotalView-ITCH 5.0 -> order book -> Parquet lake.",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default="config/symbols.yaml", help="Path to symbols.yaml.")
    common.add_argument("--root", default="data", help="Lake root directory.")
    sub = parser.add_subparsers(dest="command", metavar="<command>", required=True)

    probe = sub.add_parser(
        "probe", parents=[common], help="Inventory + benchmark the first N msgs."
    )
    probe.add_argument("--messages", type=int, default=10_000_000, help="0 = whole file.")
    probe.add_argument("--capture-fixtures", action="store_true")
    probe.add_argument("--book", action="store_true", help="Measure book rate (d) on part 0.")
    probe.add_argument("--no-write", action="store_true", help="Do not touch CLAUDE.md/benchmarks.")

    parse = sub.add_parser("parse", parents=[common], help="Pass 1 split (or --decode the parts).")
    parse.add_argument("--stop-after", default=None, help="HH:MM ET window cut.")
    parse.add_argument("--resume", action="store_true")
    parse.add_argument("--decode", action="store_true", help="Decode finished parts to clean/.")
    parse.add_argument("--source", default=None, help="Override input (.bin/.gz).")

    book = sub.add_parser("book", parents=[common], help="Rebuild the book -> final/ tables.")
    book.add_argument("--parts", default=None, help="Partial range 0-K (writes scratch/ only).")
    book.add_argument("--symbols", default=None, help="Comma-separated subset of targets.")

    ref = sub.add_parser(
        "reference", parents=[common], help="Reference closes -> clean/reference_daily."
    )
    ref.add_argument("--force", action="store_true", help="Rebuild even if done.")
    chk = sub.add_parser("check", parents=[common], help="C1..C15 -> reports (exit 1 on errors).")
    chk.add_argument("--reports", default="reports")
    rep = sub.add_parser("report", parents=[common], help="Alias of check that always exits 0.")
    rep.add_argument("--reports", default="reports")
    demo = sub.add_parser("demo", parents=[common], help="One-screen proof (exits 0).")
    demo.add_argument("--reports", default="reports")
    al = sub.add_parser("all", parents=[common], help="parse->decode->book->reference->check.")
    al.add_argument("--reports", default="reports")
    sub.add_parser("bars", parents=[common], help="1-minute bars + VWAP -> final/bars_1m.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from obl.config import load_config

    cfg = load_config(args.config, root=args.root)
    cmd = args.command
    if cmd == "probe":
        from obl.itch import probe

        if args.book:
            return probe.run_book_probe(cfg, write=not args.no_write)
        return probe.run_probe(
            cfg, args.messages, capture=args.capture_fixtures, write=not args.no_write
        )
    if cmd == "parse":
        if args.decode:
            from obl.itch.decode import decode_parts

            decode_parts(cfg)
            return 0
        from obl.itch.split import run_split

        run_split(cfg, source=args.source, resume=args.resume, stop_after=args.stop_after)
        return 0
    if cmd == "book":
        from obl.book.derive import run_book

        syms = tuple(s.strip() for s in args.symbols.split(",")) if args.symbols else None
        return run_book(cfg, parts=args.parts, symbols=syms)
    if cmd == "reference":
        from obl.reference import run_reference

        return run_reference(cfg, force=args.force)
    if cmd in ("check", "report"):
        from obl.report import run_check

        rc = run_check(cfg, args.reports)
        return rc if cmd == "check" else 0
    if cmd == "demo":
        from obl.report import run_demo

        return run_demo(cfg, args.reports)
    if cmd == "bars":
        from obl.bars import run_bars

        return run_bars(cfg)
    if cmd == "all":
        from obl.pipeline import run_all

        return run_all(cfg, args.reports)
    print(f"unknown command {cmd}", file=sys.stderr)  # pragma: no cover
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

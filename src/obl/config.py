"""Load ``config/symbols.yaml`` into a frozen dataclass."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Config:
    date: str
    tz: str
    itch_gz: str
    itch_bin: str
    expected_gz_bytes: int
    targets: tuple[str, ...]
    part_messages: int
    regular_hours: tuple[str, str]
    cut_window: tuple[str, str]
    flush_rows: int
    auction_window: tuple[str, str]
    root: str = "data"

    @property
    def parts_dir(self) -> Path:
        return Path(self.root) / "raw" / "itch_parts" / f"date={self.date}"

    def with_(self, **kw: object) -> Config:
        return replace(self, **kw)


def load_config(path: str | Path = "config/symbols.yaml", **overrides: object) -> Config:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    cfg = Config(
        date=str(raw["date"]),
        tz=str(raw["tz"]),
        itch_gz=str(raw["itch_gz"]),
        itch_bin=str(raw["itch_bin"]),
        expected_gz_bytes=int(raw["expected_gz_bytes"]),
        targets=tuple(str(s) for s in raw["targets"]),
        part_messages=int(raw["part_messages"]),
        regular_hours=tuple(raw["regular_hours"]),
        cut_window=tuple(raw["cut_window"]),
        flush_rows=int(raw["flush_rows"]),
        auction_window=tuple(raw["auction_window"]),
    )
    return replace(cfg, **overrides) if overrides else cfg

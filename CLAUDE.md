# OrderBook Lake

Nasdaq TotalView-ITCH 5.0 sample day (2019-01-30) -> resumable pass-1 split of 7 target symbols
-> typed decode -> order-book rebuild -> `mbo_events` / `trades` / `bbo` Parquet -> data-quality
checks and closing-cross reconciliation.

## Layout

- `src/lakekit/` - shared, domain-free toolkit, vendored byte-for-byte from
  `oddsbook-lake@12f4c72` (see `src/lakekit/VENDORED_FROM`). **Do not edit it here**; any fix is
  back-ported to oddsbook-lake in the same session. A smoke test greps it for venue terms.
- `src/obl/` - everything ITCH-specific. CLI entry point `obl` -> `obl.cli:main`.
  - `itch/spec.py` is the single source of truth for message layouts.
  - `itch/framing.py` frames by the 2-byte length prefix only (never by the type table).
- `config/symbols.yaml` - date, targets, paths, part size, windows, flush size.
- `data/` - the lake (gitignored, never committed).

## Tooling

- uv (`~/.local/bin/uv`), Python 3.12, src layout. `uv sync --all-groups` (CI) or `uv sync`.
- Ruff: line-length 100, rules E,F,I,UP,B. CI: `ruff check`, `ruff format --check`, `pytest -q`.

## Data conventions

- **Prices**: int64 in 1/10,000 of a dollar, suffix `_e4`. **ITCH `Price(4)` IS `_e4`** - no
  conversion at all. `Price(8)` (only in `V`) is stored as `_e8`; never mix scales.
  Reference CSV/JSON prices are parsed exactly via `lakekit.conventions.dollars_str_to_e4`.
- **Timestamps**: int64 ns since epoch, UTC, suffix `_ns`. `ts_ns` = midnight ET of the trading
  day (`lakekit.conventions.local_to_ns(date, "00:00", "America/New_York")`) + the ITCH
  ns-since-midnight. Never a hard-coded `-05:00` offset. The VM shell clock is UTC.
- **seq**: 0-based ordinal of a message in the FULL file; the total order that breaks ts ties.
- **Layers**: `data/raw` -> `data/clean` -> `data/final`, plus `data/quarantine`.
- **Lineage**: every row carries `seq` and `ingested_at_ns`.
- **Partitioning**: `date=/symbol=` (hive style); rows sorted by symbol + seq.
- **Nothing silently dropped**: book anomalies go to `data/quarantine/book_anomalies` with a
  `reason`; counts in == clean + quarantine.
- **Tests never touch `data/` or the network** (tmp_path + fixtures only).

## Memory budget

8 GB VM shared with the agent runtime (P6b). All `obl` processes together <= 1.5 GB RSS; one
heavy job at a time (pass 1 may run alongside development). Pass 1 <= 300 MB, decode <= 500 MB,
book <= 1 GB. Output column buffers are compact `array` buffers flushed to Parquet every
`flush_rows` (1M) rows; no per-row dicts are accumulated. Kill rule: `available` < 500 MB or
growing swap during a run -> kill the `obl` job (never the runtime) and re-run per symbol.

## Market events 2019-01-30

- **AAPL** reported on **Tue Jan 29 after the close**, so Jan 30 is its earnings-*reaction* day
  (gap at the open, heavy volume). It is **not** "earnings day".
- **MSFT** reports on **Wed Jan 30 after the close**: expect a big post-market (`post` session)
  volume for MSFT.
- **FOMC** statement at **14:00 ET**.
- EIA weekly petroleum status report at 10:30 ET (USO).

## Verified source facts

Facts verified against the real file / live sources. Treat as ground truth; update only from new
evidence.

### Pre-flight (2026-12-19)

- `.gz` is 4,764,426,091 bytes; sha256 `8c97b5b13bc451c012c2466fb7e258da134dab29aa47b67fe7b0088c78e870be`.
- `gzip -dc` exited 0 (CRC OK): `itch.bin` is **11,245,883,092 bytes**. First bytes
  `00 0c 53 ...`, byte 13 = `4f` (S/O); the file's last frame is `00 0c 53 ... 43` (S/C).
- Stooq returns an HTML JavaScript bot-challenge page (796 bytes) instead of CSV from this VM.
  The `yfinance` package times out (curl_cffi through the proxy); Yahoo's chart API (the endpoint
  yfinance wraps) works with plain curl. Reference = Yahoo chart `close/open/volume`
  (split-adjusted, not dividend-adjusted) x split events from the same API (R0, raw endpoint).
- Splits after 2019-01-30 (Yahoo events): AAPL 4:1 (2020-08-31), USO 1:8 (2020-04-29),
  UNG 1:4 (2024-01-24); MSFT, QQQ, SPY, GLD none.
- Memory at start: `free -m` total 7,997 MB, available ~500-620 MB, swap ~470-510 of 1,023 MB
  used; visible processes hold < 0.6 GB, the rest is outside this view. The P6b ">= 2 GB
  available" precondition is NOT met, so the book always runs one symbol at a time.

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

### Probe (probe 2026-12-19, first 10,000,000 messages)

- Counts per type: `{"A": 3666936, "C": 1, "D": 3545789, "E": 42671, "F": 245915, "H": 8716, "I": 749118, "L": 193722, "P": 13021, "R": 8714, "S": 2, "U": 449014, "V": 1, "X": 1067667, "Y": 8713}`.
- S events seen: `O` seq 0 at 03:03:59.687760787 ET; `S` seq 219799 at 04:00:00.000181476 ET.
- 8,714 R messages. Target R facts (locate, market category, round lot, ETP flag):
  - AAPL: locate 14, category `Q`, round lot 100, ETP flag `N`, R at seq 14
  - MSFT: locate 5217, category `Q`, round lot 100, ETP flag `N`, R at seq 5225
  - QQQ: locate 6449, category `G`, round lot 100, ETP flag `Y`, R at seq 6459
  - SPY: locate 7291, category `P`, round lot 100, ETP flag `Y`, R at seq 7301
  - USO: locate 8051, category `P`, round lot 100, ETP flag `Y`, R at seq 8061
  - UNG: locate 7984, category `P`, round lot 100, ETP flag `Y`, R at seq 7994
  - GLD: locate 3334, category `P`, round lot 100, ETP flag `Y`, R at seq 3342
- Every target's R is the first message carrying its locate: {'AAPL': True, 'GLD': True, 'MSFT': True, 'QQQ': True, 'SPY': True, 'UNG': True, 'USO': True}.
- P messages: 13,021; side values {'B': 13021}; order_ref == 0 in 13,021.
- Q messages: cross types {}; shares == 0 in 0.
- Timestamp monotonicity violations (all symbols): 0.
- Average bytes per message incl. prefix: 31.461 -> est. 357,456,297 messages in the file.
- Target + S share of messages: 2.48%.
- Rates: (a) framing 3,763,830 msg/s; (b) framing+count+filter 1,966,059 msg/s; (c) target decode 198,875 msg/s. Projected pass 1: 3.0 min.

### Pass 1 (full file, `obl parse`, 2026-12-19)

- 368,366,634 messages framed; bytes framed 11,245,883,092 == `itch.bin` size; last message S/C.
- All-symbol counts: A 162,970,455; D 158,273,361; U 27,222,746; E 8,096,995; X 4,669,874;
  I 3,684,511; F 1,725,898; P 1,326,184; L 193,769; C 158,886; Q 17,430; Y 8,821; H 8,805;
  R 8,714; B 116; J 62; S 6; V 1. No unknown type bytes.
- Target locates: AAPL 14, MSFT 5217, QQQ 6449, SPY 7291, USO 8051, UNG 7984, GLD 3334.
- 15 parts (25M full-file messages each); target + S messages kept: see part markers / manifest.
- Wall time 209 s, 1.76M msgs/s, peak RSS 271 MB (64 MiB blocks).
- **P order refs are ALL zero** in this file's first 10M messages (13,021 of 13,021), contrary to
  the plan's expectation that Jan 2019 refs were populated. trades.order_ref is null for hidden.
- **P side is always `B`** (13,021 of 13,021 in the probe) -> hidden-trade aggressor = `unknown`.
- Book rate (d) book: 106,545 msg/s over 834,219 target messages of part 0 (all 7 symbols, incl. Parquet writes), peak RSS 218 MB; target messages in 15 parts (manifest complete): 11,111,052 -> projected full-day book 1.7 min (obl probe --book, 2026-12-19).

### Book on the full day (`obl book`, per symbol, 2026-12-19)

- Decode of the 15 parts: 11,111,052 target + S rows (A 5,097,193; D 4,814,334; U 747,104;
  E 359,628; P 36,574; X 33,167; F 11,057; C 8,740; I 2,942; L 272; Q 14; H 7; R 7; Y 7; S 6).
- All 7 symbols: conservation exact, level drift 0, 0 UNKNOWN_ORDER_REF / DUPLICATE_ORDER_REF /
  OVER_EXECUTION / OVER_CANCEL / CROSSED_BOOK, 0 live orders at end of day.
- **Invariant 12 refined by the data.** Match numbers are NOT unique across E/C/P/Q: 105 target
  match numbers (SPY 69, QQQ 25, MSFT 11) appear twice, every time as a printable-N `C` leg
  immediately followed (seq + 1) by a printable `E` (104) or `P` (1) leg with the same ts,
  price and shares - one execution between two orders, reported once per side, printed once.
  The book accepts exactly that shape (`paired_match_legs`); any other repeat stays a
  `DUPLICATE_MATCH_NUMBER` anomaly. Volume counts the printable leg only (no double count).
- Every target, including the 4 Arca-listed ETFs, has exactly one Nasdaq `Q` opening (`O`) and
  one closing (`C`) cross on this day.

### Crosses, reconciliation and checks (`obl check`, 2026-12-19)

- Q crosses: every target has exactly one `O` and one `C` Q message. Nasdaq-listed closes:
  AAPL 2,340,937 sh @ 165.25, MSFT 2,606,642 @ 106.38, QQQ 570,261 @ 165.68 - each equal to
  the reference unadjusted close (MATCH). Opens: MSFT 104.62, QQQ 163.40 match; AAPL 163.22 vs
  reference open 163.25 (-300 e4). Arca-listed: all `O` crosses 0 shares @ 0; closes SPY 500 @
  267.44, UNG 200 @ 25.55, USO and GLD 0 shares @ 0.
- **No printable-N `C` executions accompany the Nasdaq-listed crosses** (0 shares at the Q ts
  and within +/-1 s); no printable E/C/P executions at the cross ts either. Resting orders
  leave the book via `D` around the cross (AAPL close: 41,208 deletes / 5,154,993 shares
  within +/-1 s). C15 as specified therefore FAILS on this file.
- Closing NOII (cross type C) for the Nasdaq-listed targets starts at 15:55:00 ET (first
  message at or after 15:50 is 15:55:00.x); 300 per symbol 15:50-16:00.
- 0 B messages for the targets (file-wide 116). 0 locked / crossed top-of-book rows. 0 gap
  minutes in regular hours for all 7 symbols. All H states `T` (03:08 ET).

### Day 2 (P1b, stretch only)

- `12302019` was in the directory listing and is used as day 2: `data/12302019.NASDAQ_ITCH50.gz`
  is 3,524,013,057 bytes (= server Content-Length), sha256
  `ef03df46a27e6bda4dead017f84c2e3979df7211f02c7868b51d53fceb99c689`; `gzip -t` OK. Not
  decompressed or processed in this build.

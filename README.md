# OrderBook Lake

A Nasdaq TotalView-ITCH 5.0 feed handler and order-book rebuild in Python. It takes a full trading
day of binary market-by-order data (Nasdaq's public sample file for **2019-01-30**: 368 million
messages, 11.2 GB uncompressed) and turns it into a quant-ready Parquet archive of order events,
trades, top-of-book quotes, 1-minute bars and closing-auction diagnostics for 7 symbols (AAPL,
MSFT, QQQ, SPY, USO, UNG, GLD). Every stage is checked: byte-level completeness, share
conservation, referential integrity, crossed books, gaps, corrections, and reconciliation of the
rebuilt closing-auction price against the official close. Failing checks are reported as FAIL,
never relaxed.

Prices stay in ITCH's own fixed-point integers (`Price(4)` = 1/10,000 $, the lake's `_e4` unit),
timestamps are int64 UTC nanoseconds, and the storage and data-quality toolkit (`src/lakekit/`)
is shared byte for byte with my earlier project, [OddsBook Lake](https://github.com/odevarata-eng/oddsbook-lake).

## Headline results

These lines are quoted verbatim from the committed reports. No number on this page is computed
anywhere else.

From [`reports/dq_report.md`](reports/dq_report.md):

> 17 checks: 15 passed, 1 failed, 1 warned.

> | C1 bytes framed == file size | error | PASS | 368366634 | 0 | 368,366,634 frames; bytes framed 11,245,883,092 vs file 11,245,883,092; last message S/C: True |

> | C5 share conservation | error | PASS | 7 | 0 | added = exec+cancel+delete+replaced+live: AAPL 169,111,177=169,111,177; MSFT 116,204,051=116,204,051; QQQ 431,272,514=431,272,514; SPY 332,035,488=332,035,488; USO 1,394,346,974=1,394,346,974; UNG 64,560,350=64,560,350; GLD 81,160,863=81,160,863 |

> | C6 referential integrity | error | PASS | 28 | 0 | other quarantine reasons: none |

> | C9 closing cross vs official close | error | PASS | 3 | 0 | Nasdaq-listed: AAPL 1652500 vs 1652500 MATCH; MSFT 1063800 vs 1063800 MATCH; QQQ 1656800 vs 1656800 MATCH. REPORTED (Arca-listed, see reconciliation.md): SPY, USO, UNG, GLD |

> | C14 volume share sanity | warn | PASS | 7 | 0 | Nasdaq printed / consolidated (unadj): AAPL 23.8%; MSFT 27.0%; QQQ 23.7%; SPY 20.1%; USO 13.4%; UNG 12.9%; GLD 18.1%. C15 FAILED, so the formula's no-double-count assumption (cross volume mirrored by printable-N C executions) is NOT confirmed on this file; see C15 |

> | C15 cross volume consistency | error | FAIL | 6 | 6 | report-only (Arca-listed): GLD O OK; GLD C OK; SPY O OK; SPY C MISMATCH; UNG O OK; UNG C MISMATCH; USO O OK; USO C OK. Printable E/C/P shares at the cross timestamps (all crosses): 1 |

From [`reports/reconciliation.md`](reports/reconciliation.md) (closing cross, C9):

> | AAPL | Nasdaq (Q) | O 770,817 sh @ 1632200; C 2,340,937 sh @ 1652500 | 165.2500 x 2,340,937 | 165.2400 (lit, 100 sh, 15:59:59.959824763) | 165.2500 | 4 | 0 | 0.0 | 14,515,529 | 61,109,800 | 23.75 | MISMATCH (0 vs 2340937) | **MATCH** |

> | SPY | NYSE Arca (P) | O 0 sh @ 0; C 500 sh @ 2674400 | 267.4400 x 500 | 267.5900 (lit, 600 sh, 15:59:59.989608589) | 267.5800 | 1 | cross -1400; last print 100 | last print 0.0037 | 18,596,334 | 92,473,700 | 20.11 | MISMATCH (1 vs 500) | **REPORTED** |

From [`benchmarks/parse_rate.md`](benchmarks/parse_rate.md):

> | Pass 1 `obl parse` (framing + count + locate filter + part writes) | 368,366,634 messages, 15 parts | 209.1 s | 1,761,659 msg/s | 271 | 300 |

**The one failing check, stated plainly.** C15 tests the assumption that a Nasdaq cross's
volume is mirrored by non-printable (`printable = N`) `C` executions at the cross time. On this
file that assumption is false: there are **no** such executions at the Nasdaq-listed crosses.
The participating resting orders leave the book through `D` deletes, and the `Q` message is the
only report of the cross volume. The check stays FAIL, so `obl check` exits 1. `obl demo` reports
the failure and exits 0. The table and the evidence are in `reports/reconciliation.md`.

## Architecture

```
 01302019.NASDAQ_ITCH50.gz  (4.76 GB, sha256 recorded)
        |  gzip -dc (CRC checked once)
        v
 data/raw/itch/date=2019-01-30/itch.bin  (11.25 GB)
        |  PASS 1  obl parse   (1 sequential pass, ~3.5 min, 271 MB RSS)
        |    frame by 2-byte length -> count all 368M messages by type -> keep S + 7 target locates
        v
 data/raw/itch_parts/date=.../part-000NN.bin  (15 parts, [seq][len][msg], _SUCCESS + manifest)
        |  obl parse --decode   (numpy structured dtypes from spec.py)
        v
 data/clean/itch_messages/date=/msg_type=X/     (11.1M typed rows)
        |  obl book   (per symbol: OrderBook replay, compact column buffers, 1M-row flushes)
        v
 data/final/{mbo_events, trades, bbo, bbo_roundlot}/symbol=S/    data/quarantine/book_anomalies/
        |                                   \
        |  obl bars                          \  obl reference (Yahoo chart API, split-unadjusted)
        v                                     v
 data/final/bars_1m/          data/clean/reference_daily/
        \______________________________________/
                         |  obl check   (C1..C15 on lakekit.quality, NOII diagnostics)
                         v
        reports/dq_report.md  reports/reconciliation.md  final/noii_close/

 lakekit/ (shared with oddsbook-lake): conventions (e4, ns), storage (partitions, atomic
 writes, _SUCCESS markers), quality (checks, Markdown), http (rate-limited client)
 Next: Dagster day partitions on top of the same functions (not in this version)
```

## ITCH 5.0 message coverage

| Type | Name | Len | Handling |
| --- | --- | ---: | --- |
| S | System Event | 12 | decoded; drives session (pre / regular / post) |
| R | Stock Directory | 39 | decoded; locate -> symbol, listing venue (market category), round lot |
| H | Stock Trading Action | 25 | decoded; halts (C12) |
| A / F | Add Order (no MPID / MPID) | 36 / 40 | decoded; book add |
| E | Order Executed | 31 | decoded; book execute; trade at the resting price |
| C | Order Executed with Price | 36 | decoded; book execute; trade at the message price; `N` excluded from volume |
| X | Order Cancel | 23 | decoded; partial cancel |
| D | Order Delete | 19 | decoded; remove order |
| U | Order Replace | 35 | decoded; delete + add, side inherited, priority lost |
| P | Trade (non-cross) | 44 | decoded; hidden trade, never touches the book |
| Q | Cross Trade | 40 | decoded; open / close / halt / intraday cross trade |
| B | Broken Trade | 19 | decoded; marks the trade broken (corrected volume) |
| I | NOII | 50 | decoded; closing-auction diagnostics (`final/noii_close`) |
| Y L V W K J h N | Reg SHO, MPP, MWCB x2, IPO, LULD collar, Op. halt, RPII | 20-35 | in the spec table; counted in pass 1; decoded into `clean/` when a target has them |
| other | unknown type byte | any | counted and skipped by its own length; never fatal (none on this file) |

## Data dictionary (final tables)

All prices are int64 `_e4` (1/10,000 $). All `_ns` columns are int64 nanoseconds since the
epoch, UTC. `seq` is the message's 0-based ordinal in the **full** file.

**`final/mbo_events`**: one row per order-book event.

| Column | Type | Meaning |
| --- | --- | --- |
| seq | int64 | full-file message ordinal |
| ts_ns | int64 | event time, UTC ns |
| symbol | str | ticker |
| action | str | `ADD`, `EXEC`, `EXEC_PX`, `CANCEL`, `DELETE`, `REPLACE_OUT`, `REPLACE_IN` |
| order_ref | int64 | Nasdaq order reference number |
| side | str | `B` / `S` |
| price_e4 | int64 | order price (`EXEC_PX`: the execution price) |
| shares_delta | int64 | shares added (+) or removed (-) |
| remaining_after | int64 | order's remaining shares after the event |
| match_number | int64, nullable | for executions |
| printable | bool, nullable | for executions (`C` with `N` = false) |
| ingested_at_ns | int64 | lineage |

**`final/trades`**: one row per execution or print.

| Column | Type | Meaning |
| --- | --- | --- |
| seq, ts_ns, symbol | | as above |
| match_number | int64 | Nasdaq match number |
| price_e4 | int64 | trade price |
| shares | int64 | shares (0 for a cross that printed no volume) |
| trade_type | str | `lit` (E), `lit_px` (C), `hidden` (P), `open_cross`, `close_cross`, `halt_cross`, `intraday_cross` (Q) |
| aggressor_side | str, nullable | opposite of the resting side for E/C; `unknown` for P (side is always `B` in this file); null for crosses |
| printable | bool | counts toward volume (false for `C` with `N` and 0-share crosses) |
| order_ref | int64, nullable | resting order (null for P: the refs are all 0 in this file; and for Q) |
| session | str | `pre` (< S/Q), `regular`, `post` (>= S/M) |
| broken | bool | set by a later `B` message |
| broken_ts_ns | int64, nullable | when it was broken |
| odd_lot | bool, nullable | shares < the R message's round lot (null for crosses) |
| ingested_at_ns | int64 | lineage |

**`final/bbo`** and **`final/bbo_roundlot`**: one row per change of the top of book (price or
size on either side). `bbo_roundlot` only counts price levels whose total shares are at least the
symbol's round lot.

| Column | Type | Meaning |
| --- | --- | --- |
| seq, ts_ns, symbol | | as above |
| bid_px_e4 / ask_px_e4 | int64, nullable | best prices (null = empty side) |
| bid_sz / ask_sz | int64 | shares at the best price |
| bid_orders / ask_orders | int64 | orders at the best price |
| spread_e4 | int64, nullable | ask - bid |
| locked / crossed | bool | bid == ask / bid > ask |
| session | str | pre / regular / post |
| ingested_at_ns | int64 | lineage |

**`final/bars_1m`**: printable, non-broken trades only. Empty minutes produce no row.

| Column | Type | Meaning |
| --- | --- | --- |
| symbol, session, trade_type | str | group keys |
| minute_start_ns | int64 | minute start (ET-aligned), UTC ns |
| open_e4 / high_e4 / low_e4 / close_e4 | int64 | OHLC by seq order |
| volume | int64 | shares |
| n_trades | uint32 | prints |
| vwap_e4 | int64 | round-half-even(sum(price x shares) / sum(shares)), integer math |

**`final/noii_close`**: closing (`C`) NOII messages from 15:50 to 16:00 ET for Nasdaq-listed
targets. Columns: seq, ts_ns, symbol, paired_shares, imbalance_shares, imbalance_dir,
far_px_e4, near_px_e4, ref_px_e4, cross_type, ingested_at_ns.

**`quarantine/book_anomalies`**: seq, ts_ns, symbol, msg_type, order_ref, reason, detail. Reasons:
`DUPLICATE_ORDER_REF`, `UNKNOWN_ORDER_REF`, `OVER_EXECUTION`, `OVER_CANCEL`, `CROSSED_BOOK`,
`ORPHAN_BROKEN_TRADE`, `NON_MONOTONIC_TS`, `DUPLICATE_MATCH_NUMBER`, `NON_POSITIVE_PRICE`. This
file produced **0 rows**.

**`clean/reference_daily`**: symbol, date, source, open_e4, close_e4, volume (split-adjusted, as
published), split_factor (+ exact fraction), close_unadj_e4, open_unadj_e4, volume_unadj
(volume / split_factor), note, fetched_at_ns.

## Design decisions

- **Fixed-point e4 = ITCH `Price(4)`.** Nasdaq's price field is already 1/10,000 $, the same
  scale `lakekit` chose for Kalshi prices in OddsBook. So there's no conversion and no float
  anywhere in the lake. `Price(8)` (only in `V`) is kept as `_e8`.
- **int64 UTC ns from ET midnight.** ITCH timestamps count nanoseconds from midnight Eastern.
  `ts_ns` = `local_to_ns(date, "00:00", "America/New_York")` + the ITCH value, with no
  hard-coded offsets (a known-answer test pins 09:30 ET = `1548858600000000000`).
- **`seq` as the total order.** The full-file message ordinal breaks timestamp ties and makes
  every row traceable back to its byte position in the source.
- **Two passes.** Pass 1 is the only multi-GB pass: a tight framing loop that counts everything
  and copies the 7 targets' messages (3% of the file) into resumable parts. Every later stage
  re-reads 388 MB of parts in seconds, so it can be re-run while debugging.
- **Quarantine over silent fixes.** Book violations become anomaly rows with a reason and
  processing continues. Checks are never loosened to pass.
- **Data beats the spec summary.** P order refs are 0 and P side is always `B` in this file,
  so hidden trades have `aggressor_side = unknown`. Match numbers repeat in exactly one shape:
  a non-printable `C` leg immediately followed by its printable `E`/`P` leg, which is one
  execution reported once per side. The book accepts exactly that shape; any other repeat is
  quarantined.
- **Closing cross = official close only for Nasdaq-listed names.**
  _(placeholder: Devarata's own explanation, 3 lines)_
  _..._
  _..._

## How to run

```bash
# 1. data (not redistributed): download and verify
mkdir -p data && curl -o data/01302019.NASDAQ_ITCH50.gz \
  'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/01302019.NASDAQ_ITCH50.gz'
stat -c %s data/01302019.NASDAQ_ITCH50.gz          # 4764426091
sha256sum data/01302019.NASDAQ_ITCH50.gz | tee data/01302019.NASDAQ_ITCH50.gz.sha256
mkdir -p data/raw/itch/date=2019-01-30 data/logs
gzip -dc data/01302019.NASDAQ_ITCH50.gz > data/raw/itch/date=2019-01-30/itch.bin \
  && stat -c %s data/raw/itch/date=2019-01-30/itch.bin > data/raw/itch/date=2019-01-30/itch.bin.size \
  && echo DECOMPRESS_OK > data/logs/decompress.log

# 2. environment
uv sync

# 3. the pipeline (each step skips work that is already done)
uv run obl probe          # inventory + benchmark on the first 10M messages
uv run obl all            # parse -> decode -> book -> reference -> bars -> check
uv run obl demo           # one-screen proof, exits 0
uv run pytest -q
```

`obl check` exits 1 while C15 fails (see above). Dagster orchestration is on the roadmap. It
isn't in this version.

## Data source and terms

- Nasdaq TotalView-ITCH 5.0 sample file `01302019.NASDAQ_ITCH50.gz` from
  `https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/`. It's a public sample, used here for research and
  education. **No raw or derived market data is committed or redistributed.** `data/` is
  gitignored, and the test fixtures hold only a handful of individual messages.
- Spec: [Nasdaq TotalView-ITCH 5.0 specification](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHspecification.pdf).
- Reference closes come from Yahoo's chart API (the endpoint behind `yfinance`), unadjusted with
  the split events from the same API.

## Roadmap

1. Dagster day partitions with a real backfill of a second sample day (`12302019`, downloaded).
2. numba or Rust/PyO3 book loop (the pure-Python book runs ~90-100k msgs/s on the large symbols).
3. IEX DEEP as a second venue, with an IEX-vs-Nasdaq top-of-book reconciliation.
4. Bitemporal corrections (trades as printed vs after `B`) with a DuckDB `as_of` query.
5. An event study of USO around the 10:30 ET EIA release.
6. Redpanda replay with sequence-gap checks (a stronger version of C11).
7. Order-book snapshots (top 10 levels every second).

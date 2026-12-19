# Parse rates (measured on this VM: 4 cores, 8 GB shared RAM, pure Python)

## Probe (probe 2026-12-19, first 10,000,000 messages)

| Rate | msgs/s | Peak RSS (MB) |
| --- | ---: | ---: |
| (a) framing only | 3,763,830 | 315 |
| (b) framing + type count + locate filter | 1,966,059 | 315 |
| (c) full decode of target messages (`decode()` per message) | 198,875 | 315 |
| (d) book | n/a: book not built yet | |

Average 31.461 bytes/message -> est. 357,456,297 messages; projected pass 1 = 3.0 min.

## Book rate (d) (2026-12-19)

rate (d) book: 106,545 msg/s over 834,219 target messages of part 0 (all 7 symbols, incl. Parquet writes), peak RSS 218 MB; target messages in 15 parts (manifest complete): 11,111,052 -> projected full-day book 1.7 min

## Full-day runs (2026-12-19, this VM: 4 cores, 8 GB RAM shared with the agent runtime, ~0.5-1 GB available)

| Stage | Work | Wall time | Rate | Peak RSS (MB) | Budget (P6b) |
| --- | --- | ---: | ---: | ---: | ---: |
| `gzip -dc` decompress | 4,764,426,091 -> 11,245,883,092 bytes | ~3 min | - | (gzip) | - |
| Pass 1 `obl parse` (framing + count + locate filter + part writes) | 368,366,634 messages, 15 parts | 209.1 s | 1,761,659 msg/s | 271 | 300 |
| Decode `obl parse --decode` (numpy structured dtypes, per part per type) | 11,111,052 target + S messages | 21.8 s | ~510,000 msg/s | 335 | 500 |
| Book `obl book` (final run with odd-lot + round-lot BBO), per symbol, sequential | | | | | 1,000 |
| - SPY | 3,065,460 messages | 29.9 s | 102,466 msg/s | 490 | |
| - QQQ | 3,453,285 | 34.2 s | 100,998 msg/s | 504 | |
| - AAPL | 1,668,775 | 18.0 s | 92,923 msg/s | 438 | |
| - MSFT | 1,653,563 | 18.3 s | 90,263 msg/s | 496 | |
| - GLD | 650,806 | 9.8 s | 66,408 msg/s | 343 | |
| - USO | 386,382 | 7.7 s | 50,031 msg/s | 266 | |
| - UNG | 232,775 | 6.3 s | 37,054 msg/s | 229 | |
| `obl check` (C1-C15 + NOII + reports) | full lake | ~10 s | - | - | - |
| `obl all` on the finished lake (every heavy step skipped) | - | 10.1 s | - | - | - |

Book rates include reading all 15 parts per symbol (the per-symbol filter skips other symbols'
records) and writing Parquet; small symbols are dominated by that fixed read cost. The book's
first full run, before the odd-lot / round-lot additions (B2), ran at 110-137k msg/s for the
big four symbols with peak RSS 381-441 MB (log: data/logs/old/book.run2.stdout).

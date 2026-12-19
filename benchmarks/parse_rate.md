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


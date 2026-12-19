# Data-quality report: Nasdaq TotalView-ITCH 5.0, 2019-01-30

- File: `01302019.NASDAQ_ITCH50.gz` (4,764,426,091 bytes gz; 11,245,883,092 bytes decompressed)
- sha256: `8c97b5b13bc451c012c2466fb7e258da134dab29aa47b67fe7b0088c78e870be`
- Trading date: 2019-01-30 (America/New_York)
- Targets: AAPL, MSFT, QQQ, SPY, USO, UNG, GLD
- Window: full day (pass 1 to end of file; book over all 15 parts)
- Run: 2026-12-19 17:27:45Z (`obl check`)

## Checks C1-C15

17 checks: 15 passed, 1 failed, 1 warned.

| Check | Severity | Status | Checked | Failed | Note |
| --- | --- | --- | ---: | ---: | --- |
| C1 bytes framed == file size | error | PASS | 368366634 | 0 | 368,366,634 frames; bytes framed 11,245,883,092 vs file 11,245,883,092; last message S/C: True |
| C2 source file | error | PASS | 3 | 0 | gz 4,764,426,091 bytes; sha256 8c97b5b13bc451c0...; gzip CRC OK: True |
| C3 count identities | error | PASS | 31 | 0 | 368,366,634 messages, 18 types, unknown types: none; 11,111,052 target+S messages in parts = 11,111,052 decoded rows |
| C4 session order | error | PASS | 1 | 0 | O 03:03:59.687760787; S 04:00:00.000181476; Q 09:30:00.000036157; M 16:00:00.000113132; E 20:00:00.000021363; C 20:05:00.000033998 |
| C4b session times | warn | PASS | 2 | 0 | S/Q and S/M must fall within their stated second |
| C5 share conservation | error | PASS | 7 | 0 | added = exec+cancel+delete+replaced+live: AAPL 169,111,177=169,111,177; MSFT 116,204,051=116,204,051; QQQ 431,272,514=431,272,514; SPY 332,035,488=332,035,488; USO 1,394,346,974=1,394,346,974; UNG 64,560,350=64,560,350; GLD 81,160,863=81,160,863 |
| C6 referential integrity | error | PASS | 28 | 0 | other quarantine reasons: none |
| C7 time order | error | PASS | 11111046 | 0 | per symbol, in seq order |
| C8 crossed book (regular) | error | PASS | 6396328 | 0 | bbo rows checked; crossed (bid > ask) during the regular session |
| C8b locked / crossed outside regular | warn | PASS | 7 | 0 | locked (bid == ask) and crossed-outside-regular top-of-book rows |
| C9 closing cross vs official close | error | PASS | 3 | 0 | Nasdaq-listed: AAPL 1652500 vs 1652500 MATCH; MSFT 1063800 vs 1063800 MATCH; QQQ 1656800 vs 1656800 MATCH. REPORTED (Arca-listed, see reconciliation.md): SPY, USO, UNG, GLD |
| C10 opening cross vs reference open | warn | WARN | 3 | 1 | AAPL 1632200 vs 1632500; MSFT 1046200 vs 1046200; QQQ 1634000 vs 1634000 |
| C11 gap minutes (regular hours) | warn | PASS | 2730 | 0 | 390 regular-hours minutes per symbol |
| C12 halts | warn | PASS | 7 | 0 | AAPL T at 03:08:34.618295747; GLD T at 03:08:34.981519141; MSFT T at 03:08:35.122207591; QQQ T at 03:08:35.201578985; SPY T at 03:08:35.253936551; UNG T at 03:08:35.295027332; USO T at 03:08:35.298860656 |
| C13 corrections | error | PASS | 0 | 0 | B messages for targets: 0 ({'AAPL': 0, 'MSFT': 0, 'QQQ': 0, 'SPY': 0, 'USO': 0, 'UNG': 0, 'GLD': 0}); file-wide B count (pass-1 manifest): 116. Printed vs corrected volume: AAPL 14,515,529/14,515,529; MSFT 13,347,965/13,347,965; QQQ 9,803,170/9,803,170; SPY 18,596,334/18,596,334; USO 2,758,565/2,758,565; UNG 268,396/268,396; GLD 2,196,491/2,196,491. Corrections are demonstrated by the test scenario (PLAN 4.3 step 9), not by this day's target data. |
| C14 volume share sanity | warn | PASS | 7 | 0 | Nasdaq printed / consolidated (unadj): AAPL 23.8%; MSFT 27.0%; QQQ 23.7%; SPY 20.1%; USO 13.4%; UNG 12.9%; GLD 18.1%. C15 FAILED, so the formula's no-double-count assumption (cross volume mirrored by printable-N C executions) is NOT confirmed on this file; see C15 |
| C15 cross volume consistency | error | FAIL | 6 | 6 | report-only (Arca-listed): GLD O OK; GLD C OK; SPY O OK; SPY C MISMATCH; UNG O OK; UNG C MISMATCH; USO O OK; USO C OK. Printable E/C/P shares at the cross timestamps (all crosses): 1 |

### Failures

#### C10 opening cross vs reference open (WARN)

Nasdaq-listed Q 'O' price == reference unadjusted open.

Note: AAPL 1632200 vs 1632500; MSFT 1046200 vs 1046200; QQQ 1634000 vs 1634000

Showing 1 of 1 failing rows.

| symbol | cross_px_e4 | ref_px_e4 | diff_e4 | diff_pct |
| --- | --- | --- | --- | --- |
| AAPL | 1632200 | 1632500 | -300 | -0.0184 |

#### C15 cross volume consistency (FAIL)

Nasdaq-listed crosses: sum of printable-N C shares at the Q ts == Q shares.

Note: report-only (Arca-listed): GLD O OK; GLD C OK; SPY O OK; SPY C MISMATCH; UNG O OK; UNG C MISMATCH; USO O OK; USO C OK. Printable E/C/P shares at the cross timestamps (all crosses): 1

Showing 5 of 6 failing rows.

| symbol | cross_type | q_shares | c_n_shares_at_ts | c_n_shares_1s | printable_execs_at_ts |
| --- | --- | --- | --- | --- | --- |
| AAPL | O | 770817 | 0 | 0 | 0 |
| AAPL | C | 2340937 | 0 | 0 | 0 |
| MSFT | O | 500581 | 0 | 0 | 0 |
| MSFT | C | 2606642 | 0 | 0 | 0 |
| QQQ | O | 68994 | 0 | 0 | 0 |

## Explanations

One entry per non-passing check. The interpretation is Devarata's to write (PLAN Block D); the pipeline only lists facts from the lake under each.

- **C10 opening cross vs reference open** (WARN): _explanation to be written by Devarata_
  - Facts from the lake: AAPL 1632200 vs 1632500; MSFT 1046200 vs 1046200; QQQ 1634000 vs 1634000
- **C15 cross volume consistency** (FAIL): _explanation to be written by Devarata_
  - Facts from the lake: The file has NO printable-N `C` executions at the Nasdaq-listed cross timestamps (and no printable E/C/P executions there either), so the Q message is the only report of the cross volume. Resting book orders that took part leave the book through `D` deletes around the cross (see the C15 table in reconciliation.md). The PLAN's assumption (cross volume mirrored by printable-N C messages) does not hold on this file; the no-double-count property of the volume formula holds for a different reason.

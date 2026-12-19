# Reconciliation: Nasdaq ITCH 2019-01-30 vs reference daily bars

Generated 2026-12-19 17:23:31Z by `obl check`. Reference: Yahoo chart API (the yfinance endpoint), split-adjusted close/open/volume unadjusted with split factors read from the same API (`clean/reference_daily`). Prices in $ (exact e4 / 10,000).

## Closing cross (C9) and volume share (C14)

| Symbol | Listing (R cat) | Nasdaq Q crosses in file | Nasdaq close cross | Last regular print <= 16:00 ET | Reference close (unadj) | Split factor | Diff (e4) | Diff % | Nasdaq printed volume | Consolidated volume_unadj | Nasdaq share % | C15 (close) | Verdict |
| --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| AAPL | Nasdaq (Q) | O 770,817 sh @ 1632200; C 2,340,937 sh @ 1652500 | 165.2500 x 2,340,937 | 165.2400 (lit, 100 sh, 15:59:59.959824763) | 165.2500 | 4 | 0 | 0.0 | 14,515,529 | 61,109,800 | 23.75 | MISMATCH (0 vs 2340937) | **MATCH** |
| MSFT | Nasdaq (Q) | O 500,581 sh @ 1046200; C 2,606,642 sh @ 1063800 | 106.3800 x 2,606,642 | 106.3800 (lit, 900 sh, 15:59:59.956062327) | 106.3800 | 1 | 0 | 0.0 | 13,347,965 | 49,471,900 | 26.98 | MISMATCH (0 vs 2606642) | **MATCH** |
| QQQ | Nasdaq (G) | O 68,994 sh @ 1634000; C 570,261 sh @ 1656800 | 165.6800 x 570,261 | 165.8000 (lit, 122 sh, 15:59:59.988779741) | 165.6800 | 1 | 0 | 0.0 | 9,803,170 | 41,346,500 | 23.71 | MISMATCH (0 vs 570261) | **MATCH** |
| SPY | NYSE Arca (P) | O 0 sh @ 0; C 500 sh @ 2674400 | 267.4400 x 500 | 267.5900 (lit, 600 sh, 15:59:59.989608589) | 267.5800 | 1 | cross -1400; last print 100 | last print 0.0037 | 18,596,334 | 92,473,700 | 20.11 | MISMATCH (1 vs 500) | **REPORTED** |
| USO | NYSE Arca (P) | O 0 sh @ 0; C 0 sh @ 0 | no Q with shares | 11.4050 (hidden, 643 sh, 15:59:55.332434849) | 11.4000 | 1/8 | cross n/a; last print 50 | last print 0.0439 | 2,758,565 | 20,660,000 | 13.35 | OK (0 vs 0) | **REPORTED** |
| UNG | NYSE Arca (P) | O 0 sh @ 0; C 200 sh @ 255500 | 25.5500 x 200 | 25.5500 (lit_px, 100 sh, 15:59:44.410923745) | 25.5600 | 1/4 | cross -100; last print -100 | last print -0.0391 | 268,396 | 2,085,000 | 12.87 | MISMATCH (0 vs 200) | **REPORTED** |
| GLD | NYSE Arca (P) | O 0 sh @ 0; C 0 sh @ 0 | no Q with shares | 124.6500 (lit, 170 sh, 15:59:59.555547081) | 124.6900 | 1 | cross n/a; last print -400 | last print -0.0321 | 2,196,491 | 12,104,000 | 18.15 | OK (0 vs 0) | **REPORTED** |

Verdict rule (PLAN section 7): Nasdaq-listed (R category Q/G/S) -> MATCH only if the single Q `C` cross with shares > 0 equals the reference unadjusted close exactly, else FAIL. Arca-listed (R category P) -> REPORTED: the facts in the file, no outcome assumed (the official close for these names comes from NYSE Arca's own closing auction).

## Opening cross (C10)

| Symbol | Listing | Nasdaq Q open cross | Reference open (unadj) | Diff (e4) | Diff % | Verdict |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| AAPL | Nasdaq | 163.2200 x 770,817 | 163.2500 | -300 | -0.0184 | FAIL |
| MSFT | Nasdaq | 104.6200 x 500,581 | 104.6200 | 0 | 0.0 | MATCH |
| QQQ | Nasdaq | 163.4000 x 68,994 | 163.4000 | 0 | 0.0 | MATCH |
| SPY | NYSE Arca | no Q with shares | 265.1000 | - | - | REPORTED |
| USO | NYSE Arca | no Q with shares | 11.3400 | - | - | REPORTED |
| UNG | NYSE Arca | no Q with shares | 25.6400 | - | - | REPORTED |
| GLD | NYSE Arca | no Q with shares | 123.9100 | - | - | REPORTED |

## Cross volume consistency (C15)

Per Q cross: shares on printable-N `C` executions at the cross timestamp (the check), the same within +/-1 s (diagnostic), printable E/C/P execution shares at the cross timestamp, and order deletes within +/-1 s of the cross.

| Symbol | Nasdaq-listed | Cross | Q shares | C(N) shares at ts | C(N) shares +/-1 s | Printable exec shares at ts | Deletes +/-1 s (orders / shares) | Result |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| AAPL | True | O | 770,817 | 0 | 0 | 0 | 118 / 12,082 | MISMATCH |
| AAPL | True | C | 2,340,937 | 0 | 0 | 0 | 41,208 / 5,154,993 | MISMATCH |
| GLD | False | O | 0 | 0 | 0 | 0 | 26 / 32,055 | OK |
| GLD | False | C | 0 | 0 | 0 | 0 | 198 / 75,824 | OK |
| MSFT | True | O | 500,581 | 0 | 0 | 0 | 48 / 4,140 | MISMATCH |
| MSFT | True | C | 2,606,642 | 0 | 0 | 0 | 20,808 / 4,316,472 | MISMATCH |
| QQQ | True | O | 68,994 | 0 | 0 | 0 | 303 / 194,089 | MISMATCH |
| QQQ | True | C | 570,261 | 0 | 0 | 0 | 8,147 / 1,654,141 | MISMATCH |
| SPY | False | O | 0 | 0 | 0 | 0 | 246 / 73,402 | OK |
| SPY | False | C | 500 | 1 | 1 | 1 | 1,205 / 955,156 | MISMATCH |
| UNG | False | O | 0 | 0 | 0 | 0 | 10 / 8,300 | OK |
| UNG | False | C | 200 | 0 | 0 | 0 | 114 / 82,635 | MISMATCH |
| USO | False | O | 0 | 0 | 0 | 0 | 12 / 112,500 | OK |
| USO | False | C | 0 | 0 | 0 | 0 | 196 / 651,067 | OK |

## Closing-auction diagnostics from NOII (B1)

Closing (`C`) NOII messages from 15:50 ET to 16:00 ET for Nasdaq-listed targets (`final/noii_close`). Each point is the first NOII at or after that time; the last row is the last NOII before the Q cross. Prices in e4 (1/10,000 $). `|near-Q|` and `|far-Q|` are distances to the Q closing-cross price; `paired-Q` is paired shares minus Q cross shares.

### AAPL (Q close 1652500 e4, 2,340,937 shares; 300 NOII)

| Point | Time ET | Paired | Imbalance | Dir | Near | Far | Ref | abs(near-Q) | abs(far-Q) | paired-Q |
| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 15:50 | 15:55:00.266134448 | 2,319,430 | 19,907 | S | 1651100 | 1650500 | 1652500 | 1400 | 2000 | -21,507 |
| 15:55 | 15:55:00.266134448 | 2,319,430 | 19,907 | S | 1651100 | 1650500 | 1652500 | 1400 | 2000 | -21,507 |
| 15:59 | 15:59:00.027225543 | 2,318,769 | 54,531 | S | 1653100 | 1652500 | 1654800 | 600 | 0 | -22,168 |
| last before cross | 15:59:59.037154233 | 2,349,783 | 14,105 | B | 1652500 | 1652500 | 1652400 | 0 | 0 | 8,846 |

### MSFT (Q close 1063800 e4, 2,606,642 shares; 300 NOII)

| Point | Time ET | Paired | Imbalance | Dir | Near | Far | Ref | abs(near-Q) | abs(far-Q) | paired-Q |
| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 15:50 | 15:55:00.264476830 | 2,180,241 | 427,571 | B | 1085000 | 0 | 1060900 | 21200 | None | -426,401 |
| 15:55 | 15:55:00.264476830 | 2,180,241 | 427,571 | B | 1085000 | 0 | 1060900 | 21200 | None | -426,401 |
| 15:59 | 15:59:00.137040494 | 2,486,002 | 120,940 | B | 1065800 | 1065800 | 1062800 | 2000 | 2000 | -120,640 |
| last before cross | 15:59:59.071660275 | 2,606,642 | 0 | N | 1063400 | 1063400 | 1063400 | 400 | 400 | 0 |

### QQQ (Q close 1656800 e4, 570,261 shares; 300 NOII)

| Point | Time ET | Paired | Imbalance | Dir | Near | Far | Ref | abs(near-Q) | abs(far-Q) | paired-Q |
| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 15:50 | 15:55:00.274905580 | 401,611 | 168,650 | B | 1700000 | 1738200 | 1656700 | 43200 | 81400 | -168,650 |
| 15:55 | 15:55:00.274905580 | 401,611 | 168,650 | B | 1700000 | 1738200 | 1656700 | 43200 | 81400 | -168,650 |
| 15:59 | 15:59:00.062429136 | 570,261 | 0 | N | 1657500 | 1657500 | 1657500 | 700 | 700 | 0 |
| last before cross | 15:59:59.029684965 | 570,161 | 0 | N | 1657700 | 1657700 | 1657700 | 900 | 900 | -100 |

Arca-listed targets (not diagnosed): SPY has 421 NOII messages in the file (R category P); USO has 420 NOII messages in the file (R category P); UNG has 420 NOII messages in the file (R category P); GLD has 421 NOII messages in the file (R category P).


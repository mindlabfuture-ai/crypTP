# Grade 1 v1 and v2 with 1:3 / 1:5 targets

Status: **FROZEN 2026-12-26, before any result with these targets was computed.** Requested by the owner after v1 and v2 failed with a 1:2 target.

**Exploratory only.** All coins here have already been used for Grade 1, and this is an after-the-fact change. A good result can justify a forward
paper test, nothing more.

## Rules
Entries, stop, costs, $2M volume limit and 5-position limit are exactly those of `docs/GRADE1_V2_PREREG.md`. Only the exit changes.
- **Main reading of "1:3 minimum, full TP 1:5":** close half at +3R and the other half at +5R. The stop stays at its original level for both halves
  (no break-even move). Whatever is left after 30 days is closed at market. The position slot is held until the last half closes.
- Reported beside it: the whole position at 1:2 (old rule), 1:3 and 1:5.
- Break-even win rates before costs: 1:2 33.3%, 1:3 25.0%, 1:5 16.7%.

## Data
The 281 coins (`docs/grade1_ema_universe.txt`) and the 273 coins (`docs/grade1_v2_universe.txt`), pooled as one 554-coin portfolio, one run. Each set is
also shown alone (halves split at 2022-06-01, as before), and the six original coins with the settings of the first test (v1: 3 positions, 2 bps, no volume limit).

## Worth a forward paper test only if ALL hold for the main exit on the pooled coins (v1 and v2 judged separately)
Bootstrap 99% > 0; PF >= 1.15; max drawdown < 25%; both halves > 0; longs and shorts > 0; > 0 on both coin sets; > 0 without the top five coins;
above the 95th percentile of 200 matched random-entry runs with the same exits.

---
# RESULT (single frozen run, 2026-12-26)

Status: **FAIL for v1 and v2: all 8 conditions missed by both.** The test fixture for the split exit was corrected before the run; rules unchanged.

| 554 coins, after costs | Trades | Win % | Avg R | SE | PF | Net (1% risk) | Max DD |
|---|---|---|---|---|---|---|---|
| v1, 1:2 (old) | 2,009 | 31.1 | -0.123 | 0.031 | 0.83 | -93.1% | -94.7% |
| v1, 1:3 | 1,742 | 24.3 | -0.107 | 0.041 | 0.87 | -88.0% | -92.0% |
| v1, 1:5 | 1,467 | 18.0 | -0.115 | 0.055 | 0.87 | -86.5% | -93.9% |
| **v1, half 1:3 + half 1:5** | 1,467 | 24.2 | **-0.113** | 0.047 | 0.86 | -85.0% | -91.1% |
| v2, 1:2 (old) | 497 | 27.0 | -0.246 | 0.060 | 0.68 | -71.9% | -74.3% |
| v2, 1:3 | 483 | 20.9 | -0.249 | 0.073 | 0.70 | -71.7% | -77.1% |
| v2, 1:5 | 469 | 16.4 | -0.212 | 0.093 | 0.76 | -66.3% | -71.4% |
| **v2, half 1:3 + half 1:5** | 469 | 20.5 | **-0.240** | 0.080 | 0.71 | -69.7% | -73.4% |

| Main exit | v1 | v2 |
|---|---|---|
| Zero costs | -0.043 | -0.167 |
| First / second half | -0.047 / -0.144 | -0.216 / -0.247 |
| Longs / shorts | -0.006 / -0.259 | -0.189 / -0.320 |
| 281 coins / 273 coins | -0.148 / -0.009 | -0.305 / -0.049 |
| Without top five coins | -0.154 | -0.324 |
| Bootstrap 5-95% | -0.213 to -0.008 | -0.382 to -0.086 |
| Random entries, median / p95 | +0.026 / +0.091 | +0.066 / +0.191 |
| Both halves of the position stopped | 1,109 of 1,467 | 373 of 469 |

Six original coins, first-test settings, v1: 1:2 +0.043 (180), 1:3 +0.056 (177), 1:5 -0.112 (171), split -0.032 (171); SE 0.11-0.16, so none differs
from zero.

Reading: a wider target lowers the win rate about as much as it raises the payoff. The average barely moves (v1 -0.107 to -0.123, v2 -0.212 to
-0.249), so the problem is the entry, not the target. No forward paper test is justified by this result.

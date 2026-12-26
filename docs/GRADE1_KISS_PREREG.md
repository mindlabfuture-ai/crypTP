# Grade 1 + EMA 50 "kiss" (MOMOL) confluence

Status: **FROZEN 2026-12-26, before any result was computed.** Requested by the owner. New source: the public reel "MOMOL STRATEGY by Gureishi Trades" (BigDaddy Daks v2),
watched and transcribed in full. It is a new source in the sense of `docs/GRADE1_EMA_PREREG.md`, so the closed Grade 1 file is reopened for this one test.

**Exploratory only.** Every coin here was already used for Grade 1. A pass allows a forward paper test, nothing more.

## What the reel teaches (4H)
1. The 20/50/100/200 EMAs are lined up in one direction; tangled = no trade.
2. History: price already kissed the same EMA at least twice.
3. Do not chase; wait for price to come back to the EMA.
4. Enter after a body close back above the EMA; a wick through it is fine. Mirror for shorts.
5. Stop beyond the kiss wick, target the last high. Consecutive closes below the EMA end it.
6. Their own test of the simple version: 576 trades on 4 coins, 44% reached the target, "worse than a coin toss" alone. Hence: use it as a confluence, lined up with the strongest FVG.

## Rules
Grade 1 v1 unchanged (BOS, gap, inducement, discount, first return, 15m CHoCH, stop beyond the origin, 1:2), and additionally:
- **Kiss:** from the first touch of the gap, within the same 24h window, a 4H candle reaches both the gap and the EMA 50 and closes back on the trend side of it.
- **Invalid (owner's rule):** any 4H close beyond the EMA 50 between the touch and the entry cancels the setup.
- Entry: next 15m open once both the kiss candle has closed and the 15m CHoCH has happened. It must still be in discount and the stop untouched.
- **History:** >= 2 earlier separate kisses of the EMA 50. Separate = price was >= 1 ATR away in between. Two closes in a row beyond the EMA reset the count.
- **Lined up:** 20 > 50 > 100 > 200 at the kiss candle (reverse for shorts).

My conventions, not in the reel: 1 ATR for "away", two closes for "consecutive", the 24h window (from v1). Not to be adjusted.

## Two versions, each judged alone
- **Full** (kiss + history + lined up): the taught rule.
- **Kiss only** (no history or line-up).

## Expected sample (counted without reading outcomes, 554 coins, before position limits)
Full 67, kiss only 546, kiss + line-up 363. **The full rule cannot reach the 150-trade minimum, so its best possible result is INCONCLUSIVE.** The two versions, not one, are judged because of this count.

## Data and costs
560 coins: the 281, the 273 and the six originals. $2M volume, 10 bps slippage, 0.055% fee per side, 0.01%/8h funding, 5 positions, one per coin.

## Criteria (ALL)
>= 150 trades (else INCONCLUSIVE); month bootstrap 99% > 0; PF >= 1.15; max DD < 25%; before and after 2022-06-01 > 0; longs and shorts > 0; > 0 without the top five coins; above p95 of
200 matched random-entry runs; better than v1 on the same coins.

## Reported, not selecting
v1; kiss + line-up; zero costs; half at 1:3 and half at 1:5; exit on a 4H close beyond the EMA 50; kiss instead of the 15m CHoCH, also with the reel's own stop and target; v1 trades without a kiss.
Known weakness: random entries fall anywhere in the month, so some start before the move that made the setup; this flatters the control.

---
# RESULT (single frozen run, 2026-12-26; rules unchanged)

Status: **Full rule INCONCLUSIVE, no pass (70 trades, average below zero). Kiss only FAIL.** Separate code recomputed all 583 judged outcomes, the kiss, the "no close beyond the EMA"
rule, history, line-up and volume: 0 mismatches.

| 560 coins, after costs | Trades | Win % | Avg R | SE | PF | Max DD |
|---|---|---|---|---|---|---|
| **Full** (kiss + history + lined up) | 70 | 30.0 | **-0.150** | 0.165 | 0.80 | -16.6% |
| **Kiss only** | 513 | 32.7 | **-0.070** | 0.062 | 0.90 | -49.1% |
| v1, no kiss required | 2,087 | 31.1 | -0.124 | 0.030 | 0.83 | -95.7% |
| v1 trades without a kiss | 1,994 | 31.1 | -0.126 | 0.031 | 0.83 | -95.4% |
| Kiss + line-up | 352 | 33.0 | -0.064 | 0.076 | 0.91 | -40.8% |
| Zero costs: full / kiss only | 71 / 512 | 31.0 / 33.2 | -0.076 / -0.005 | 0.165 / 0.062 | 0.89 / 0.99 | |
| Half 1:3 + half 1:5: full / kiss only | 70 / 496 | 24.3 / 25.4 | +0.007 / +0.030 | 0.233 / 0.088 | 1.01 / 1.04 | -19.9% / -53.8% |
| Exit on a 4H close beyond the EMA: full / kiss only | 70 / 534 | 15.7 / 19.7 | -0.181 / -0.080 | 0.112 / 0.041 | 0.61 / 0.80 | |
| Kiss instead of the CHoCH: full / kiss only | 127 / 832 | 30.7 / 33.7 | -0.134 / -0.053 | 0.122 / 0.049 | 0.81 / 0.92 | |
| ... with the reel's stop and target: full / kiss only | 161 / 1,100 | 16.8 / 19.4 | -0.346 / -0.213 | 0.155 / 0.065 | 0.62 / 0.76 | |

| Criterion | Full | Kiss only |
|---|---|---|
| >= 150 trades | **FAIL** (70) | pass (513) |
| Bootstrap 99% > 0 (5-95% range) | **FAIL** (-0.403 to +0.130) | **FAIL** (-0.204 to +0.069) |
| PF >= 1.15 | **FAIL** | **FAIL** |
| Max DD < 25% | pass | **FAIL** |
| Before / after 2022-06 > 0 | **FAIL** (-0.320 / -0.055) | **FAIL** (-0.057 / -0.075) |
| Longs / shorts > 0 | **FAIL** (+0.065 / -0.312) | **FAIL** (+0.039 / -0.179) |
| Without top five coins > 0 | **FAIL** (-0.350) | **FAIL** (-0.130) |
| Beats random p95 | **FAIL** (+0.497) | **FAIL** (+0.225) |
| Beats v1 | **FAIL** | pass |

Reading:
- The kiss made Grade 1 lose a little less (-0.070 vs -0.124), but that gap is within the noise, and it still only reaches about break-even with zero costs.
- History and line-up did not visibly help and cut the sample to 70 trades in nine years over 560 coins. That is too few to prove or rule out a modest edge.
- The two slightly positive rows (1:3 + 1:5) have errors 3 to 30 times their size, are two of many variants, and were not judged. Not a lead.
- The random control is flattered (see above). Both versions fail without that criterion.
- The reel is candid that the kiss alone loses. This test finds that adding it to Grade 1, as mechanised here, does not turn Grade 1 profitable. A discretionary reading may differ.
- No forward paper test is justified by this result. Grade 1 is closed again.

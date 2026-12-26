# Grade 1 v2: strong departure + order block

Status: **FROZEN. Approved by the owner on 2026-12-26, before any v2 result was computed.** Approval covers stage 1; stage 2 follows only if stage 1
survives.

## This would be an exception to our own rule
`docs/GRADE1_EMA_PREREG.md` closed historical testing of Grade 1 unless the walkthrough video showed different rules. That video is still unseen
(Discord needs a login). These rules come from re-reading the same reels after two failed tests, so it is weaker evidence than a new source, and
it is the third attempt. The owner approved the exception.

## What the second viewing found (rules sections of 9 reels: one frame per second, stronger transcription model)
| Taught or drawn | In v1? | v2 |
|---|---|---|
| The move must be strong: "no strong move, no order block"; "strong departure?" is on the zone checklist | **No.** Any BOS leg with a gap >= 0.1 ATR counted | Required |
| "In our Grade 1, the order block is inside the demand zone, the strongest FVG on top of it" | **Left out**, noted as optional confluence | Required |
| Target is the opposite zone or liquidity | Reported only in the first run; 2R was the main target | Unchanged: 2R |
| EMA 200 drawn sloping with the trade | Distance only | Not used: the EMA test failed |
| Short base; equal lows; pivot; accumulation; volume | No | Still left out: vague, or called extra confluence |
| BOS body close, lowest gap, discount, IDM first, first return, 15m CHoCH, stop beyond invalidation | Yes | Unchanged |

Nothing seen contradicts a v1 rule. The two additions are omissions, not bugs.

## Rules
The engine and parameters of v1, with the $2M volume limit, 10 bps slippage and 5-position limit of the EMA test, no EMA rule, plus:
1. **Strong departure.** The middle candle of the strongest gap has a body (close - open, in the trade direction) >= 1.0 x ATR(14) of that bar.
2. **Order block.** The candle immediately before it closed against the trade direction (red for longs, green for shorts).

The 1.0 ATR is my convention; the reels give no number. It is not to be adjusted.

## Two stages
**Stage 1, cheap check on the 281 coins already used.** 422 of 2,641 setups there meet both rules (counted without reading outcomes, before
position limits). Those coins lost money under v1, so this stage can only stop the idea, never support it. Stop if net avg R <= 0, or if it does
not beat v1 on the same coins.

**Stage 2, only if stage 1 survives.** `docs/grade1_v2_universe.txt`, frozen before stage 1: all 273 Binance spot USDT pairs first listed 2022-01 or
later with >= 6 months of data, 599 coin-years, 47 of them stopped, none used for Grade 1. Excluded by name: stablecoins, wrapped/staked copies, gold and
tokenised stocks. Some are renamed successors of older coins. Pro rata, expect **about 160 trades**.
All must hold:
- >= 150 trades, otherwise INCONCLUSIVE.
- Every other criterion of the EMA test, with "beats Grade 1 without the EMA" replaced by "beats v1 on the same coins".

## Limits known in advance
- About 160 trades gives an SE near 0.10R, so only an average of roughly +0.25R or more would pass. A smaller real edge would be missed.
- v1 averaged -0.125R on 1,677 trades. Two filters would have to turn a clear loser into a clear winner; that is unlikely.
- The author's own count for order block + FVG was 37.4% wins at 1:2 before fees (164/439), not distinguishable from break-even.
- New listings are thin and volatile, and many could not be shorted.

## After
- Stopped or not passed: Grade 1 stays closed. A v3 would need the walkthrough video or another new source.
- PASS: at least 100 forward paper trades before any real money.

## Build details fixed before the run
- Both conditions use the strongest gap's own three candles: candle 2 is the strong move, candle 1 the order block. A setup that fails is skipped;
  the next gap is not substituted.
- v1 here = the "EMA not required" rule of the EMA test (same costs, volume and position limits).
- Runner: `tools/run_grade1_v2.py`. Reported, not selecting: each condition alone, zero costs, halves, sides, years, bootstrap, random entries.

---
# RESULT, stage 1 (single frozen run, 2026-12-26; rules unchanged)

Status: **STOPPED at stage 1.** Net avg R is below zero and worse than v1. Stage 2 was not run and its 273 coins remain unused: no prices were
downloaded and no outcome was computed.

| 281 coins, after costs | Trades | Win % | Avg R | SE | PF | Net (1% risk) | Max DD |
|---|---|---|---|---|---|---|---|
| **v2 (both conditions)** | 373 | 25.7 | -0.282 | 0.068 | 0.64 | -66.2% | -67.5% |
| v1 | 1,677 | 31.1 | -0.125 | 0.034 | 0.83 | -89.6% | -90.5% |
| Strong move only | 662 | 29.6 | -0.169 | 0.053 | 0.77 | -69.3% | -73.8% |
| Order block only | 822 | 28.8 | -0.191 | 0.047 | 0.75 | -80.7% | -83.0% |
| v2, zero costs | 374 | 26.2 | -0.217 | 0.068 | 0.71 | -57.0% | -59.0% |

Halves -0.291 / -0.279; longs -0.181 (221), shorts -0.430 (152); without the top five coins -0.363. Bootstrap 5-95%: -0.409 to -0.147. Random
entries: median +0.039R, p95 +0.124R. Prefix test passed. Separate code recomputed all 373 outcomes, both conditions and the volume filter: 0
mismatches.

Reading:
- The two taught conditions left out of v1 were not what was missing. Each alone, and both together, gave a lower average than v1.
- These coins were already used, so this only stops the idea; it is not evidence for trading the reverse.
- Grade 1 stays closed. A v3 needs the walkthrough video or another new source, not another reading of the same reels.

---
# Stage 2 override (written before any stage 2 price was downloaded)
The frozen rules say stage 2 runs only if stage 1 survives. It did not. On 2026-12-26 the owner asked for stage 2 anyway.
- Rules, coin list, costs and all pass criteria stay exactly as frozen. One run.
- Because stage 1 failed, a stage 2 pass would be conflicting evidence, not a confirmation: it would allow a forward paper test only.
- This uses up the 273 coins for Grade 1. They cannot serve as unseen data for a later version.

---
# RESULT, stage 2 (single run under the override, 2026-12-26; rules unchanged)

Status: **INCONCLUSIVE, no pass.** 148 trades, two short of the 150 minimum; six other criteria also failed. All 273 coins loaded with no missing
files, 93 produced trades. Separate code recomputed all 148 outcomes, both conditions and the volume filter: 0 mismatches.

| 273 new coins, after costs | Trades | Win % | Avg R | SE | PF | Net (1% risk) | Max DD |
|---|---|---|---|---|---|---|---|
| **v2** | 148 | 33.8 | -0.041 | 0.117 | 0.94 | -7.3% | -17.8% |
| v1 | 808 | 31.3 | -0.116 | 0.049 | 0.84 | -63.8% | -72.6% |
| Strong move only | 285 | 31.6 | -0.107 | 0.083 | 0.85 | -28.4% | -36.9% |
| Order block only | 333 | 32.1 | -0.098 | 0.077 | 0.86 | -30.1% | -39.6% |
| v2, zero costs | 149 | 36.2 | +0.078 | 0.118 | 1.12 | +10.7% | -16.6% |

| Criterion | Result |
|---|---|
| >= 150 trades | **FAIL** (148) |
| Bootstrap 99% > 0 | **FAIL** (5-95%: -0.242 to +0.139) |
| PF >= 1.15 | **FAIL** (0.94) |
| Max DD < 25% | pass (-17.8%) |
| Both halves > 0 | **FAIL** (-0.150 / -0.001) |
| Longs and shorts > 0 | **FAIL** (-0.235 / +0.251) |
| Without top five coins > 0 | **FAIL** (-0.147) |
| Beats random-entry p95 | **FAIL** (-0.041 vs +0.230; random median +0.033) |
| Beats v1 | pass (-0.041 vs -0.116) |
| Prefix test | pass |

Reading:
- Close to break-even before costs and slightly negative after them. The sample is too small to separate that from a small gain or loss.
- The gain over v1 (0.075R) is well inside the noise and has the opposite sign to stage 1, where v2 was 0.157R worse than v1.
- Shorts: +0.251R (59 trades, SE 0.195) here against -0.430R (152 trades) in stage 1. That is not a lead.
- v1 lost on these unseen coins too, at almost the same rate as before (-0.116R vs -0.125R).
- Grade 1 is closed. These coins are now used, so there is no unseen Binance spot history of this kind left for a v3.

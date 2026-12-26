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

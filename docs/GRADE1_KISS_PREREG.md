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

# Grade 1 strategy (BigDaddy Daks / Mochi Web3) — pre-registration

Status: **FROZEN. Approved by the owner on 2026-12-26, before anything was run.** The walkthrough video was still unseen at approval.

## Source
12 public reels, chapters 6-8 (narration auto-transcribed, slides read from sampled frames). **Not seen:** "Grade 1 Walkthrough: One Full
Trade" (Discord only). If it contradicts a rule below, change the rule BEFORE approval, never after a run.

This is not the same as the EMA-pullback rule or `cryptp/candd.py` (weekly sweep) on `main`, which cite other `grade1-strategy` notes.

## What the reels say
| Element | Taught rule | Reel |
|---|---|---|
| BOS | Body close beyond the last swing, not a wick | Premium/Discount, Equal Highs |
| Strongest FVG | The LOWEST gap in the move that made the BOS (highest for shorts) | Inducement |
| Discount | Range = swing low to swing high of the BOS move; buy only below 50%, sell only above | Premium/Discount |
| Inducement (IDM) | First small pullback low in front of the zone; it must be taken before the zone is trusted | Inducement |
| EMA 200 | "Stronger if it is there too": confluence, and a journal checklist item | Inducement, Order Block, Journal |
| Entry | First return only. Do not buy on touch: wait for a 15m rejection or CHoCH with a body close | Order Block, Pivot, S/R |
| Stop | Beyond the invalidation, with allowance; not on the obvious line | Equal Highs, Pivot |
| Target | 1:2 in their counts and journal example; opposite liquidity/zone elsewhere | Order Block, Journal, Liquidity |
| Risk | 1% per trade | several |
| Known weakness | Front-running: price often turns just before the zone | nearly all |

Order block, demand zone, pivot area, equal lows and accumulation are described as extra confluence. They are NOT required here: every extra
discretionary filter is another way to overfit. Trend lines are not tied to Grade 1 in the reels and are left out.

### Their own published counts (BTC 4H since Aug 2017, 1:2 target, NO fees; break-even is 33.3%)
| Setup | Wins | Win % | Gross avg R (computed here) |
|---|---|---|---|
| Order block, first return | 200/555 | 36.0 | +0.08 (SE 0.06) |
| ... with FVG | 164/439 | 37.4 | +0.12 (SE 0.07) |
| ... without FVG | 36/116 | 31.0 | -0.07 (SE 0.13) |
| Supply/demand zone, first return | 104/319 | 32.6 | -0.02 (SE 0.08) |

None is distinguishable from zero, before costs. The reels say so themselves ("halos tabla lang, wala pang fees"). None of these counts is
the full Grade 1 rule, so this test asks whether discount + IDM + 15m confirmation add enough to beat costs.

## Data
Binance spot 4H and 15m monthly archives (data.binance.vision), closed candles, UTC, each coin from its first full month to 2026-11:
BTC, ETH, BNB, XRP, ADA, SOL. Spot is a proxy for the perp. Not fresh data: the author counted on BTC 4H, and this repo has tested several of
these coins since 2022, hence the strict criteria. These are surviving large coins, which flatters longs.

## Rules (long shown; short is the exact mirror)
Numbers marked * are my conventions where the reels give none.
1. **Structure.** 4H fractal swings, 5 bars each side*, usable only once confirmed. Small pullbacks use 2 bars each side*. Two sizes are needed:
   with one size, the high after the IDM would itself count as a new BOS and replace the setup.
2. **BOS.** First 4H close above the latest confirmed, unbroken structural swing high. Leg origin = lowest low from that swing high to the BOS bar.
3. **Strongest FVG.** Bullish gap: low[k] > high[k-2], size >= 0.1 x ATR(14)*, all three candles between the origin bar and the BOS bar. Take the
   lowest one. No gap -> no setup. It must be untouched when the BOS closes.
4. **IDM.** First confirmed small swing low after the origin that sits above the gap top. It counts as taken when price later trades below it.
   If price reaches the gap before an IDM is confirmed, the setup is void.
5. **Discount.** At the first touch, the gap top must be <= 50% of the range from the origin low to the highest high since.
6. **First return.** The first trade at or below the gap top, after the IDM is taken (both may happen within one 4H bar, in 15m order). Void after
   120 4H bars*, or if a new structural BOS in either direction comes first (new BOS = new range).
7. **Confirmation.** Within 96 15m bars* of the touch, a 15m close above the latest confirmed 15m swing high (3 bars each side*). Enter at the next
   15m open, as taker. Void if price trades at the stop level first, or if the entry is above the 50% line.
8. **Stop.** Origin low - 0.1 x 4H ATR(14)*. Skip if the distance is < 0.5% or > 10% of entry*.
9. **Target.** +2R, full size. No break-even or trailing move. Close at market after 180 4H bars*.
10. **Same-bar ambiguity.** Evaluated on 15m bars; if stop and target are both inside one bar, the stop is assumed first. Gaps fill at the open.
11. **Risk.** 1% of equity per trade, one position per coin, max 3 open in total, 3x max leverage.
12. **Costs.** 0.055% per side + 2 bps slippage per market/stop fill. Funding charged at 0.01% per 8h to BOTH sides (conservative).

## Pass criteria (six coins pooled, full period, run once; ALL must hold)
- >= 200 trades. Fewer -> INCONCLUSIVE, not a pass.
- Net avg R > 0 at the 99% one-sided level, by bootstrap over calendar months (coins move together, so trades are not independent).
- Net profit factor >= 1.15 and max drawdown < 25%.
- Net avg R > 0 in both time halves, on at least 4 of 6 coins, and on the five coins without BTC pooled.
- Beats the 95th percentile of 200 random-entry runs matched on coin, side, month, stop distance, target and count.
- Prefix (no-lookahead) test and price-mirror test pass before the run.

Any miss -> no pass and no retuning. There are already 12 pre-registration files in this folder.

## Reported, not selecting
- **EMA 200 tier:** the 4H EMA200 within 0.5 x ATR* of the gap at the touch, vs not. The most relevant secondary result.
- Limit entry on touch vs confirmation: does waiting for the 15m CHoCH help?
- One filter removed at a time: IDM, discount, strongest gap (use the highest gap instead).
- Opposite-liquidity target (highest high of the range) instead of 2R; long-only; short-only; zero costs.
- **Front-run rate:** setups where price came within 0.25 x ATR* of the gap, never touched it, then reached the range high.
- Funnel: BOS -> gap -> IDM -> discount -> touch -> confirmed -> traded.
- BTC-only order-block first-return count beside the author's 555, as a check on my definitions.

## After
- FAIL or INCONCLUSIVE: no live use. Optional paper journal with the author's four checklist questions.
- PASS: at least 100 forward paper trades (the reel's upper guide) before any real money.

## Build details fixed before the run (gaps in the wording above, not tuning)
- Only the single latest confirmed structural swing is watched; once a close breaks it, wait for a new one. Swings: strictly beyond the left
  bars, equal allowed on the right. Origin and gap candles may include the origin bar itself. If the lowest gap was touched before the BOS
  closed, there is no setup (the next gap is not substituted).
- The IDM may form, and be taken, before the BOS closes. The 50% line is frozen at the first touch, from prices before the touch bar.
- Stop buffer and gap/EMA distances use the ATR of the BOS bar. Confirmation bars are the 96 after the touch bar.
- R = filled entry minus stop. The target is a resting limit (no slippage). Time exit = 2,880 15m bars.
- Funding is counted at each 00/08/16 UTC boundary crossed. Trades are taken in entry-time order; a setup that comes while its coin has a
  position, or while 3 are open, is skipped. Drawdown is on closed-trade equity. Halves split at the calendar midpoint of the data.
- Bootstrap: 10,000 resamples of entry months. Random entries ignore the position limits.

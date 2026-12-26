# Grade 1 with the EMA 200 required, on new coins — pre-registration

Status: **FROZEN. Approved by the owner on 2026-12-26, before any result was computed on these coins.**

## Question
In the first run (docs/GRADE1_PREREG.md, no pass) the 22 trades with the 4H EMA 200 at the gap averaged +0.298R (SE 0.324), the other 158
+0.008R. That split was one of about ten looked at, so it may be luck. This test asks one question: **does Grade 1 with the EMA 200 at the gap
make money after costs on coins that were not used to find it?** The author calls the EMA "stronger if it is there", so requiring it is my
stricter version, not the taught minimum.

## Coins (fixed list: `docs/grade1_ema_universe.txt`)
- All 281 Binance spot USDT pairs whose archive starts by 2021-12 and has at least 24 months of data to 2026-11. Excluded: the six coins of the
  first run, stablecoins, fiat, wrapped/staked copies, tokenised gold and leveraged tokens.
- **122 of them stopped trading before 2026-11 and stay in**, so coins that died are counted.
- "New" means new to Grade 1. Some were used in this repo for other strategies.
- Same archive, first partial month dropped. If a pair has a hole of more than 3 days in its 15m candles (halt, relaunch, swapped token), each
  side of the hole is treated as a separate coin history; an open trade is closed at the last price before it.

## Rules
Exactly the engine and parameters of the first run (`cryptp/grade1.py` defaults: BOS, lowest gap, inducement, discount, 15m confirmation, stop
beyond the origin, 1:2 target, long and short), with these changes only:
1. **EMA 200 required.** At the first touch, the last closed 4H EMA200 lies within 0.5 x ATR of the gap. This is the definition already coded and
   reported in the first run; it is not adjusted.
2. **Liquidity.** Average daily quote volume over the previous 30 days (closed 4H candles) is at least $2M at the touch.
3. **Slippage 10 bps** per market or stop fill instead of 2, because these coins are thinner. Fee 0.055% per side and funding unchanged.
4. **Up to 5 positions** open in total instead of 3 (one per coin, 1% risk each), because there are far more coins.

## Expected sample (counted without reading any outcome)
Two random draws of 20 coins (226 coin-years) gave 102 EMA setups, 64 of them above $2M: about 0.28 per coin-year. Over the list's 1,544
coin-years that is roughly **440 trades** before position limits (sampling error alone: about 330-550). The $2M limit was chosen from these counts;
$10M would have left about 140.
- With about 440 trades the SE should be near 0.07-0.09R, so an average of about +0.2R is needed to pass.
- If the true edge is +0.30R the test should pass roughly 9 times in 10; if it is +0.15R, only about 3 in 10. A fail therefore rules out a large
  edge, not a small one.

## Pass criteria (run once; ALL must hold)
- >= 250 trades. Fewer -> INCONCLUSIVE.
- Net avg R > 0 at the 99% one-sided level, by bootstrap over calendar months.
- Net profit factor >= 1.15 and max drawdown < 25%.
- Net avg R > 0 in both time halves (split at the calendar midpoint).
- Net avg R > 0 for longs and for shorts separately.
- Still > 0 after removing the five coins that contributed the most R.
- Beats the 95th percentile of 200 random-entry runs matched on coin, side, month, stop distance, target and count.
- **Beats Grade 1 WITHOUT the EMA on the same coins, period, costs and volume limit** (higher net avg R). Otherwise the EMA adds nothing.
- Prefix (no-lookahead) and mirror tests pass, including the volume and hole rules.

Any miss -> no pass and no retuning, and no third Grade 1 test on historical data unless the unseen walkthrough video shows different rules.

## Reported, not selecting
Win rate; zero costs; slippage at 2 and 20 bps; still-trading vs stopped coins; volume above and below $10M; results by year; the difference
between EMA and non-EMA trades with its bootstrap interval; skipped trades due to position limits; funnel.

## Limits known in advance
- Coins move together, so 281 coins are far fewer than 281 independent tests; the month bootstrap is there for that.
- Spot candles stand in for perps. Many of these coins had no perp for part of the period, so some shorts could not have been taken.
- The walkthrough video is still unseen.

## After
- FAIL or INCONCLUSIVE: Grade 1 is closed as a mechanical strategy here.
- PASS: at least 100 forward paper trades before any real money.

## Build details fixed before the run (gaps in the wording above, not tuning)
- Volume = close x base volume summed over the last 180 closed 4H candles before the touch, divided by 30. Fewer than 180 candles -> no trade.
- After a hole of more than 3 days all indicators, swings and zones start again from nothing.
- The "without the EMA" comparison is the same rule with the EMA requirement switched off (EMA trades included), with its own position limits.
  EMA vs non-EMA trades is the separate, reported-only split.
- "Five coins that contributed the most R" = the five largest sums of net R. Ties for a free position slot go in alphabetical order.
- Random entries are drawn from the same coin, same month and same side of any hole, and ignore position limits.
- The three no-lookahead cuts (30/55/80%) are run on every coin history.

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

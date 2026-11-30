# Trading agent (paper by default)

`cryptp/tradebot/` runs both official strategies on MEXC USDT perpetuals, on closed candles only:

| Strategy | Rule (source of truth) | Risk per trade |
|---|---|---|
| **Trend Pullback Swing** | 4H 100/200 EMA cross within 120 candles, pullback to the 20 EMA, close beyond the prior 3 highs/lows, entry next 4H open, stop = 5-candle extreme -/+ 0.3 ATR, 5R, 144-candle cap (`grade1-strategy/final-suggestion.md`, same code path as `scan_4h.py`) | 0.20% of equity |
| **Sweep Reversal Ladder** (candidate D) | 4H 100/200 bias + 200 EMA slope over 6 bars, previous-week sweep, CHoCH, first displacement 15m FVG, ladder at gap top / halfway / middle sized 1:2:3, stop = sweep extreme -/+ 0.3 ATR, 3R from the **filled average**, 72h cap after the first fill (`cryptp/candd.py`, the screener behind `/screener-d`) | 0.20% of equity if every level fills |

Default universe: **auto watchlist**, the same list the dashboards scan (top 150 MEXC USDT perps by 24h volume, at least 2M USDT, stock/commodity/gold/index perps skipped), rebuilt hourly; any coin with an open or pending trade is always kept in the scan. A cycle over ~110 coins takes about 2 minutes. **Both backtests used only 25 coins**: results on the wider, smaller and newer coins are untested, so treat paper results from the extra coins separately (the ledger and `trades.csv` have the coin on every trade). To go back, set `symbols: [ETH, SOL, ...]` (e.g. `cryptp.candd.SYMBOLS`). With many more signals the 6-trade / 1.5% open-risk caps will bind and the first signals in volume order win.

## Run

```
python -m cryptp.tradebot once      # one cycle (good for cron / a first look)
python -m cryptp.tradebot run       # loop: a cycle a few seconds after every 15m close
python -m cryptp.tradebot status    # equity, open/pending trades, win rate, avg R per strategy
python -m cryptp.tradebot resume    # clear a drawdown/reconcile halt after you have looked at it
```
Settings: copy `tradebot.example.yaml` to `tradebot.yaml`. Everything has a default; the file only overrides.
State lives in `state/tradebot/` (`state.json`, `trades.csv`, `events.log`), safe to kill and restart. Create a file named `KILL` to stop all new entries.

## Paper fills (what is simulated)
- Swing: market entry at the 4H open of the entry candle (15m candle that starts when the signal candle closes), stop first if a candle touches both stop and target, gap through the stop fills at the open.
- Ladder: resting limits fill when a 15m low/high reaches them, only while the ladder is valid (16 bars after the FVG) and no close is beyond the far edge of the gap; the target and R follow the filled average. Replayed over 21 historical setups this matches the screener's own trade walk-through exactly (same exits, same R).
- Costs: 0.03% fee per side, 5 bps slippage on market entries and stop/time-cap exits (backtests: 0.06% round trip, 0.05% per side). Funding is not simulated (the analyst estimates it).
- A signal or ladder older than 30 / 10 minutes when the agent sees it (it was down) is logged and skipped, never back-filled.

## Risk limits (deterministic code, `risk.py`; every entry passes them)
Per trade 0.20%; daily realized loss stops new entries at 1.0% of day-start equity; at most 6 open or pending trades, one per coin across both strategies; summed open risk at most 1.5% of equity; position notional at most 3x equity and total gross at most 4x (this shrinks size, never the stop); drawdown of 15R from the cumulative-R peak halts new entries until `resume` (the strategy notes say to re-evaluate there). All overridable in `tradebot.yaml`.

## Railway worker and the dashboard page
Two services from the same repo (crossboard stays as it is):
1. **tradebot worker** (new service): Settings, set **Config file path** to `deploy/tradebot/railway.json` (start command `python -m cryptp.tradebot run --serve`, health check `/healthz`); root directory stays the repo root. Add a **Volume** mounted at `/data` and set variables `TRADEBOT_STATE_DIR=/data/tradebot`, `TRADEBOT_TOKEN=<a long random string>`. Without the volume the paper log is lost on every redeploy. Generate a domain (or use private networking). The worker serves `/healthz`, `/api/trades` and the live monitor page (below), all read-only; the token is required when set.
2. **crossboard** (existing, screeners only): optionally add `TRADEBOT_URL=https://<worker domain>` and the same `TRADEBOT_TOKEN`; its "Trading monitor" tab (`/trades`) then redirects to the worker's page below. The worker page is the one place for trades, PnL, Brainer, Newscaster, Financer and the risk limits.
Equity and R are simulated, nothing is sent to an exchange in this mode. The worker also writes `paper_ledger.jsonl` (set `CRYPTP_LEDGER=/data/paper_ledger.jsonl`) for the analyst.

## Live monitor page (served by the worker)
Open `https://<worker domain>/?token=<TRADEBOT_TOKEN>` (JSON: `/api/dashboard`). It reads `/data` directly and shows equity, PnL, fees and exposure (Financer, from the paper ledger), open and closed trades, the Newscaster state (BLOCK/CAUTION/CLEAR, next event, headlines), risk limits with live usage bars, the Brainer (orchestrator) decisions from `orchestrator.jsonl`, and the watchlist being scanned. Auto-refreshes every 30 s. Each section degrades on its own (for example "UNKNOWN" if the news feeds are unreachable).

## Hooks for the other agents
- **Orchestrator (PR #12).** Before registering any trade the engine builds a setup dict in the format of `docs/ORCHESTRATOR.md` (`id, strategy: trend_pullback_swing|sweep_reversal_ladder, symbol: "ETH/USDT:USDT", side, entry, stop, targets[], risk_pct, size_usd, mode: "paper", rationale, ts`; the ladder also carries `levels` and `weights`) and passes it to an optional `reviewer(setup) -> setup | None`. Wire it as `Engine(..., reviewer=lambda s: apply_decision(s, orch.review(s, news_ctx)))`: it may only return the setup with a smaller `risk_pct`, or `None` to skip. The risk limits run again on the reduced size. Differences from that doc: `entry` for a swing is the signal candle's close (the real fill is the next open); `id` is stable per setup (`swing:ETH:<4H close>`, `ladder:ETH:<CHoCH time>`).
- **Financial analyst (PR #14).** After every cycle the agent rewrites `paper_ledger.jsonl` (path: `ledger_path` or env `CRYPTP_LEDGER`) with `deposit`, `mark` and `trade` events: `id` = setup id, `stop_px` so R works, `entry_liquidity`/`exit_liquidity`, `intended_*` prices so slippage is measured, and actual simulated fees. It is **rewritten, not appended**, so a trade is never counted twice when it moves from open to closed; the format is otherwise exactly the analyst's.

## Bybit Demo Trading (the current execution venue)
`python -m cryptp.tradebot run --venue bybit-demo` mirrors every paper decision as orders on Bybit Demo Trading (play money, `api-demo.bybit.com`). You provide demo keys created in the Bybit demo account: `BYBIT_DEMO_API_KEY` / `BYBIT_DEMO_API_SECRET` (the same names the `exchange.demo` mode in PR #17 uses; mainnet keys are never read). Each entry carries an exchange-side `stopLoss`; ladder fills re-arm a reduce-only take profit at 3R of the filled average; the agent refuses to start if the exchange object does not point at the demo host, flattens and writes `KILL` if a stop is not visible, and halts on positions it does not manage.
- Signals still come from MEXC candles, the basis of both backtests. Bybit prices differ slightly and coins Bybit does not list are skipped (logged nowhere, no order). A Bybit-candle data source is a possible follow-up.
- Not yet run against a real demo account: first run it for one cycle with `max_order_usd` low and check the first stop on the position in the Bybit demo UI.
- `--venue mexc` (alias `--live`) is the old real-money path below and keeps its four gates.

## Going live on MEXC (off by default; nothing here has touched the real exchange)
Live orders exist in `live.py` but the class cannot be constructed unless **all four** hold: `--venue mexc` (or `--live`) on the command line, `live.enabled: true` in `tradebot.yaml`, env `CRYPTP_LIVE=yes`, env `MEXC_API_KEY` + `MEXC_API_SECRET`. What you need to provide:
1. A MEXC futures API key with **trade permission only** (no withdrawal), IP-whitelisted to wherever this runs.
2. A dedicated small account or sub-account; start `live.max_order_usd` at 10-50 USDT.
3. Run paper for a few weeks first. The notes' rule: stop and re-evaluate if the average is below 0R after 100 trades or drawdown passes 15R.
4. A first live smoke test with one tiny order, watched by you, because `live.py` is **untested against MEXC**: it was only run against a fake exchange. Specifically unverified: that MEXC accepts `stopLossPrice` on swap orders through ccxt, the contract-size conversion, and the isolated-margin call. The code fails closed (flattens and writes `KILL` if a swing entry's stop is not visible, raises on any order error, halts if the exchange holds a position the agent does not know).
5. Decide whether the agent may use the exchange-attached stop alone. Between 15m cycles the agent does not watch prices; the exchange-side stop is the only protection in live mode.

## Limits you should know
- The edge is small and uneven (swing +0.29R over 4 years incl. a losing 2022; ladder ~+0.43R from one year, an upper estimate). Costs here are slightly harsher than the backtests', so expect lower paper numbers.
- Stops/targets are checked on 15m candles, finer than the 4H backtest, so ties are resolved by the stop-first rule at a finer grain.
- Both strategies can hold positions in correlated coins at once; the open-risk cap is what limits that.

## Strategy A instance (separate paper account)
A second, independent copy of the agent that paper-trades only the Trend Pullback Swing (Strategy A), with an aggressive profile. It shares no state with TRADER: its own equity (100 USDT), positions, trades, ledger and dashboard. Settings are in `strategy-a.yaml`; run `python -m cryptp.tradebot run --serve --config strategy-a.yaml`.
- **Hard limits:** at most 25 new entries per UTC day (`risk.max_trades_per_day`) and every position is exactly 5 USDT of notional (`risk.fixed_notional_usd`). The risk per trade then follows from the stop distance and is shown on the dashboard.
- **Aggressive:** looser entry filters (cross within 40 days, pullback within 12 candles and 0.5 ATR, 2-candle breakout, 3R target), 25 open positions, a 40R drawdown halt. These loosened settings are **not backtested**; the +0.27R / 28.5% win rate / 1,483 trades (2022-09 to 2026-10, 25 coins) is the original rule's result.
- **No BRAINER:** `orchestrator_allowed: false` ignores `ORCHESTRATOR_ENABLED`. Paper only: the profile has no live section, and the Railway start command has no `--venue`.
- **Run inside TRADER's server (what we use):** MEXC blocked the egress address of a separately deployed service (HTTP 403 "Access Denied") while TRADER's own address works. Start the main agent with `--also strategy-a.yaml` (or env `TRADEBOT_ALSO=strategy-a.yaml`): it runs as a second, paper-only instance in the same process with its own state directory (a sibling of the main one, `/data/strategy-a`), equity, positions, trades, ledger and dashboard, sharing only downloaded candles and the `KILL` file. Its dashboard is `https://<tradebot domain>/strategy-a/?token=<TRADEBOT_TOKEN>` (JSON: `/strategy-a/api/trades`). A failure in the companion is logged and never stops the main agent.
- **Separate Railway service (alternative, if its address is not blocked):** a new service from this repo, Config file path `deploy/strategy-a/railway.json`, its own Volume at `/data` and variables `TRADEBOT_STATE_DIR=/data/strategy-a`, `TRADEBOT_TOKEN=<random>`. Do not reuse TRADER's volume. Its dashboard is the service's own `/` page.
- **Scorecard:** the dashboard (`scorecard: true`) shows avg R with a 95% range, win rate vs the breakeven for the 3R target, profit factor, drawdown in R, entries per day and the original rule's backtest numbers. Optional env `COMPARE_URL` (+ `COMPARE_TOKEN`, `COMPARE_NAME`) adds the main TRADER's swing statistics beside it.
## Strategy AB (paper instance, feeds TRADER's process)
4H, long and short. Long: a demand zone is the candle of a confirmed 5/5 swing low with a bullish FVG within 3 bars; it is armed when a 4H close breaks above the last swing high before that low
("need to break"); the trade is a limit buy at the zone midpoint (valid 20 bars), stop 0.1 ATR below the zone low, target the nearest earlier swing high at least 2.5R away, 100-bar cap.
Short is the exact mirror (supply zone at a swing high with a bearish FVG, armed by a close below the prior swing low, limit sell at the midpoint, stop above the zone, target the earlier swing low). Longs are sized 2x when the coin's current funding rate is negative; shorts are always 1x (funding did not help them). Once a trade is +1R in favour (checked from the candle after the fill) its stop moves to the entry and the target stays (`ab.breakeven_r`, 0 = off); R is always measured against the original stop. Backtest, in sample: max drawdown ~26R -> ~12R and +0.34R -> +0.40R per trade. Risk per trade is 2% of equity (aggressive), scaled by the last two closed AB trades: 1% after two losses in a row, 3% after two wins (`ab.streak_len`, `risk_after_losses_pct`, `risk_after_wins_pct`; 0 turns a step off), max 10 open positions and 30% open risk. A breakeven stop counts as a loss. Backtest, 25 coins, 1x, no funding rule, in sample: flat 2% +1,932% with a 22.5% drawdown; this reverse rule +1,455% with 21.7%; if the edge is 0.2R per trade worse than the backtest, flat 2% drawdown is about 39%. The streak state is kept in `state.json` (`ab_results`). The rule lives in `cryptp/ab.py` (pure functions; `crossboard/abcore.py` is a vendored copy and a test fails if they differ).
Backtest (25 coins, about one year, fees and slippage included, in sample): 32-35% win rate; longs about +0.34R per trade at the midpoint limit (max drawdown about 9R at 1x, about 20R with the funding rule; negative funding at entry +0.34R vs +0.03R otherwise),
shorts about +0.41R (+0.48R / +0.35R on the two halves, +0.61R in down markets), long and short together +136R at 1x with about 26R drawdown. It was tuned on that data: a paper-trade candidate, not a proven edge. Files in the project folder `rtm-zigzag-snd/` and `strategy-ab/`.

- **Instance:** `strategy-ab.yaml` (swing and ladder off, AB on, own 1,000 USDT account, own state, ledger and dashboard, 0.25% risk per trade or 0.5% for 2x longs, 12 positions, 35R drawdown halt). It scans the whole auto watchlist (top 150 perps by volume), not only the 25 backtested coins.
  Run it in TRADER's process with `TRADEBOT_ALSO=strategy-a.yaml,strategy-ab.yaml` (comma separated). Dashboard: `https://<tradebot domain>/strategy-ab/?token=<TRADEBOT_TOKEN>` (JSON `/strategy-ab/api/trades`).
- **Reporting:** the instance's page has its own risk limits, FINANCER section (ledger in its own state dir), and a **Strategy AB report** table that splits closed trades by side and, for longs, by funding sign at entry (avg R, total R, R after sizing). `ab_trades.csv` in the state directory holds the raw rows; `status.json` carries them under `ab`.
- **Entry timing:** an order is only placed when the arming 4H candle closed within `ab.grace_minutes` (30), so a restart never back-fills old zones. Fills, stops and targets are simulated on 15m candles with the same rules as the other strategies (stop first on a shared candle, limit fills pay no slippage).
- **Crossboard:** the `/ab` tab screens the same watchlist (live limit orders with funding and size, and zones still waiting for the break); no Telegram from the tab (the tradebot sends armed setups and entry fills). Env `AB_TOP`, `AB_MINVOL`.
- **Stop rule:** judge it on its own report after 100 trades; halt and re-evaluate if the average is below 0R or drawdown passes 35R.

- Context check (BTC trend, dominance proxy, stablecoin supply, Fear & Greed vs trade R): correlations are weak (|rho| about 0.1), so no regime filter is applied. See `strategy-a/context-correlation.md` in the project files.

## Telegram
With `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` set, the tradebot (and the Strategy A / AB instances) sends only a **watchlist** message when a setup is armed (resting entry) and an **entry** message on a paper fill. Exits, halts and errors are not sent.

## Velotrade prop-firm challenge (DXtrade API, dry-run by default, unverified)
`python -m cryptp.tradebot run --venue velotrade` mirrors the paper decisions to a Velotrade (DXtrade) challenge account through its REST API (`cryptp/tradebot/velotrade.py`). This is the route for a prop-firm evaluation because Velotrade documents bot access (no fee, no approval, VPS allowed) while Bybit demo is not reachable from the Philippines on desktop. See `prop-firms/prop-firm-shortlist-2026-11-30.md` in the project files for the research and pass-probability simulations.
- **Gates:** `--venue velotrade` plus env `VELOTRADE_USERNAME` and `VELOTRADE_PASSWORD` (the trading account login; there are no API keys). Optional: `VELOTRADE_ACCOUNT` (code like `default:123456`, looked up when empty), `VELOTRADE_SYMBOLS` (`COIN=INSTRUMENT,...`, default `COIN/USD`), `VELOTRADE_QTY_PER_COIN`, `VELOTRADE_QTY_STEP`, `VELOTRADE_BASE_URL`.
- **Dry run first:** unless env `VELOTRADE_SEND_ORDERS=yes`, the broker logs the order payloads it would send and places nothing (it still logs in and reads positions). Run that against a free DXtrade practice account, compare the payloads with what the account accepts, then enable sending on the practice account, and only then on a purchased challenge.
- **Unverified assumptions (fix in one place each, `_order`, `_positions`, `_open_orders`):** quantity units, the `STOP`/`LIMIT` field names (`stopPrice`, `limitPrice`), how a CLOSE order references a position, and the shape of the `/portfolio` and `/orders` responses. Only MARKET orders are documented by Velotrade. Tests use a fake HTTP session.
- **Safety:** same rules as the other live brokers: `live.max_order_usd` caps every order, a swing entry that cannot confirm its stop is flattened and writes `KILL`, ladder fills get a stop only after the fill (on_update), exposure the engine does not manage halts the agent. Login is one request per second at most, trading calls are spaced 0.2 s apart, 429 is retried with backoff.
- **Firm rules to respect:** no HFT, grid or tick scalping (the 4H swing is nowhere near), a trade held at least 60 s every 30 days or the account is deactivated, drawdown limits (Classic 1-Step: 10% target, 7% max, 4% daily, static) are enforced by Velotrade, so set `risk` well inside them: 0.25-0.5% per trade, 3 open positions, `max_open_risk_pct` 1.5, `max_daily_loss_pct` 2. Velotrade prices come from KuCoin, not MEXC, so fills differ from the paper results.

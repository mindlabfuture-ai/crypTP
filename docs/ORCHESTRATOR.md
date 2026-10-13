# Orchestrator agent (Claude Opus)

`cryptp/orchestrator.py` sits between the trading agent (Trend Pullback Swing, Sweep Reversal Ladder) and the news / economic-calendar agent.
For each proposed setup it returns **allow**, **size_down** (multiplier 0.1-0.9) or **skip**, with reasons, and logs everything to `state/orchestrator.jsonl`.
Model: `claude-opus-5-5` (override with `ORCH_MODEL`). Key: `ANTHROPIC_API_KEY` (you supply it; nothing is called without it).

## Safety
- Paper only by default: a setup with `mode != "paper"` is skipped unless `Orchestrator(allow_live=True)`. Live trading stays off.
- The model can only keep or shrink size. Multiplier is clamped to [0, 1]; it cannot change entry/stop/targets.
- Deterministic gates run first, with no model call: news `blackout`, `KILL` file, invalid/unknown setup.
- Any API or parse failure => **skip** (fail closed). The trading agent's own risk gate and KILL switch remain authoritative.
- Headlines/events are passed as untrusted data inside `<data>`; the prompt tells the model not to follow instructions in them.

## Interface (plain dicts, so the agents don't import each other)
Setup (from the trading agent):
`{id, strategy: trend_pullback_swing|sweep_reversal_ladder, symbol, side: long|short, entry, stop, targets[], risk_pct, size_usd, mode: "paper", rationale, ts}`

Context (from the news agent):
`{as_of, events:[{name, ts, impact: high|medium|low, ...}], news:[{headline, ts, source, sentiment, symbols[]}], blackout: bool, blackout_reason, degraded: bool}`

Optional portfolio state: `{open_positions, daily_pnl_pct, recent_r}`.

Result: `Decision{setup_id, action, size_multiplier, reasons[], risk_flags[], confidence, source: model|rule|error}`;
`apply_decision(setup, decision)` returns the setup with `size_usd`/`risk_pct` scaled, or `None` if skipped.

## Use
```
python -m cryptp orchestrate --setups setups.json --context news.json
```
```python
from cryptp.orchestrator import Orchestrator, apply_decision
o = Orchestrator()
for s in trading_agent.propose_setups():
    sized = apply_decision(s, o.review(s, news_agent.get_context(s["symbol"]), trading_agent.context()))
    if sized: trading_agent.execute(sized)   # paper
```

## Smoke test
`python -m cryptp orchestrate --smoke` sends one fake paper setup (with a CPI release 3h away) to the model and prints the verdict.
Exits 0 only if the model answered; exits 1 with the reason (e.g. missing key, bad model id) otherwise. On Railway: `railway run python -m cryptp orchestrate --smoke`
or run it from the service shell. Costs a fraction of a cent.

## Wired into the trading agent
`python -m cryptp.tradebot run --orchestrator` (or env `ORCHESTRATOR_ENABLED=yes`, e.g. on the Railway worker) sets the engine's `reviewer` hook to
`make_reviewer(...)`: after the deterministic risk sizing and before a setup is registered, the fundamentals agent's `get_context(symbol)` and a compact
portfolio state (open positions, daily PnL %, cumulative R and drawdown) go to Opus. `skip` drops the setup; `size_down` lowers `risk_pct`, and the
engine re-runs its own risk gate on the smaller size. Off by default, so nothing calls the API unless you turn it on.
- Fail closed: an API error, missing key or unparseable answer skips that setup (a signal is only seen once, so it is not retried). Existing positions are never touched.
- A news blackout from the fundamentals agent skips without an API call. Setups with `mode != "paper"` are skipped (orchestrator live mode stays off).
- Every decision, with inputs, reasons and token usage, is appended to `<state_dir>/orchestrator.jsonl` (on Railway: the `/data` volume).
- Cost: one Opus call per entry signal, not per cycle.

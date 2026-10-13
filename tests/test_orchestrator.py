import json
from types import SimpleNamespace as NS

from cryptp.orchestrator import Orchestrator, apply_decision, normalize

SETUP = dict(id="s1", strategy="sweep_reversal_ladder", symbol="BTC/USDT:USDT", side="long", entry=100, stop=98, targets=[102, 104],
             risk_pct=0.5, size_usd=300, mode="paper")
CTX = dict(events=[], news=[], blackout=False)


class FakeClient:
    def __init__(self, out=None, exc=None):
        self.out, self.exc, self.calls = out, exc, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return NS(content=[NS(type="tool_use", name="record_decision", input=self.out)], usage=NS(input_tokens=10, output_tokens=5))


def orch(tmp_path, client, **kw):
    return Orchestrator(client=client, log_path=tmp_path / "o.jsonl", kill_file=tmp_path / "KILL", **kw)


def test_model_size_down_clamped_and_logged(tmp_path):
    c = FakeClient({"action": "size_down", "size_multiplier": 5, "reasons": ["CPI tomorrow"]})
    d = orch(tmp_path, c).review(SETUP, CTX)
    assert d.action == "size_down" and d.size_multiplier == 0.9
    assert c.calls[0]["model"] == "claude-opus-5-5"
    assert c.calls[0]["tool_choice"] == {"type": "auto"} and c.calls[0]["tools"][0]["name"] == "record_decision"
    rec = json.loads((tmp_path / "o.jsonl").read_text().splitlines()[0])
    assert rec["decision"]["reasons"] == ["CPI tomorrow"] and rec["usage"]["input_tokens"] == 10


def test_blackout_skips_without_calling_model(tmp_path):
    c = FakeClient({"action": "allow", "size_multiplier": 1, "reasons": []})
    d = orch(tmp_path, c).review(SETUP, dict(CTX, blackout=True, blackout_reason="FOMC 18:00"))
    assert d.action == "skip" and d.source == "rule" and not c.calls


def test_live_setup_and_kill_file_refused(tmp_path):
    c = FakeClient({"action": "allow", "size_multiplier": 1, "reasons": []})
    assert orch(tmp_path, c).review(dict(SETUP, mode="live"), CTX).action == "skip"
    assert orch(tmp_path, c, allow_live=True).review(dict(SETUP, mode="live"), CTX).action == "allow"
    (tmp_path / "KILL").write_text("")
    assert orch(tmp_path, c).review(SETUP, CTX).action == "skip"


def test_api_error_fails_closed(tmp_path):
    d = orch(tmp_path, FakeClient(exc=RuntimeError("boom"))).review(SETUP, CTX)
    assert d.action == "skip" and d.source == "error"


def test_never_increases_size():
    assert normalize({"action": "allow", "size_multiplier": 3}, "x").size_multiplier == 1.0
    assert normalize({"action": "bogus"}, "x").action == "skip"
    out = apply_decision(SETUP, normalize({"action": "size_down", "size_multiplier": 0.5, "reasons": []}, "s1"))
    assert out["size_usd"] == 150 and out["risk_pct"] == 0.25
    assert apply_decision(SETUP, normalize({"action": "skip"}, "s1")) is None


def test_missing_context_and_bad_setup(tmp_path):
    c = FakeClient({"action": "allow", "size_multiplier": 1, "reasons": []})
    o = orch(tmp_path, c)
    o.review(SETUP, None)
    assert '"degraded": true' in c.calls[0]["messages"][0]["content"]
    assert o.review(dict(SETUP, strategy="nope"), CTX).action == "skip"


def test_smoke_fixtures_pass_rule_gate(tmp_path):
    from cryptp.orchestrator import SMOKE_SETUP, smoke_context
    c = FakeClient({"action": "size_down", "size_multiplier": 0.5, "reasons": ["CPI in 3h"]})
    d = orch(tmp_path, c).review(SMOKE_SETUP, smoke_context())
    assert d.source == "model" and c.calls


def test_workspace_header_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_123")
    c = Orchestrator(log_path=tmp_path / "o.jsonl").client
    assert c._custom_headers.get("anthropic-workspace-id") == "wrkspc_123"
    monkeypatch.delenv("ANTHROPIC_WORKSPACE_ID")
    assert "anthropic-workspace-id" not in Orchestrator(log_path=tmp_path / "o.jsonl").client._custom_headers

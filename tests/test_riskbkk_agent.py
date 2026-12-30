"""BMA traffic-risk analyst: a failed model call keeps the good AI report, and the retry comes in 10 minutes."""
import json
import os

import pytest

from backend.agents import riskbkk_agent
from backend.agents.riskbkk_agent import RiskAgent
from backend.core import local_llm

GOOD = {"headline": "ดีจริง", "summary": "", "key_findings": [], "hotspots": [], "time_patterns": "",
        "recommendations": {"police": [], "engineering": [], "public": []}, "data_caveats": []}


def _agent(tmp_path, monkeypatch, replies):
    """replies: a list, each item the report dict the fake model returns, or an exception to raise."""
    monkeypatch.setattr(local_llm.default, "model", "qwen")
    layers = tmp_path / "layers"
    layers.mkdir()
    queue = list(replies)

    def fake_chat(messages, **opts):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return "```json\n" + json.dumps(item, ensure_ascii=False) + "\n```"
    monkeypatch.setattr(local_llm.default, "chat", fake_chat)
    return RiskAgent(str(tmp_path), str(layers))


def test_outage_keeps_the_local_report(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch, [GOOD, RuntimeError("connection refused")])
    good = agent.run(force=True)
    assert good["source"] == "local"
    kept = agent.run(force=True)
    assert kept["source"] == "local" and kept["report"] == GOOD
    assert "connection refused" in agent.status()["error"]
    assert agent.result["generated_at"] == good["generated_at"]


def test_changed_layers_during_outage_give_the_rules_report(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch, [GOOD, RuntimeError("down")])
    agent.run(force=True)
    (tmp_path / "layers" / "risk100.geojson").write_text(json.dumps({"features": []}), encoding="utf-8")
    rep = agent.run()
    assert rep["source"] == "rules" and "down" in rep["error"]


def test_good_run_after_outage_clears_the_error(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch, [GOOD, RuntimeError("down"), GOOD])
    agent.run(force=True)
    agent.run(force=True)
    assert agent.error
    assert agent.run(force=True)["error"] is None


def test_wait_is_ten_minutes_after_an_outage(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch, [GOOD, RuntimeError("down")])
    agent.run(force=True)
    assert agent._wait() > 600              # a good local report waits for the daily timer
    agent.run(force=True)
    assert agent._wait() == 600


def test_wait_is_ten_minutes_when_the_saved_report_is_rules(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch, [RuntimeError("down")])
    agent.run(force=True)
    assert agent.result["source"] == "rules"
    assert agent._wait() == 600


def test_failed_first_run_does_not_kill_the_loop(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch, [])
    calls, sleeps = [], []

    def broken_run(force=False):
        calls.append(force)
        raise RuntimeError("layers unreadable")

    class Stop(Exception):
        pass

    def stop_sleep(seconds):
        sleeps.append(seconds)
        raise Stop()
    agent.run = broken_run
    monkeypatch.setattr(riskbkk_agent.time, "sleep", stop_sleep)
    with pytest.raises(Stop):
        agent._loop()
    assert calls == [False] and sleeps == [600]

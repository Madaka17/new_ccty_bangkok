"""Chat: a dam without a storage figure leaves the percentage out, and a failed context gives the offline answer."""
from types import SimpleNamespace

from backend.agents import chat_context as cc
from backend.agents import chat_service as cs


def test_dam_without_storage_pct_leaves_the_percentage_out():
    text = "\n".join(cc.water_context({"updated_at": 1_790_000_000, "ntw": {"dams": [
        {"name": "ภูมิพล", "storage_pct": None, "inflow": 1.0, "released": 2.0}]}}))
    assert "ภูมิพล เข้า 1.0 ระบาย 2.0" in text and "ภูมิพล %" not in text


def test_failed_context_gives_the_offline_answer(monkeypatch):
    def broken(*a, **k):
        raise KeyError("storage_pct")
    monkeypatch.setattr(cs, "llm", SimpleNamespace(enabled=lambda: True, token_budget=lambda *a, **k: 4000, model="m"))
    monkeypatch.setattr(cs, "build_context", broken)
    monkeypatch.setattr(cs, "rule_based_reply", lambda *a, **k: "ตอบจากข้อมูลสด")
    out = cs.chat(None, [{"role": "user", "content": "น้ำท่วมไหม"}], water=None, extra={})
    assert out == {"reply": "ตอบจากข้อมูลสด", "mode": "offline"}

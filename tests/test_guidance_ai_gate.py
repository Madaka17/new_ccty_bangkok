"""AI tips are shown only for the corridor status they were written for, and only while they are fresh."""
import json
from types import SimpleNamespace

from backend.traffic import guidance_service
from backend.traffic.guidance_service import AI_INTERVAL, GuidanceService


def item(status):
    return {"id": "c1", "name": "Corridor", "status": status, "status_label": "x", "flow": 30, "red_km": 2,
            "hotspots": [], "alternatives": [], "incidents": [], "tone": "red", "priority": 1,
            "action": "template action", "signal": "template signal", "ai": False}


def service(monkeypatch, replies, clock):
    monkeypatch.setattr(GuidanceService, "_gemini", lambda self: None)
    monkeypatch.setattr(guidance_service.local_llm.default, "enabled", lambda: True)
    monkeypatch.setattr(guidance_service.local_llm.default, "chat", lambda *a, **k: replies.pop(0) if replies else "[]")
    monkeypatch.setattr(guidance_service.time, "time", lambda: clock[0])
    return GuidanceService(traffic=SimpleNamespace(summary={}))


AI_TIP = json.dumps([{"id": "c1", "action": "ใช้ถนนนี้ได้", "signal": "เปิดไฟเขียว"}])


def test_ai_tip_applies_while_the_status_is_the_same(monkeypatch):
    svc = service(monkeypatch, [AI_TIP], [1000.0])
    svc.build = lambda: [item("congested")]

    svc.refresh()

    assert svc.items[0]["ai"] is True
    assert svc.items[0]["action"] == "ใช้ถนนนี้ได้"
    assert svc.status()["ai_mode"] == "qwen"


def test_ai_tip_is_not_shown_once_the_status_changes(monkeypatch):
    svc = service(monkeypatch, [AI_TIP], [1000.0])
    svc.build = lambda: [item("congested")]
    svc.refresh()

    svc.build = lambda: [item("free")]
    svc.refresh()

    assert svc.items[0]["ai"] is False
    assert svc.items[0]["action"] == "template action"
    assert svc.status()["ai_mode"] == "template"


def test_ai_tip_expires_after_two_intervals(monkeypatch):
    clock = [1000.0]
    svc = service(monkeypatch, [AI_TIP], clock)
    svc.build = lambda: [item("congested")]
    svc.refresh()

    clock[0] += 2 * AI_INTERVAL + 1   # the next AI call returns nothing, so the old tip is all there is
    svc.refresh()

    assert svc.items[0]["ai"] is False
    assert svc.status()["ai_mode"] == "template"

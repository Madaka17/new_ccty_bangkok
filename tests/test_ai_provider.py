"""Text write-ups (guidance, road risk, flood analyst) use the local Qwen model only, or the Thai template."""
from pathlib import Path
from types import SimpleNamespace

from backend.traffic import guidance_service, road_service
from backend.traffic.guidance_service import GuidanceService
from backend.water import flood_service

ROOT = Path(__file__).resolve().parents[1]
TEXT_SERVICES = [
    ROOT / "backend" / "traffic" / "guidance_service.py",
    ROOT / "backend" / "traffic" / "road_service.py",
    ROOT / "backend" / "water" / "flood_service.py",
]


def test_road_ask_without_qwen_gives_nothing(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(road_service.local_llm.default, "enabled", lambda: False)
    svc = road_service.RoadRisk.__new__(road_service.RoadRisk)

    assert svc._ask("p") == ({}, None)


def test_flood_ask_without_qwen_gives_nothing(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(flood_service.local_llm.default, "enabled", lambda: False)
    svc = flood_service.FloodRoads.__new__(flood_service.FloodRoads)

    assert svc._ask("p") == ({}, None)


def test_guidance_without_qwen_keeps_the_template(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(guidance_service.local_llm.default, "enabled", lambda: False)

    def no_chat(*a, **k):
        raise AssertionError("no model is configured, so nothing may be asked")

    monkeypatch.setattr(guidance_service.local_llm.default, "chat", no_chat)
    item = {"id": "c1", "name": "Corridor", "status": "congested", "status_label": "x", "flow": 30, "red_km": 2,
            "hotspots": [], "alternatives": [], "incidents": [], "tone": "red", "priority": 1,
            "action": "template action", "signal": "template signal", "ai": False}
    svc = GuidanceService(traffic=SimpleNamespace(summary={}))

    svc._ai_refresh([item])

    assert svc._ai_text == {}


def test_no_cloud_sdk_in_the_text_services():
    for path in TEXT_SERVICES:
        text = path.read_text(encoding="utf-8").lower()
        for word in ("genai", "gemini", "anthropic"):
            assert word not in text, f"{path.name} still mentions {word}"

"""Text write-ups (guidance, road risk, flood analyst) use the local Qwen model only, or the Thai template."""
from pathlib import Path
from types import SimpleNamespace

from backend.traffic import guidance_service, road_service
from backend.traffic.guidance_service import GuidanceService
from backend.vision import incident_service
from backend.water import flood_service

ROOT = Path(__file__).resolve().parents[1]
CLOUD_WORDS = ("genai", "gemini", "anthropic")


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

    calls = []
    monkeypatch.setattr(guidance_service.local_llm.default, "chat", lambda *a, **k: calls.append(a) or "[]")
    item = {"id": "c1", "name": "Corridor", "status": "congested", "status_label": "x", "flow": 30, "red_km": 2,
            "hotspots": [], "alternatives": [], "incidents": [], "tone": "red", "priority": 1,
            "action": "template action", "signal": "template signal", "ai": False}
    svc = GuidanceService(traffic=SimpleNamespace(summary={}))

    svc._ai_refresh([item])

    assert calls == []
    assert svc._ai_text == {}


def test_vision_agent_setting_is_ignored(monkeypatch):
    monkeypatch.setenv("VISION_AGENT", "cloud")
    monkeypatch.setattr(incident_service.local_llm.vision, "enabled", lambda: True)

    assert incident_service.IncidentManager._client() == ("qwen", incident_service.local_llm.vision)
    assert not hasattr(incident_service, "VISION_AGENT")


def test_cloud_keys_give_no_provider(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(incident_service.local_llm.vision, "enabled", lambda: False)

    assert incident_service.IncidentManager._client() == (None, None)


def test_no_cloud_ai_left():
    scanned = sorted(p for d in ("backend", "launch", "local/pipeline") for p in (ROOT / d).rglob("*.py"))
    scanned += [ROOT / "server.py", ROOT / "requirements.txt"]
    hits = []
    for path in scanned:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            # The two table schema comments keep the old `source` values (-- local | ... | gemini | claude)
            if any(word in line.lower() for word in CLOUD_WORDS) and "-- local |" not in line:
                hits.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert hits == []

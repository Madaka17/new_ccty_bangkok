"""Vision replies: a reply without a JSON object is ignored quietly (None / no log line), as before the json_object helper."""
from types import SimpleNamespace

import numpy as np
import pytest

from backend.vision import incident_service as inc
from backend.vision import violation_service as vs
from backend.vision.violation_service import ViolationMonitor

CAND = {"kind": "stopped", "stopped_s": 60, "persons_near": 0, "moving_pct": 0, "total": 3}
CROP = np.zeros((20, 20, 3), np.uint8)


def _incident(text):
    m = object.__new__(inc.IncidentManager)
    m.client = SimpleNamespace(look=lambda *a, **k: text)
    return m


def test_incident_reply_without_json_gives_none():
    assert _incident("sorry, no answer")._ask_vision(b"j", "Cam", CAND) is None


def test_incident_reply_with_json_inside_text_is_read():
    text = 'Here: {"kind": "accident", "confidence": 0.9} thanks'
    assert _incident(text)._ask_vision(b"j", "Cam", CAND) == {"kind": "accident", "confidence": 0.9}


def test_incident_broken_json_still_raises():
    with pytest.raises(ValueError):
        _incident("{not json}")._ask_vision(b"j", "Cam", CAND)


def _monitor(tmp_path, monkeypatch, reply):
    monkeypatch.setattr(vs, "FLOW_DIR", str(tmp_path / "flow"))
    monkeypatch.setattr(vs, "EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setattr(vs, "ARCHIVE_DIR", str(tmp_path / "archive"))
    m = ViolationMonitor(str(tmp_path / "v.db"), load_models=False)
    m._ask = lambda jpeg, context: reply
    logs = []
    monkeypatch.setattr(vs, "log", SimpleNamespace(info=lambda *a: None, warning=lambda msg: logs.append(msg)))
    return m, logs


def test_helmet_reply_without_json_is_silent(tmp_path, monkeypatch):
    m, logs = _monitor(tmp_path, monkeypatch, "sorry, no answer")
    m._helmet_verdict("cam", "Cam", 1, b"j", CROP, None)
    assert logs == []
    assert m.recent(hours=24)["items"] == []


def test_helmet_reply_with_json_is_logged(tmp_path, monkeypatch):
    m, logs = _monitor(tmp_path, monkeypatch, '{"riders": 1, "no_helmet": 1, "confidence": 0.9}')
    m._helmet_verdict("cam", "Cam", 1, b"j", CROP, None)
    assert len(m.recent(hours=24)["items"]) == 1


def test_helmet_broken_json_still_warns(tmp_path, monkeypatch):
    m, logs = _monitor(tmp_path, monkeypatch, "{not json}")
    m._helmet_verdict("cam", "Cam", 1, b"j", CROP, None)
    assert len(logs) == 1 and "helmet check failed" in logs[0]

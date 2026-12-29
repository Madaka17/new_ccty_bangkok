"""The flood watch asks its own model (FLOOD_CAM_LLM_*); only a dead connection falls back to the default endpoint."""
import time

import numpy as np
import pytest
import requests

from backend.core import local_llm
from backend.vision import flood_cam_service as fcs


@pytest.fixture
def watch(tmp_path, monkeypatch):
    monkeypatch.setattr(fcs, "STATE_FILE", str(tmp_path / "flood_cams.json"))
    monkeypatch.setattr(fcs, "FRAME_DIR", str(tmp_path / "frames"))
    return fcs.FloodCamWatch([])


def test_ask_uses_the_flood_cam_model(watch, monkeypatch):
    seen = []
    monkeypatch.setattr(fcs.eyes, "chat", lambda *a, **k: seen.append(k) or "{}")
    monkeypatch.setattr(local_llm.default, "chat", lambda *a, **k: pytest.fail("default model used"))
    assert watch._ask(b"jpeg", "prompt", "text", 50) == "{}"
    assert seen[0]["max_tokens"] == 50 and seen[0]["timeout"] == fcs.AGENT_TIMEOUT


def test_connection_error_falls_back_to_the_default_endpoint(watch, monkeypatch):
    monkeypatch.setattr(fcs.eyes, "url", "http://flood-llm.test/v1")
    def down(*a, **k):
        raise requests.ConnectionError("refused")
    monkeypatch.setattr(fcs.eyes, "chat", down)
    monkeypatch.setattr(local_llm.default, "chat", lambda *a, **k: '{"fallback": true}')
    assert watch._ask(b"jpeg", "prompt", "text", 50) == '{"fallback": true}'


def test_read_timeout_does_not_fall_back(watch, monkeypatch):
    monkeypatch.setattr(fcs.eyes, "url", "http://flood-llm.test/v1")
    def slow(*a, **k):
        raise requests.ReadTimeout("slow")
    monkeypatch.setattr(fcs.eyes, "chat", slow)
    monkeypatch.setattr(local_llm.default, "chat", lambda *a, **k: pytest.fail("paid endpoint used"))
    with pytest.raises(requests.ReadTimeout):
        watch._ask(b"jpeg", "prompt", "text", 50)


def test_own_model_call_holds_the_local_turn(watch, monkeypatch):
    monkeypatch.setattr(fcs.eyes, "url", "http://flood-llm.test/v1")
    monkeypatch.setattr(fcs.eyes, "chat", lambda *a, **k: "{}" if local_llm.local_turn.locked() else pytest.fail("not held"))
    assert watch._ask(b"jpeg", "prompt", "text", 50) == "{}"
    assert not local_llm.local_turn.locked()


def test_without_its_own_model_the_flood_watch_never_touches_the_turn(watch, monkeypatch):
    class NoTurn:
        def __enter__(self):
            pytest.fail("took the local turn")

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(local_llm, "local_turn", NoTurn())
    monkeypatch.setattr(fcs.eyes, "url", local_llm.default.url)
    monkeypatch.setattr(fcs.eyes, "chat", lambda *a, **k: "{}")
    assert watch._ask(b"jpeg", "prompt", "text", 50) == "{}"


def test_turn_is_released_when_its_own_model_fails(watch, monkeypatch):
    monkeypatch.setattr(fcs.eyes, "url", "http://flood-llm.test/v1")

    def bad(*a, **k):
        raise ValueError("bad reply")
    monkeypatch.setattr(fcs.eyes, "chat", bad)
    with pytest.raises(ValueError):
        watch._ask(b"jpeg", "prompt", "text", 50)
    assert not local_llm.local_turn.locked()


def test_paid_fallback_runs_without_the_turn(watch, monkeypatch):
    monkeypatch.setattr(fcs.eyes, "url", "http://flood-llm.test/v1")

    def down(*a, **k):
        raise requests.ConnectionError("refused")
    monkeypatch.setattr(fcs.eyes, "chat", down)
    seen = []
    monkeypatch.setattr(local_llm.default, "chat",
                        lambda *a, **k: seen.append(local_llm.local_turn.locked()) or '{"fallback": true}')
    assert watch._ask(b"jpeg", "prompt", "text", 50) == '{"fallback": true}'
    assert seen == [False]

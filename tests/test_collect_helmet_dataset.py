"""local/pipeline/collect_helmet_dataset.make_vision: labels come from the local Qwen vision model only."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "local" / "pipeline")]
import collect_helmet_dataset as collect  # noqa: E402
from backend.core import local_llm  # noqa: E402


def test_make_vision_asks_qwen_with_the_helmet_prompt(monkeypatch):
    monkeypatch.setattr(local_llm.vision, "enabled", lambda: True)
    calls = []
    monkeypatch.setattr(local_llm.vision, "look", lambda *a, **k: calls.append((a, k)) or '{"riders": 1}')

    provider, ask = collect.make_vision()

    assert provider == "qwen"
    assert ask(b"jpeg") == '{"riders": 1}'
    assert calls == [((collect.HELMET_PROMPT, b"jpeg", "Crop of one motorcycle from a Bangkok traffic camera."),
                      {"max_tokens": 200})]


def test_make_vision_exits_naming_the_setting_when_qwen_is_off(monkeypatch):
    monkeypatch.setattr(local_llm.vision, "enabled", lambda: False)

    with pytest.raises(SystemExit, match="VISION_LLM_MODEL"):
        collect.make_vision()

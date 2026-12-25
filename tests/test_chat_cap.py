"""POST /api/chat: only MAX_CHATS at once, so slow answers cannot take every thread the other routes need.

The router is imported with a stub backend.services: the real one loads YOLO and starts camera threads."""
import importlib
import sys
import threading
import types
from unittest.mock import MagicMock

import pytest

ASK = {"messages": [{"role": "user", "content": "รถติดไหม"}]}


@pytest.fixture
def chat(monkeypatch):
    stub = types.ModuleType("backend.services")
    stub.__getattr__ = lambda attr: MagicMock(name=attr)
    monkeypatch.setitem(sys.modules, "backend.services", stub)
    sys.modules.pop("backend.api.chat", None)
    module = importlib.import_module("backend.api.chat")
    monkeypatch.setattr(module, "_chats", threading.BoundedSemaphore(1))
    yield module
    sys.modules.pop("backend.api.chat", None)


def test_a_chat_over_the_cap_is_told_busy_at_once(chat, monkeypatch):
    started, finish = threading.Event(), threading.Event()

    def slow(messages, location):
        started.set()
        finish.wait(5)
        return {"reply": "ok"}

    monkeypatch.setattr(chat, "_answer", slow)
    first = threading.Thread(target=chat.chat_endpoint, args=(ASK,))
    first.start()
    assert started.wait(5)
    assert chat.chat_endpoint(ASK).status_code == 503
    finish.set()
    first.join(5)
    assert chat.chat_endpoint(ASK) == {"reply": "ok"}


def test_a_failed_chat_frees_its_place(chat, monkeypatch):
    monkeypatch.setattr(chat, "_answer", MagicMock(side_effect=RuntimeError("boom")))
    for _ in range(2):
        with pytest.raises(RuntimeError):
            chat.chat_endpoint(ASK)

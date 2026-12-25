"""/ws: open sockets are capped in total and per visitor, and a closed one frees its place."""
import queue

import pytest

from server import ws


@pytest.fixture(autouse=True)
def _limits(monkeypatch):
    monkeypatch.setattr(ws, "_clients", [])
    monkeypatch.setattr(ws, "MAX_CLIENTS", 3)
    monkeypatch.setattr(ws, "MAX_PER_IP", 2)


def test_caps_and_release():
    a, b, c = queue.Queue(), queue.Queue(), queue.Queue()
    assert ws._join(a, "x") and ws._join(b, "x")
    assert not ws._join(queue.Queue(), "x")
    assert ws._join(c, "y")
    assert not ws._join(queue.Queue(), "z")
    ws._leave(a)
    assert ws._join(queue.Queue(), "z")


def test_broadcast_reaches_every_client():
    a, b = queue.Queue(), queue.Queue()
    ws._join(a, "x")
    ws._join(b, "y")
    ws.broadcast({"type": "alert"})
    assert a.get_nowait() == b.get_nowait() == '{"type": "alert"}'

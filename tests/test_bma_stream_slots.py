"""/api/bma/stream/{camid}: open streams are capped in total and per client IP; a slot is freed exactly once when
the response ends, however it ends. Streams never end on their own, so every test closes its own connections.
The router is imported with a stub backend.services: the real one starts scanning the BMA cameras."""
import asyncio
import importlib
import sys
import types

import pytest
from fastapi import FastAPI

from backend.core import access_guard

bma = None   # backend.api.bma, set by the fixture below


@pytest.fixture(scope="module", autouse=True)
def _router():
    global bma
    before = set(sys.modules)
    stub = types.ModuleType("backend.services")
    stub.bma_scanner = types.SimpleNamespace(cameras=[], get_live_snapshot=None)
    stub.SAFE_ID = None   # snapshot route only
    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(sys.modules, "backend.services", stub)
        bma = importlib.import_module("backend.api.bma")
        yield
    for name in set(sys.modules) - before:
        if name.startswith("backend.api."):
            sys.modules.pop(name, None)


def _app():
    app = FastAPI()
    app.include_router(bma.router)
    return app


class _Conn:
    """Drives one request through the ASGI app. disconnect() plays the client leaving."""

    def __init__(self, app, ip, camid="1", headers=(), server=("testserver", 80)):
        self.app = app
        self.scope = {"type": "http", "method": "GET", "path": f"/api/bma/stream/{camid}", "query_string": b"",
                      "headers": list(headers), "client": (ip, 5000), "server": server, "scheme": "http"}
        self.messages = []
        self.started = asyncio.Event()
        self.gone = asyncio.Event()
        self.task = None

    async def _receive(self):
        await self.gone.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message):
        self.messages.append(message)
        if message["type"] == "http.response.start":
            self.started.set()

    async def open(self):
        self.task = asyncio.ensure_future(self.app(self.scope, self._receive, self._send))
        await asyncio.wait_for(self.started.wait(), 5)
        return self

    @property
    def status(self):
        return next(m["status"] for m in self.messages if m["type"] == "http.response.start")

    async def close(self):
        self.gone.set()
        await asyncio.wait_for(self.task, 5)


def _with_slots(monkeypatch, total, per_ip):
    monkeypatch.setattr(bma, "_slots", bma.StreamSlots(total, per_ip))
    monkeypatch.setattr(bma.bma_scanner, "cameras", [{"camid": "1"}])
    monkeypatch.setattr(bma.bma_scanner, "get_live_snapshot", lambda camid, **kw: (b"jpeg", {}))


def _free(total_slots, ip):
    """True when one more stream from ip would get a slot. Takes it and gives it back."""
    release = total_slots.acquire(ip)
    if release is None:
        return False
    release()
    return True


def test_total_cap_answers_503_and_a_closed_viewer_frees_its_place(monkeypatch):
    _with_slots(monkeypatch, 2, 5)

    async def scenario():
        a = await _Conn(_app(), "198.51.100.1").open()
        b = await _Conn(_app(), "198.51.100.2").open()
        third = _Conn(_app(), "198.51.100.3")
        await _run(third)
        assert third.status == 503
        assert third.messages[-1]["body"] == b'{"error":"too many viewers"}'
        await a.close()
        again = await _Conn(_app(), "198.51.100.3").open()
        assert again.status == 200
        await again.close()
        await b.close()

    asyncio.run(scenario())


async def _run(conn):
    conn.task = asyncio.ensure_future(conn.app(conn.scope, conn._receive, conn._send))
    await asyncio.wait_for(conn.task, 5)


def test_per_ip_cap_answers_503_for_the_same_client_only(monkeypatch):
    _with_slots(monkeypatch, 12, 1)

    async def scenario():
        first = await _Conn(_app(), "198.51.100.1").open()
        same = _Conn(_app(), "198.51.100.1")
        await _run(same)
        assert same.status == 503
        other = await _Conn(_app(), "198.51.100.2").open()
        assert other.status == 200
        await other.close()
        await first.close()

    asyncio.run(scenario())


def test_early_disconnect_before_the_first_frame_frees_the_slot(monkeypatch):
    _with_slots(monkeypatch, 1, 1)

    async def scenario():
        viewer = _Conn(_app(), "198.51.100.1")
        viewer.task = asyncio.ensure_future(viewer.app(viewer.scope, viewer._receive, viewer._send))
        await asyncio.sleep(0)
        viewer.gone.set()   # the client leaves before the first frame is sent
        await asyncio.wait_for(viewer.task, 5)
        assert _free(bma._slots, "198.51.100.9")

    asyncio.run(scenario())


def test_slot_released_once_when_the_body_ends_normally():
    calls = []

    async def body():
        yield b"chunk"

    async def receive():
        await asyncio.Event().wait()   # the client stays connected until the body ends

    async def send(message):
        pass

    response = bma._SlotStreamingResponse(lambda: calls.append(1), body(), media_type="text/plain")
    asyncio.run(response({"type": "http", "method": "GET", "path": "/", "headers": []}, receive, send))
    assert calls == [1]


def test_slot_released_once_when_the_response_is_cancelled():
    calls = []

    async def body():
        await asyncio.Event().wait()   # a stream that never ends by itself
        yield b""

    async def receive():
        await asyncio.Event().wait()

    async def send(message):
        pass

    async def scenario():
        response = bma._SlotStreamingResponse(lambda: calls.append(1), body(), media_type="text/plain")
        task = asyncio.ensure_future(response({"type": "http", "method": "GET", "path": "/", "headers": []},
                                              receive, send))
        await asyncio.sleep(0.01)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    assert calls == [1]


def test_stream_slots_release_is_idempotent():
    slots = bma.StreamSlots(1, 1)
    release = slots.acquire("198.51.100.1")
    release()
    release()
    assert _free(slots, "198.51.100.2")
    assert _free(slots, "198.51.100.3")


def test_per_ip_cap_reads_the_cloudflare_visitor_not_the_tunnel_peer(monkeypatch):
    _with_slots(monkeypatch, 12, 1)
    tunnel = access_guard.TUNNEL_ADDR

    def via_tunnel(visitor):
        return _Conn(_app(), tunnel, headers=[(b"cf-connecting-ip", visitor)], server=(tunnel, 8000))

    async def scenario():
        first = await via_tunnel(b"198.51.100.1").open()
        second = await via_tunnel(b"198.51.100.2").open()   # another visitor behind the same tunnel peer
        assert second.status == 200
        same = via_tunnel(b"198.51.100.1")
        await _run(same)
        assert same.status == 503
        await first.close()
        await second.close()

    asyncio.run(scenario())


def test_stream_ends_by_itself_after_the_server_deadline_and_frees_the_slot(monkeypatch):
    _with_slots(monkeypatch, 1, 1)
    monkeypatch.setattr(bma, "STREAM_MAX_SECONDS", 0.2)

    async def scenario():
        viewer = await _Conn(_app(), "198.51.100.1").open()
        await asyncio.wait_for(viewer.task, 5)   # no client disconnect: the deadline ends the stream
        assert viewer.status == 200
        assert viewer.messages[-1]["type"] == "http.response.body" and viewer.messages[-1]["more_body"] is False
        assert _free(bma._slots, "198.51.100.9")

    asyncio.run(scenario())

"""GET /api/ai/stream: a visitor can only switch to a camera the server knows, at that camera's own stream URL.

The router is imported with a stub backend.services: the real one loads YOLO and starts camera threads."""
import asyncio
import importlib
import inspect
import itertools
import sys
import types
from unittest.mock import MagicMock

import pytest
from starlette.requests import Request


def _req(session=None):
    headers = [(b"cookie", f"bkk_s={session}".encode())] if session is not None else []
    return Request({"type": "http", "method": "GET", "path": "/api/ai/stream", "headers": headers,
                    "query_string": b""})


@pytest.fixture
def live(monkeypatch):
    stub = types.ModuleType("backend.services")
    stub.__getattr__ = lambda attr: MagicMock(name=attr)
    detector = MagicMock(name="detector")
    detector.latest_stats = {"camid": "cam-1"}
    stub.detector = detector
    stub.cameras_data = [{"camid": "cam-1", "hls_url": "https://cams.example/1.m3u8"},
                         {"camid": "cam-2", "hls_url": "https://cams.example/2.m3u8"}]
    monkeypatch.setitem(sys.modules, "backend.services", stub)
    sys.modules.pop("backend.api.live_ai", None)
    module = importlib.import_module("backend.api.live_ai")
    monkeypatch.setattr(module.access_guard, "is_trusted", lambda request: False)
    yield module, detector
    module._viewers.clear()
    sys.modules.pop("backend.api.live_ai", None)


def test_unknown_camid_starts_no_stream(live):
    module, detector = live
    asyncio.run(module.video_feed(_req("A"), camid="no-such-cam"))
    detector.start_stream.assert_not_called()


def test_known_camid_switches_to_its_own_url(live):
    module, detector = live
    asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    detector.start_stream.assert_called_once()
    assert detector.start_stream.call_args.args[0] == "https://cams.example/2.m3u8"


def test_video_feed_takes_no_url_parameter(live):
    module, _ = live
    assert "url" not in inspect.signature(module.video_feed).parameters


def test_lone_viewer_switches(live):
    module, detector = live
    asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    detector.start_stream.assert_called_once()


def test_other_session_watching_blocks_switch(live):
    module, detector = live
    module._viewers[1] = "B"                      # another visitor has the stream open
    resp = asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    detector.start_stream.assert_not_called()
    assert resp.media_type.startswith("multipart/x-mixed-replace")   # still served


def test_same_session_watching_still_switches(live):
    module, detector = live
    module._viewers[1] = "A"                      # the visitor's own earlier page is still open
    asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    detector.start_stream.assert_called_once()


def test_trusted_client_switches_past_other_viewers(live, monkeypatch):
    module, detector = live
    module._viewers[1] = "B"
    monkeypatch.setattr(module.access_guard, "is_trusted", lambda request: True)
    asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    detector.start_stream.assert_called_once()


def test_missing_cookie_counts_as_its_own_session(live):
    module, detector = live
    module._viewers[1] = "B"
    asyncio.run(module.video_feed(_req(), camid="cam-2"))
    detector.start_stream.assert_not_called()


def test_mjpeg_sends_each_new_picture_once(live):
    module, detector = live
    current = {"jpeg": b"A"}
    detector.get_latest_frame = lambda: current["jpeg"]
    out = []

    async def consume():
        async for chunk in module.generate_mjpeg_stream():
            out.append(chunk)

    async def run():
        task = asyncio.create_task(consume())
        await asyncio.sleep(0.3)           # A is sent once, then nothing new: no repeat yet
        current["jpeg"] = b"B"
        await asyncio.sleep(0.3)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(run())
    assert len(out) == 2
    assert b"A" in out[0] and b"B" in out[1]


def test_stream_fps_caps_new_pictures(live, monkeypatch):
    module, detector = live
    monkeypatch.setattr(module, "STREAM_FPS", 2.0)
    frames = itertools.count()
    detector.get_latest_frame = lambda: b"frame-%d" % next(frames)   # a new picture on every poll
    out = []

    async def run():
        async def consume():
            async for chunk in module.generate_mjpeg_stream():
                out.append(chunk)

        task = asyncio.create_task(consume())
        await asyncio.sleep(1.0)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(run())
    assert 1 <= len(out) <= 2 + 1        # STREAM_FPS per second, plus one for the window edge


def test_viewer_leaves_the_list_when_stream_closes(live):
    module, detector = live
    detector.get_latest_frame = lambda: b"A"

    async def run():
        gen = module.generate_mjpeg_stream(session="A")
        await gen.__anext__()
        assert list(module._viewers.values()) == ["A"]
        await gen.aclose()

    asyncio.run(run())
    assert module._viewers == {}

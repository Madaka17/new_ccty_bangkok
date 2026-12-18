"""GET /api/ai/stream: a visitor can only switch to a camera the server knows, at that camera's own stream URL.

The router is imported with a stub backend.services: the real one loads YOLO and starts camera threads."""
import asyncio
import importlib
import inspect
import sys
import types
from unittest.mock import MagicMock

import pytest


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
    yield module, detector
    sys.modules.pop("backend.api.live_ai", None)


def test_unknown_camid_starts_no_stream(live):
    module, detector = live
    asyncio.run(module.video_feed(camid="no-such-cam"))
    detector.start_stream.assert_not_called()


def test_known_camid_switches_to_its_own_url(live):
    module, detector = live
    asyncio.run(module.video_feed(camid="cam-2"))
    detector.start_stream.assert_called_once()
    assert detector.start_stream.call_args.args[0] == "https://cams.example/2.m3u8"


def test_video_feed_takes_no_url_parameter(live):
    module, _ = live
    assert "url" not in inspect.signature(module.video_feed).parameters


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

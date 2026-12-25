"""GET /api/ai/stream: every visitor can open the stream of a camera they pick, at that camera's own URL. The shared
main detector is never switched, and an unknown camera opens nothing.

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
    stub.live_streams = MagicMock(name="live_streams")
    stub.live_streams.open.side_effect = lambda cam: MagicMock(name="stream", get_latest_frame=lambda: None)
    stub.live_streams.get.return_value = None
    stub.cameras_data = [{"camid": "cam-1", "hls_url": "https://cams.example/1.m3u8"},
                         {"camid": "cam-2", "hls_url": "https://cams.example/2.m3u8"}]
    monkeypatch.setitem(sys.modules, "backend.services", stub)
    sys.modules.pop("backend.api.live_ai", None)
    module = importlib.import_module("backend.api.live_ai")
    monkeypatch.setattr(module.access_guard, "is_trusted", lambda request: False)
    yield module, detector, stub.live_streams
    sys.modules.pop("backend.api.live_ai", None)


def test_unknown_camid_opens_nothing(live):
    module, detector, streams = live
    resp = asyncio.run(module.video_feed(_req("A"), camid="no-such-cam"))
    assert resp.status_code == 404
    streams.open.assert_not_called()
    detector.start_stream.assert_not_called()


def test_visitor_gets_the_picked_camera_stream_and_main_is_not_switched(live):
    module, detector, streams = live
    resp = asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    streams.open.assert_called_once()
    assert streams.open.call_args.args[0]["hls_url"] == "https://cams.example/2.m3u8"
    detector.start_stream.assert_not_called()
    assert resp.media_type.startswith("multipart/x-mixed-replace")


def test_operator_gets_the_picked_camera_stream_and_main_is_not_switched(live, monkeypatch):
    module, detector, streams = live
    monkeypatch.setattr(module.access_guard, "is_trusted", lambda request: True)
    asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    streams.open.assert_called_once()
    detector.start_stream.assert_not_called()


def test_no_free_stream_is_503(live):
    module, detector, streams = live
    streams.open.side_effect = None
    streams.open.return_value = None
    resp = asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    assert resp.status_code == 503
    detector.start_stream.assert_not_called()


def test_video_feed_takes_no_url_parameter(live):
    module, _, _ = live
    assert "url" not in inspect.signature(module.video_feed).parameters


def test_stats_with_camid_never_opens_a_stream(live):
    module, detector, streams = live
    streams.full.return_value = False
    st = module.get_ai_stats(camid="cam-2")
    streams.open.assert_not_called()
    detector.start_stream.assert_not_called()
    assert st == {"camid": "cam-2", "active": False, "preview": False, "stream_error": "", "open": False, "full": False}


def test_mjpeg_sends_each_new_picture_once(live):
    module, detector, _ = live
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


def test_opening_the_page_marks_a_viewer(live):
    module, detector, _ = live
    asyncio.run(module.video_feed(_req("A")))
    detector.mark_viewer.assert_called_once()


def test_stream_marks_a_viewer_on_every_pass(live):
    module, detector, _ = live
    detector.get_latest_frame = lambda: None
    out = []

    async def run():
        async def consume():
            async for chunk in module.generate_mjpeg_stream():
                out.append(chunk)

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(run())
    assert detector.mark_viewer.call_count >= 2


def test_stream_fps_caps_new_pictures(live, monkeypatch):
    module, detector, _ = live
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


def test_a_viewer_follows_the_camera_when_the_main_detector_takes_it_and_ends_with_it(live):
    module, _, streams = live
    extra = MagicMock(get_latest_frame=lambda: b"extra")
    main = MagicMock(get_latest_frame=lambda: b"main")
    now = {"stream": extra}
    streams.get.side_effect = lambda camid: now["stream"]

    async def run():
        gen = module.generate_mjpeg_stream("cam-2")
        first = await anext(gen)
        now["stream"] = main
        second = await anext(gen)
        now["stream"] = None
        rest = [chunk async for chunk in gen]
        return first, second, rest

    first, second, rest = asyncio.run(run())
    assert b"extra" in first and b"main" in second and rest == []


def _accuracy_post(module, detector, payload):
    detector.get_stats.return_value = {"camid": "cam-1", "title": "Cam 1", "passed_total": 3}
    module.vehicle_log = MagicMock(name="vehicle_log")
    module.vehicle_log.add_accuracy_check.return_value = {"id": 1}
    resp = module.add_ai_accuracy(payload)
    return resp, module.vehicle_log.add_accuracy_check


@pytest.mark.parametrize("payload", [
    {"manual_count": 10**30, "ai_count": 1},
    {"manual_count": 1, "ai_count": 10**30},
    {"manual_count": True, "ai_count": 1},
    {"manual_count": 1, "ai_count": False},
    {"manual_count": 1, "ai_count": 1, "duration_s": {"a": 1}},
    {"manual_count": 1, "ai_count": 1, "camid": 5},
    {"manual_count": 1, "ai_count": 1, "title": ["x"]},
    {"manual_count": 1, "ai_count": 1, "note": {"n": 1}},
])
def test_accuracy_post_rejects_values_sqlite_cannot_take(live, payload):
    module, detector, _ = live
    resp, add = _accuracy_post(module, detector, payload)
    assert getattr(resp, "status_code", 200) == 400
    add.assert_not_called()


def test_accuracy_post_accepts_what_the_page_sends(live):
    module, detector, _ = live
    resp, add = _accuracy_post(module, detector, {"manual_count": "10", "ai_count": 3, "camid": "cam-1",
                                                  "title": "Cam 1", "duration_s": 120, "note": "rain"})
    add.assert_called_once_with("cam-1", "Cam 1", 10, 3, duration_s=120, note="rain")
    assert resp == {"id": 1}


@pytest.mark.parametrize("duration,saved", [(-37, 0), (604800 + 999, 604800), (120, 120)])
def test_accuracy_post_clamps_an_integer_duration(live, duration, saved):
    module, detector, _ = live
    resp, add = _accuracy_post(module, detector, {"manual_count": 1, "ai_count": 1, "duration_s": duration})
    assert add.call_args.kwargs["duration_s"] == saved
    assert resp == {"id": 1}


@pytest.mark.parametrize("field", ["camid", "title", "note"])
def test_accuracy_post_rejects_a_lone_surrogate(live, field):
    module, detector, _ = live
    resp, add = _accuracy_post(module, detector, {"manual_count": 1, "ai_count": 1, field: "\ud800"})
    assert getattr(resp, "status_code", 200) == 400
    add.assert_not_called()


def test_streams_are_capped_per_visitor_and_a_closed_one_frees_its_place(live, monkeypatch):
    module, _, streams = live
    monkeypatch.setattr(module, "_slots", module.StreamSlots(12, 1))
    first = asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    assert first.status_code == 200
    assert asyncio.run(module.video_feed(_req("A"), camid="cam-2")).status_code == 503
    assert asyncio.run(module.video_feed(_req("A"))).status_code == 503      # the main stream counts too
    first._release()
    assert asyncio.run(module.video_feed(_req("A"), camid="cam-2")).status_code == 200


def test_a_camera_that_does_not_open_keeps_no_slot(live, monkeypatch):
    module, _, streams = live
    monkeypatch.setattr(module, "_slots", module.StreamSlots(1, 1))
    streams.open.side_effect = None
    streams.open.return_value = None
    assert asyncio.run(module.video_feed(_req("A"), camid="cam-2")).status_code == 503
    streams.open.side_effect = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        asyncio.run(module.video_feed(_req("A"), camid="cam-2"))
    assert module._slots.acquire("someone") is not None


def test_a_stream_ends_at_the_deadline(live, monkeypatch):
    module, detector, _ = live
    monkeypatch.setattr(module, "STREAM_MAX_SECONDS", 0.1)
    detector.get_latest_frame = lambda: b"A"

    async def run():
        return [chunk async for chunk in module.generate_mjpeg_stream()]

    assert len(asyncio.run(asyncio.wait_for(run(), 5))) == 1

"""One live fetch per BMA camera and view is shared: get_live_snapshot keeps a slot per (camera, annotate)."""
import threading
import time
import types

import pytest

from backend.bma import bma_service
from backend.bma.bma_service import BmaScanner, LIVE_MAX_AGE, LIVE_TTL, count_vehicles, traffic_level


def _stream_request():
    from starlette.requests import Request
    return Request({"type": "http", "method": "GET", "path": "/api/bma/stream/1", "query_string": b"",
                    "headers": [], "client": ("198.51.100.1", 5000)})


class _Session:
    """Counts the fetches. `reply` is what a fetch returns; `gate` holds a fetch until it is set."""

    def __init__(self, reply=b"frame", delay=0.0):
        self.reply = reply
        self.delay = delay
        self.calls = 0
        self.fail = False
        self.gate = None
        self.entered = threading.Event()

    def fetch_snapshot(self, camid, timeout=7.0):
        self.calls += 1
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(5)
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("net down")
        return self.reply


def _scanner(session, tmp_path, monkeypatch):
    monkeypatch.setattr(bma_service, "RAW_DIR", str(tmp_path))
    s = BmaScanner.__new__(BmaScanner)
    s.cameras = [{"camid": "1"}]
    s.session = session
    s.lock = threading.Lock()
    s._live = {}
    s._live_yolo = threading.Lock()
    return s


def _fake_clock(monkeypatch):
    clock = types.SimpleNamespace(now=1000.0)
    monkeypatch.setattr(bma_service, "time", types.SimpleNamespace(monotonic=lambda: clock.now, time=time.time, sleep=time.sleep))
    return clock


def test_five_threads_share_one_fetch(tmp_path, monkeypatch):
    session = _Session(delay=0.2)
    s = _scanner(session, tmp_path, monkeypatch)
    out = []
    threads = [threading.Thread(target=lambda: out.append(s.get_live_snapshot("1", annotate=False))) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert session.calls == 1
    assert len(out) == 5
    assert sum(v == (b"frame", None) for v in out) >= 1
    assert all(v in ((b"frame", None), (None, None)) for v in out)


def test_fetch_again_after_ttl(tmp_path, monkeypatch):
    clock = _fake_clock(monkeypatch)
    session = _Session()
    s = _scanner(session, tmp_path, monkeypatch)
    s.get_live_snapshot("1", annotate=False)
    clock.now += LIVE_TTL - 0.1
    s.get_live_snapshot("1", annotate=False)
    assert session.calls == 1
    clock.now += 0.2
    s.get_live_snapshot("1", annotate=False)
    assert session.calls == 2


def test_busy_refresh_serves_young_old_frame(tmp_path, monkeypatch):
    clock = _fake_clock(monkeypatch)
    session = _Session(reply=b"old")
    s = _scanner(session, tmp_path, monkeypatch)
    s.get_live_snapshot("1", annotate=False)
    clock.now += LIVE_TTL + 1          # stale for LIVE_TTL, still younger than LIVE_MAX_AGE
    session.reply = b"new"
    session.gate = threading.Event()
    session.entered.clear()
    refresh = threading.Thread(target=lambda: s.get_live_snapshot("1", annotate=False))
    refresh.start()
    assert session.entered.wait(5)
    assert s.get_live_snapshot("1", annotate=False) == (b"old", None)
    session.gate.set()
    refresh.join()
    assert session.calls == 2
    assert s.get_live_snapshot("1", annotate=False) == (b"new", None)
    assert session.calls == 2


def test_busy_refresh_returns_none_at_once_when_old_frame_too_old(tmp_path, monkeypatch):
    clock = _fake_clock(monkeypatch)
    session = _Session(reply=b"old")
    s = _scanner(session, tmp_path, monkeypatch)
    s.get_live_snapshot("1", annotate=False)
    clock.now += LIVE_MAX_AGE + 1      # too old to hand out while the refresh runs
    session.reply = b"new"
    session.gate = threading.Event()
    session.entered.clear()
    refresh = threading.Thread(target=lambda: s.get_live_snapshot("1", annotate=False))
    refresh.start()
    assert session.entered.wait(5)
    started = time.monotonic()
    assert s.get_live_snapshot("1", annotate=False) == (None, None)
    assert time.monotonic() - started < 1
    session.gate.set()
    refresh.join()
    assert s.get_live_snapshot("1", annotate=False) == (b"new", None)
    assert session.calls == 2


def test_annotate_slots_do_not_share(tmp_path, monkeypatch):
    session = _Session()
    s = _scanner(session, tmp_path, monkeypatch)
    s.get_live_snapshot("1", annotate=True)
    s.get_live_snapshot("1", annotate=False)
    assert session.calls == 2


def test_failed_fetch_is_kept_for_ttl(tmp_path, monkeypatch):
    clock = _fake_clock(monkeypatch)
    session = _Session(reply=None)
    s = _scanner(session, tmp_path, monkeypatch)
    assert s.get_live_snapshot("1", annotate=False) == (None, None)
    clock.now += 1
    assert s.get_live_snapshot("1", annotate=False) == (None, None)
    assert session.calls == 1
    clock.now += LIVE_TTL
    s.get_live_snapshot("1", annotate=False)
    assert session.calls == 2


def test_fetch_error_leaves_slot_free(tmp_path, monkeypatch):
    session = _Session()
    session.fail = True
    s = _scanner(session, tmp_path, monkeypatch)
    with pytest.raises(RuntimeError):
        s.get_live_snapshot("1", annotate=False)
    session.fail = False
    session.reply = b"ok"
    assert s.get_live_snapshot("1", annotate=False) == (b"ok", None)


def test_unknown_camera_creates_no_slot(tmp_path, monkeypatch):
    session = _Session()
    s = _scanner(session, tmp_path, monkeypatch)
    assert s.get_live_snapshot("999") == (None, None)
    assert s._live == {}
    assert session.calls == 0


def test_live_views_of_different_cameras_run_yolo_one_at_a_time(tmp_path, monkeypatch):
    session = _Session()
    s = _scanner(session, tmp_path, monkeypatch)
    s.cameras = [{"camid": str(n)} for n in range(1, 9)]
    running = []
    peak = []
    guard = threading.Lock()

    def slow_yolo(cam, raw):
        with guard:
            running.append(1)
            peak.append(len(running))
        time.sleep(0.05)
        with guard:
            running.pop()
        return b"jpeg-" + raw, {}

    monkeypatch.setattr(s, "process_image_and_detect", slow_yolo)
    out = {}
    threads = [threading.Thread(target=lambda c=c: out.update({c: s.get_live_snapshot(c, annotate=True)}))
               for c in (str(n) for n in range(1, 9))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert max(peak) == 1
    assert len(out) == 8
    assert all(v == (b"jpeg-frame", {}) for v in out.values())


def test_traffic_level_bands():
    assert [traffic_level(n) for n in (0, 4, 5, 12, 13)] == ["free", "free", "moderate", "moderate", "heavy"]


def test_count_vehicles_keeps_vehicles_only():
    boxes = [(2, 0.912, 1, 2, 3, 4), (0, 0.9, 5, 6, 7, 8), (3, 0.5, 9, 9, 10, 10), (7, 0.333, 0, 0, 20, 20)]
    cars, motos, trucks, dets = count_vehicles(boxes)
    assert (cars, motos, trucks) == (1, 1, 1)
    assert dets == [
        {"class": "cars", "name": "รถยนต์", "conf": 0.91, "box": [1, 2, 3, 4]},
        {"class": "motorcycles", "name": "มอไซ", "conf": 0.5, "box": [9, 9, 10, 10]},
        {"class": "trucks", "name": "บรรทุก/บัส", "conf": 0.33, "box": [0, 0, 20, 20]},
    ]


def test_stream_repeats_cached_frame_when_live_fetch_is_busy(tmp_path, monkeypatch):
    """(None, None) from the shared live snapshot makes the stream repeat the cached first frame, and the fetch runs on bma-live."""
    import asyncio
    import importlib
    import re
    import sys
    from unittest.mock import MagicMock

    seen_threads = []

    class _Scanner:
        cameras = [{"camid": "1"}]

        def get_live_snapshot(self, camid, annotate=True):
            seen_threads.append(threading.current_thread().name)
            return None, None

    stub = types.ModuleType("backend.services")
    stub.bma_scanner = _Scanner()
    stub.SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")
    stub.__getattr__ = lambda attr: MagicMock(name=attr)
    monkeypatch.setitem(sys.modules, "backend.services", stub)
    sys.modules.pop("backend.api.bma", None)
    try:
        bma = importlib.import_module("backend.api.bma")
        monkeypatch.setattr(bma, "DATA_DIR", str(tmp_path))
        cache = tmp_path / "cache" / "bma_snapshots"
        cache.mkdir(parents=True)
        (cache / "1.jpg").write_bytes(b"cached")
        monkeypatch.setattr(bma.stale_stamp, "stamp_file", lambda path: open(path, "rb").read())
        real_sleep = asyncio.sleep

        async def fast_sleep(_seconds):
            await real_sleep(0)
        monkeypatch.setattr(bma.asyncio, "sleep", fast_sleep)

        async def take():
            response = await bma.stream_bma_camera("1", _stream_request(), fps=2.0)
            body = response.body_iterator
            chunks = [await body.__anext__() for _ in range(3)]
            await body.aclose()
            return chunks

        chunks = asyncio.run(take())
    finally:
        sys.modules.pop("backend.api.bma", None)

    assert len(chunks) == 3
    assert all(b"cached" in c for c in chunks)
    assert len(seen_threads) >= 2
    assert all(name.startswith("bma-live") for name in seen_threads)


def test_stream_of_unknown_camera_is_404_before_the_stream(monkeypatch):
    """An unknown camid answers 404 with no stream body, not an empty 200."""
    import asyncio
    import importlib
    import re
    import sys
    from unittest.mock import MagicMock

    class _Scanner:
        cameras = [{"camid": "1"}]

    stub = types.ModuleType("backend.services")
    stub.bma_scanner = _Scanner()
    stub.SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")
    stub.__getattr__ = lambda attr: MagicMock(name=attr)
    monkeypatch.setitem(sys.modules, "backend.services", stub)
    sys.modules.pop("backend.api.bma", None)
    try:
        bma = importlib.import_module("backend.api.bma")
        response = asyncio.run(bma.stream_bma_camera("no-such-cam", _stream_request(), fps=2.0))
    finally:
        sys.modules.pop("backend.api.bma", None)

    assert response.status_code == 404

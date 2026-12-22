"""The live pipeline running for real (threads), with a fake capture and fake models: frames are tracked in order
even when detection finishes out of order, YOLO off keeps the stream open, an unexpected error does not stop
it, and a new stream stops the old pipeline."""
import queue
import threading
import time

import cv2
import numpy as np
import pytest
import torch
from ultralytics.engine.results import Results

from backend.vision import yolo_detector
from backend.vision.live_pipeline import Pipe
from backend.vision.vehicle_tracker import VehicleTracker
from backend.vision.yolo_switch import YoloOff

NAMES = {0: "person", 2: "car"}


class FakeCap:
    """An endless small stream: frame k carries k (mod 250) in its first pixel."""
    reads = 0

    def __init__(self, fps=25.0):
        self.fps = fps
        self.i = 0

    def isOpened(self):
        return True

    def set(self, *_):
        return True

    def release(self):
        pass

    def get(self, prop):
        if prop == cv2.CAP_PROP_FPS:
            return self.fps
        if prop == cv2.CAP_PROP_POS_FRAMES:
            return float(self.i)
        return 0.0

    def read(self):
        self.i += 1
        FakeCap.reads += 1
        frame = np.zeros((90, 160, 3), np.uint8)
        frame[0, 0, 0] = self.i % 250
        return True, frame


class PicModel:
    """A detector that finds nothing. delay(k) seconds per frame k, fail_first errors, yolo_off raises YoloOff."""

    names = NAMES

    def __init__(self, remote=False, delay=None, fail_first=0, yolo_off=False):
        self.remote = remote
        self.delay = delay
        self.fail_first = fail_first
        self.yolo_off = yolo_off

    def __call__(self, source, **kw):
        if self.yolo_off:
            raise YoloOff("YOLO ปิดอยู่")
        if self.fail_first:
            self.fail_first -= 1
            raise RuntimeError("model hiccup")
        if self.delay is not None:
            time.sleep(self.delay(int(source[0, 0, 0])))
        return [Results(source, path="", names=NAMES, boxes=torch.zeros((0, 6)))]


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def make_detector(monkeypatch):
    monkeypatch.setattr(yolo_detector.torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", lambda *a, **k: FakeCap())
    made = []

    def build(model):
        FakeCap.reads = 0
        d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", load_models=False)
        d.model = model
        d.buffer_s = 0.3            # a short buffer so the picture starts within the test
        d.YOLO_OFF_RETRY_S = 0.2
        d.mark_viewer()             # a viewer is watching: the stream runs (idle is tested on its own)
        made.append(d)
        return d

    yield build
    for d in made:
        d.stop_event and d.stop_event.set()


def test_frames_are_tracked_in_order_when_detection_finishes_out_of_order(make_detector, monkeypatch):
    order = []

    class Recording(VehicleTracker):
        def update(self, result, frame, t):
            order.append(t)
            return super().update(result, frame, t)

    monkeypatch.setattr(yolo_detector, "VehicleTracker", Recording)
    # The first frame takes 0.4 s, the next ones 10 ms: the later ones finish first
    model = PicModel(remote=True, delay=lambda k: 0.4 if k == 1 else 0.01)
    d = make_detector(model)
    d.start_stream("https://cams.example/a.m3u8", {"camid": "a"})
    assert wait_for(lambda: len(order) >= 12)
    d.stop_event.set()
    assert order == sorted(order)
    assert len(set(order)) == len(order)


def test_yolo_off_keeps_the_stream_open_and_retries(make_detector):
    model = PicModel(remote=True, yolo_off=True)
    d = make_detector(model)
    d.start_stream("https://cams.example/b.m3u8", {"camid": "b"})
    assert wait_for(lambda: d.get_stats()["stream_error"] == "yolo_off")
    reads = FakeCap.reads
    time.sleep(0.3)
    assert FakeCap.reads > reads            # still reading the camera
    model.yolo_off = False
    assert wait_for(lambda: d.get_stats()["active"])
    assert d.get_stats()["stream_error"] == ""
    d.stop_event.set()


def test_an_unexpected_error_does_not_stop_the_pipeline(make_detector):
    d = make_detector(PicModel(fail_first=2))
    d.start_stream("https://cams.example/c.m3u8", {"camid": "c"})
    assert wait_for(lambda: d.get_stats()["active"], timeout=15)
    d.stop_event.set()


def test_a_new_stream_stops_the_old_pipeline(make_detector):
    d = make_detector(PicModel())
    d.start_stream("https://cams.example/old.m3u8", {"camid": "old"})
    assert wait_for(lambda: d.get_stats()["active"])
    old_thread = d.thread
    old_pipeline = list(d._pipeline_threads)
    d.start_stream("https://cams.example/new.m3u8", {"camid": "new"})
    old_thread.join(5)
    assert not old_thread.is_alive()
    for th in old_pipeline:                 # the old reader and player end too
        th.join(5)
        assert not th.is_alive()
    seen = set()
    for _ in range(20):
        seen.add(d.get_stats()["camid"])
        time.sleep(0.02)
    assert seen <= {"new", ""}              # the old stream never writes the picture or stats again
    assert wait_for(lambda: d.get_stats()["camid"] == "new")
    d.stop_event.set()


def test_a_tracker_error_does_not_freeze_the_picture(make_detector, monkeypatch):
    calls = {"n": 0}

    class Flaky(VehicleTracker):
        def update(self, result, frame, t):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("tracker hiccup")
            return super().update(result, frame, t)

    monkeypatch.setattr(yolo_detector, "VehicleTracker", Flaky)
    d = make_detector(PicModel())
    d.start_stream("https://cams.example/t.m3u8", {"camid": "t"})
    assert wait_for(lambda: d.get_stats()["active"])
    assert calls["n"] >= 2
    d.stop_event.set()


def test_frames_queued_while_yolo_is_off_do_not_reactivate_the_stream(make_detector):
    d = make_detector(PicModel())
    d.buffer_s = 0.0                          # show at once, so only the yolo_off flag keeps it from going live
    pipe = Pipe()
    pipe.yolo_off = True
    pipe.newest_out = 1.0
    out = queue.Queue()
    out.put((b"jpg", {"total": 0}, 1.0, {"cars": 0, "motorcycles": 0, "trucks": 0}))
    stop = threading.Event()
    worker = threading.Thread(target=d._play, args=(out, {"camid": "x"}, stop, pipe), daemon=True)
    worker.start()
    time.sleep(0.3)
    stop.set()
    worker.join(2)
    assert d.get_stats()["active"] is False
    assert d.get_stats()["stream_error"] == ""


class ConcurrentRemote:
    """A remote stand-in that takes 0.1 s per call and counts how many run at once."""
    remote = True
    names = NAMES

    def __init__(self):
        self.now = 0
        self.most = 0
        self.lock = threading.Lock()

    def __call__(self, source, **kw):
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
        time.sleep(0.1)
        with self.lock:
            self.now -= 1
        return [Results(source, path="", names=NAMES, boxes=torch.zeros((0, 6)))]


def test_the_in_flight_limit_follows_the_model_in_use(make_detector):
    d = make_detector(PicModel())            # local model: one frame at a time
    d.start_stream("https://cams.example/w.m3u8", {"camid": "w"})
    assert wait_for(lambda: d.get_stats()["active"])
    remote = ConcurrentRemote()
    d.model = remote                          # the model becomes remote while the stream runs
    assert wait_for(lambda: remote.most >= 2)
    d.stop_event.set()


def test_a_frame_from_before_a_reconnect_does_not_freeze_the_picture(make_detector):
    # A reconnect restarts video time at 0: a frame left from the old connection (9.72) then sits ahead of every
    # new one (newest 3.36), so "video in hand" was negative for ever and the player, queue and reader all stopped.
    d = make_detector(PicModel())
    d.buffer_s = 0.5
    pipe = Pipe()
    out = queue.Queue()
    none = {"cars": 0, "motorcycles": 0, "trucks": 0}
    out.put((b"old", {"total": 0}, 9.72, none))
    new_ts = [round(k * 0.04, 2) for k in range(85)]       # 0.00 .. 3.36
    for t in new_ts:
        out.put((b"new", {"total": 0}, t, none))
    pipe.newest_out = new_ts[-1]
    stop = threading.Event()
    worker = threading.Thread(target=d._play, args=(out, {"camid": "x"}, stop, pipe), daemon=True)
    worker.start()
    time.sleep(1.0)
    stop.set()
    worker.join(2)
    assert d.latest_jpeg == b"new"
    assert pipe.shown is not None and pipe.shown < 3.5


def _run_detect(d, raw, seconds=0.3):
    out, pipe, stop = queue.Queue(), Pipe(), threading.Event()
    worker = threading.Thread(target=d._detect_in_order, args=(raw, out, {"camid": "i"}, stop, pipe), daemon=True)
    worker.start()
    time.sleep(seconds)
    stop.set()
    worker.join(2)
    return out


def test_no_viewer_sends_no_frames_to_yolo(make_detector, monkeypatch):
    d = make_detector(PicModel())
    d.last_viewer = 0.0                      # nobody has watched yet: idle
    calls = []
    monkeypatch.setattr(d, "_detect_one", lambda frame, stop: calls.append(frame))
    raw = queue.Queue()
    for k in range(5):
        raw.put((np.zeros((4, 4, 3), np.uint8), k * 0.04))
    _run_detect(d, raw)
    assert calls == []
    assert raw.empty()                       # still drained, so the reader never blocks


def test_a_viewer_sends_frames_to_yolo(make_detector, monkeypatch):
    d = make_detector(PicModel())
    d.mark_viewer()
    calls = []
    monkeypatch.setattr(d, "_detect_one", lambda frame, stop: calls.append(frame) or None)
    raw = queue.Queue()
    raw.put((np.zeros((4, 4, 3), np.uint8), 0.0))
    _run_detect(d, raw)
    assert len(calls) == 1


def test_the_first_raw_picture_shows_before_any_video_is_played(make_detector):
    d = make_detector(PicModel())
    d.buffer_s = 1000.0          # playback would wait 1000 s of video: only the preview can show now
    d.start_stream("https://cams.example/p.m3u8", {"camid": "p"})
    assert wait_for(lambda: d.get_stats()["preview"])
    assert d.latest_jpeg is not None
    assert d.get_stats()["active"] is False
    d.stop_event.set()


def test_once_playing_the_picture_is_live_not_preview(make_detector):
    d = make_detector(PicModel())
    d.start_stream("https://cams.example/q.m3u8", {"camid": "q"})
    assert wait_for(lambda: d.get_stats()["active"])
    assert d.get_stats()["preview"] is False
    d.stop_event.set()


def test_a_new_stream_clears_the_preview_at_once(make_detector):
    d = make_detector(PicModel())
    d.buffer_s = 1000.0
    d.start_stream("https://cams.example/r1.m3u8", {"camid": "r1"})
    assert wait_for(lambda: d.get_stats()["preview"])
    d.last_viewer = 0.0          # nobody watching: no new preview can appear for the next camera
    d.start_stream("https://cams.example/r2.m3u8", {"camid": "r2"})
    assert d.latest_jpeg is None
    assert d.get_stats()["preview"] is False
    d.stop_event.set()


def test_no_viewer_gets_no_preview(make_detector):
    d = make_detector(PicModel())
    d.last_viewer = 0.0          # nobody has watched yet: idle
    d.start_stream("https://cams.example/s.m3u8", {"camid": "s"})
    assert wait_for(lambda: FakeCap.reads > 5)
    assert d.latest_jpeg is None
    assert d.get_stats()["preview"] is False
    d.stop_event.set()


def test_a_preview_clears_the_offline_mark_of_a_failed_first_open(make_detector):
    d = make_detector(PicModel())
    d.latest_stats["stream_error"] = "offline"
    d._show_preview(np.zeros((90, 160, 3), np.uint8), threading.Event())
    assert d.get_stats()["preview"] is True
    assert d.get_stats()["stream_error"] == ""


class PacedCap(FakeCap):
    """FakeCap that delivers frames at the source rate, as a live camera does."""

    def read(self):
        time.sleep(1.0 / self.fps)
        return super().read()


def test_a_slow_model_goes_live_with_few_detections(make_detector, monkeypatch):
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", lambda *a, **k: PacedCap())
    calls = []

    class Slow(PicModel):
        def __call__(self, source, **kw):
            calls.append(1)
            return super().__call__(source, **kw)

    d = make_detector(Slow(delay=lambda k: 0.3))      # 0.3 s per frame on a CPU
    d.buffer_s = 1.5
    d.start_stream("https://cams.example/slow.m3u8", {"camid": "slow"})
    assert wait_for(lambda: d.get_stats()["active"], timeout=6)
    assert len(calls) < 0.75 * d.buffer_s * d.target_fps     # about 9 frames; a full 10 FPS would need 15
    d.stop_event.set()


def test_set_target_fps_thins_an_open_stream_without_restart(make_detector, monkeypatch):
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", lambda *a, **k: PacedCap())
    seen = []

    class Recording(PicModel):
        def __call__(self, source, **kw):
            seen.append(int(source[0, 0, 0]))
            return super().__call__(source, **kw)

    d = make_detector(Recording())
    d.start_stream("https://cams.example/fps.m3u8", {"camid": "fps"})
    assert wait_for(lambda: len(seen) >= 5)
    d.set_target_fps(5)
    n = len(seen)
    assert wait_for(lambda: len(seen) >= n + 8)       # the picture paces this to real time: 5 FPS, about 1.6 s
    tail = seen[-4:]                                  # past the frames queued before the change
    gaps = [(b - a) % 250 for a, b in zip(tail, tail[1:])]
    assert all(g >= 4 for g in gaps), gaps            # 5 FPS: 5 camera frames apart at 25 FPS, not 2-3
    d.stop_event.set()


def test_the_ai_worker_latency_does_not_thin_the_picture(make_detector, monkeypatch):
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", lambda *a, **k: PacedCap())
    seen = []

    class Remote(PicModel):
        def __call__(self, source, **kw):
            seen.append(int(source[0, 0, 0]))
            return super().__call__(source, **kw)

    d = make_detector(Remote(remote=True, delay=lambda k: 0.7))
    d.buffer_s = 3.0              # frames are also dropped past 2 x buffer: keep that out of this test
    d.start_stream("https://cams.example/remote.m3u8", {"camid": "remote"})
    assert wait_for(lambda: len(seen) >= 20, timeout=10)   # past the frames queued before the first result
    got = sorted(seen)
    assert max(b - a for a, b in zip(got, got[1:])) <= 3, got    # 10 FPS from 25 FPS: 2-3 frames apart
    d.stop_event.set()

"""The live pipeline running for real (threads), with a fake capture and fake models: frames are tracked in order
even when detection finishes out of order, YOLO off keeps the stream open, an unexpected error does not stop
it, and a new stream stops the old pipeline."""
import math
import queue
import threading
import time

import cv2
import numpy as np
import pytest
import torch
from ultralytics.engine.results import Results

from backend.vision import yolo_detector
from backend.vision import live_pipeline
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


def test_with_the_live_worker_down_a_local_main_model_gets_one_frame_at_a_time(make_detector, monkeypatch):
    """Four fallback frames queued on model_lock made the measured latency 4x too long, and the picture as slow."""
    d = make_detector(PicModel(delay=lambda k: 0.05))
    down = PicModel(remote=True, yolo_off=True)
    down.rel_path = "weights/yolo26m.pt"
    d.live_model = down
    pipes = []
    monkeypatch.setattr(yolo_detector, "Pipe", lambda: pipes.append(Pipe()) or pipes[-1])
    d.start_stream("https://cams.example/fb.m3u8", {"camid": "fb"})
    assert wait_for(lambda: d.get_stats()["active"])
    time.sleep(1.0)      # the first frames, sent before any answer, are through
    assert pipes[0].answered_remote is False
    assert 0.05 <= pipes[0].detect_s < 0.12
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


def _detected(d, seconds_read, detected_s, shown_wait=1.5, url=None):
    """Player with buffer_s = 6: detected video 0.0 .. detected_s queued, reader is seconds_read ahead of 0."""
    d.buffer_s = 6.0
    d.current_stream_url = url
    pipe = Pipe()
    out = queue.Queue()
    none = {"cars": 0, "motorcycles": 0, "trucks": 0}
    for k in range(round(detected_s / 0.1) + 1):
        out.put((b"f", {"total": 0}, round(k * 0.1, 2), none))
    pipe.newest_out = round(detected_s, 2)
    pipe.newest_read = seconds_read
    stop = threading.Event()
    worker = threading.Thread(target=d._play, args=(out, {"camid": "d"}, stop, pipe), daemon=True)
    worker.start()
    wait_for(lambda: pipe.shown is not None, timeout=shown_wait)
    stop.set()
    worker.join(2)
    return pipe


def test_the_picture_starts_when_one_second_is_detected_and_buffer_is_read(make_detector):
    d = make_detector(PicModel())
    pipe = _detected(d, seconds_read=6.0, detected_s=1.0)   # 6 s read ahead of 1 s detected
    assert pipe.shown is not None


def test_the_picture_waits_when_only_one_second_was_read(make_detector):
    d = make_detector(PicModel())
    pipe = _detected(d, seconds_read=1.0, detected_s=1.0, shown_wait=0.5)   # only 1 s read: buffer_s not in hand
    assert pipe.shown is None


def test_the_picture_waits_for_one_second_of_detected_video(make_detector):
    d = make_detector(PicModel())
    pipe = _detected(d, seconds_read=6.0, detected_s=0.5, shown_wait=0.5)
    assert pipe.shown is None


def test_a_slow_camera_waits_for_twelve_seconds_read_not_six(make_detector):
    camera1 = "https://camera1.iticfoundation.org/hls/cam.m3u8"
    d = make_detector(PicModel())
    pipe = _detected(d, seconds_read=6.0, detected_s=4.0, shown_wait=0.5, url=camera1)   # 6 s read: not enough
    assert pipe.shown is None
    pipe = _detected(d, seconds_read=12.0, detected_s=4.0, url=camera1)                  # 12 s read: starts
    assert pipe.shown is not None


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


def _marked(k):
    """A frame whose first pixel is k, at video time k * 0.04 s."""
    frame = np.zeros((4, 4, 3), np.uint8)
    frame[0, 0, 0] = k
    return frame, k * 0.04


def _seen(frame):
    return frame, PicModel()(frame)[0], 1.0


def _start_idle_detect(d, raw, monkeypatch, answer=_seen, pipe=None):
    sent = []
    monkeypatch.setattr(d, "_detect_one", lambda frame, stop: sent.append(int(frame[0, 0, 0])) or answer(frame))
    out, pipe, stop = queue.Queue(), pipe or Pipe(), threading.Event()
    worker = threading.Thread(target=d._detect_in_order, args=(raw, out, {"camid": "i"}, stop, pipe), daemon=True)
    worker.start()
    return sent, stop, worker


def test_frames_held_while_idle_go_to_detection_first_oldest_first(make_detector, monkeypatch):
    d = make_detector(PicModel())
    d.buffer_s = 0.5
    d.last_viewer = 0.0                       # idle: the newest frames are held, nothing goes to YOLO
    raw = queue.Queue()
    for k in range(40):                       # 0.00 .. 1.56 s of video while nobody watches
        raw.put(_marked(k))
    sent, stop, worker = _start_idle_detect(d, raw, monkeypatch)
    assert wait_for(raw.empty)
    time.sleep(0.1)
    assert sent == []
    d.mark_viewer()
    for k in range(40, 48):                   # newer frames arrive once the viewer is there
        raw.put(_marked(k))
    assert wait_for(lambda: 47 in sent)
    stop.set()
    worker.join(2)
    held = [k for k in sent if k < 40]
    assert held and sent[:len(held)] == held
    assert sent == sorted(sent) and len(set(sent)) == len(sent)     # held frames first, then the new ones, in video order
    assert sent[len(held):] == list(range(40, 48))
    assert (39 - held[0]) * 0.04 <= d.buffer_s + 0.04 + 1e-9        # no more than buffer_s of video was kept


def test_a_video_restart_while_idle_clears_what_was_held(make_detector, monkeypatch):
    d = make_detector(PicModel())
    d.buffer_s = 0.5
    d.last_viewer = 0.0
    raw = queue.Queue()
    for k in range(10):                       # the old connection: video 5.00 .. 5.36
        frame, _ = _marked(k)
        raw.put((frame, 5.0 + k * 0.04))
    sent, stop, worker = _start_idle_detect(d, raw, monkeypatch)
    assert wait_for(raw.empty)
    time.sleep(0.1)
    for k in range(100, 110):                 # the stream restarted: video from 0.00 again
        raw.put(_marked(k))
    assert wait_for(raw.empty)
    time.sleep(0.1)
    d.mark_viewer()
    assert wait_for(lambda: len(sent) >= 10)
    time.sleep(0.2)
    stop.set()
    worker.join(2)
    assert sent == list(range(100, 110))      # nothing from before the restart


@pytest.mark.parametrize("case", ["no frame for a while", "stuck camera"])
def test_video_held_from_before_an_outage_is_not_played_as_live(make_detector, monkeypatch, case):
    d = make_detector(PicModel())
    d.last_viewer = 0.0
    if case == "no frame for a while":
        monkeypatch.setattr(yolo_detector, "FROZEN_S", 0.2)
    raw, pipe = queue.Queue(), Pipe()
    for k in range(5):
        raw.put(_marked(k))
    sent, stop, worker = _start_idle_detect(d, raw, monkeypatch, pipe=pipe)
    assert wait_for(raw.empty)
    time.sleep(0.4)                           # the camera went away
    pipe.frozen = case == "stuck camera"
    d.mark_viewer()
    time.sleep(0.2)
    raw.put(_marked(9))
    assert wait_for(lambda: sent)
    stop.set()
    worker.join(2)
    assert sent == [9]


def test_held_video_is_dropped_when_yolo_turns_out_to_be_off(make_detector, monkeypatch):
    d = make_detector(PicModel())             # a local model: one frame in flight
    d.last_viewer = 0.0
    raw = queue.Queue()
    for k in range(5):
        raw.put(_marked(k))
    sent, stop, worker = _start_idle_detect(d, raw, monkeypatch, answer=lambda frame: None)
    assert wait_for(raw.empty)
    time.sleep(0.1)
    d.mark_viewer()
    assert wait_for(lambda: sent)
    raw.put(_marked(9))
    assert wait_for(lambda: 9 in sent)
    stop.set()
    worker.join(2)
    assert sent == [0, 9]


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


class BurstCap(FakeCap):
    """An HLS-like camera at 25 fps: the first 0.75 s of video at once, then 0.25 s of video every 0.25 s."""

    def __init__(self, fps=25.0):
        super().__init__(fps)
        self.start = time.monotonic()

    def read(self):
        v = (self.i + 1) / self.fps                  # video time of the frame about to be read
        due = 0.0 if v <= 0.75 else 0.25 * math.ceil((v - 0.75) / 0.25 - 1e-9)
        wait = self.start + due - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        return super().read()


class RecordingPipe(Pipe):
    """A Pipe that keeps every video time the player put on screen (history), and every pipe made."""
    made = []

    def __init__(self):
        self.history = []
        RecordingPipe.made.append(self)
        super().__init__()

    def __setattr__(self, name, value):
        if name == "shown" and value is not None:
            self.history.append(value)
        super().__setattr__(name, value)


def test_a_bursty_camera_shows_no_hole_in_the_video(make_detector, monkeypatch):
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", lambda *a, **k: BurstCap())
    RecordingPipe.made.clear()
    monkeypatch.setattr(yolo_detector, "Pipe", RecordingPipe)
    d = make_detector(PicModel())
    d.buffer_s = 0.3
    d.start_stream("https://cams.example/burst.m3u8", {"camid": "burst"})
    assert wait_for(lambda: RecordingPipe.made and RecordingPipe.made[-1].shown is not None
                    and RecordingPipe.made[-1].shown >= 3.0, timeout=7)
    shown = RecordingPipe.made[-1].history
    gaps = [b - a for a, b in zip(shown, shown[1:])]
    assert len(shown) > 20
    assert max(gaps) <= 0.2 + 1e-6, (max(gaps), shown[:40])   # no hole in the video the viewer sees
    d.stop_event.set()


def test_too_much_delay_jumps_to_the_newest_frame(make_detector, monkeypatch):
    monkeypatch.setattr(yolo_detector, "MAX_DELAY_S", 1.0)
    d = make_detector(PicModel())
    d.buffer_s = 0.3
    pipe = RecordingPipe()
    out = queue.Queue()
    none = {"cars": 0, "motorcycles": 0, "trucks": 0}
    video = [round(k * 0.1, 2) for k in range(101)]           # 0.0 .. 10.0 queued at once: 10 s behind
    for t in video:
        out.put((b"f", {"total": 0}, t, none))
    pipe.newest_out = video[-1]
    stop = threading.Event()
    worker = threading.Thread(target=d._play, args=(out, {"camid": "j"}, stop, pipe), daemon=True)
    worker.start()
    assert wait_for(lambda: pipe.shown is not None and pipe.shown >= 9.9, timeout=5)   # the picture keeps playing
    stop.set()
    worker.join(2)
    assert pipe.history[0] >= 9.4 - 1e-6                      # newest 10.0 minus 2 x buffer_s: nothing older shown
    assert pipe.history == sorted(pipe.history)
    assert d.latest_jpeg == b"f"


class StuckCap(FakeCap):
    """A camera whose source serves the same video from frame 0 on every open, then fails to read.
    tag shifts the picture (a different video); frames=None serves on for ever."""

    def __init__(self, tag=0, frames=None):
        super().__init__()
        self.tag = tag
        self.stop_at = frames

    def read(self):
        if self.stop_at is not None and self.i >= self.stop_at:
            return False, None
        ok, frame = super().read()
        frame[0, 0, 0] = (self.i + self.tag) % 250
        return ok, frame


def test_a_stuck_camera_is_not_shown_as_live(make_detector, monkeypatch):
    monkeypatch.setattr(live_pipeline, "FROZEN_S", 0.5)
    monkeypatch.setattr(yolo_detector, "stream_answers", lambda url: True)
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", lambda *a, **k: StuckCap(frames=20))
    d = make_detector(PicModel())
    d.start_stream("https://cams.example/stuck.m3u8", {"camid": "stuck"})
    assert wait_for(lambda: d.get_stats()["stream_error"] == "offline", timeout=6)
    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        assert d.get_stats()["active"] is False          # the same old frames are never shown as live again
        time.sleep(0.02)
    d.stop_event.set()


def test_a_stuck_camera_recovers_when_new_video_comes(make_detector, monkeypatch):
    monkeypatch.setattr(live_pipeline, "FROZEN_S", 0.5)
    monkeypatch.setattr(yolo_detector, "stream_answers", lambda url: True)
    opens = []

    def open_cam(*a, **k):
        opens.append(1)
        if len(opens) <= 2:
            return StuckCap(frames=20)                   # the stale video, twice
        return StuckCap(tag=100)                         # then the camera is live again
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", open_cam)
    d = make_detector(PicModel())
    d.RETRY_BASE_S = 0.2                                 # the backoff after a stuck source is short here
    d.start_stream("https://cams.example/recover.m3u8", {"camid": "recover"})
    assert wait_for(lambda: d.get_stats()["stream_error"] == "offline", timeout=6)
    assert wait_for(lambda: d.get_stats()["active"], timeout=6)
    assert d.get_stats()["stream_error"] == ""
    d.stop_event.set()


def test_a_healthy_camera_that_reconnects_is_never_marked_offline(make_detector, monkeypatch):
    monkeypatch.setattr(live_pipeline, "FROZEN_S", 0.5)
    monkeypatch.setattr(yolo_detector, "stream_answers", lambda url: True)
    opens = []

    def open_cam(*a, **k):
        opens.append(1)
        if len(opens) == 1:
            return StuckCap(tag=0, frames=40)            # first connection: some video, then it drops
        return StuckCap(tag=100)                         # reconnect: new video
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", open_cam)
    d = make_detector(PicModel())
    d.RETRY_BASE_S = 0.2
    d.start_stream("https://cams.example/healthy.m3u8", {"camid": "healthy"})
    assert wait_for(lambda: d.get_stats()["active"], timeout=6)
    seen = []

    def reconnected_and_live():
        seen.append(d.get_stats()["stream_error"])        # sampled while the reconnect happens
        return len(opens) >= 2 and d.get_stats()["active"]
    assert wait_for(reconnected_and_live, timeout=8)
    assert "offline" not in seen
    d.stop_event.set()


def test_frames_queued_while_the_camera_is_stuck_do_not_reactivate_it(make_detector):
    d = make_detector(PicModel())
    d.buffer_s = 0.0                          # show at once, so only the frozen flag keeps it from going live
    pipe = Pipe()
    pipe.frozen = True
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


def test_a_worker_slower_than_the_camera_does_not_fall_further_and_further_behind(make_detector, monkeypatch):
    """The camera makes 25 frames a second whether they are read or not; the reader must stay near the newest one."""
    monkeypatch.setattr(yolo_detector, "MAX_DELAY_S", 1.0)
    caps = []

    class LiveCap(FakeCap):
        def __init__(self):
            super().__init__()
            self.start = time.monotonic()
            caps.append(self)

        def read(self):
            wait = self.start + (self.i + 1) / self.fps - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            return super().read()

    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", lambda *a, **k: LiveCap())
    d = make_detector(PicModel(remote=True, delay=lambda k: 1.0))      # 4 a second at best, 10 wanted
    d.start_stream("https://cams.example/a.m3u8", {"camid": "a"})
    end, worst = time.monotonic() + 7, 0.0
    while time.monotonic() < end:
        d.mark_viewer()
        if caps and time.monotonic() > end - 3:
            worst = max(worst, time.monotonic() - caps[0].start - caps[0].i / caps[0].fps)
        time.sleep(0.05)
    assert worst < 2.0
    assert d.get_stats()["active"]


def test_vehicles_of_frames_dropped_at_a_reconnect_still_count(make_detector):
    d = make_detector(PicModel())
    d.latest_stats["passed_total"] = d.latest_stats["passed_cars"] = 0
    pipe, out, stop = yolo_detector.Pipe(), yolo_detector.queue.Queue(), threading.Event()
    out.put((b"old", {}, 50.0, {"cars": 2}))
    pipe.newest_out = 1.0                      # the stream restarted: this frame is from before it
    t = threading.Thread(target=d._play, args=(out, {"camid": "a"}, stop, pipe), daemon=True)
    t.start()
    try:
        assert wait_for(lambda: d.latest_stats["passed_total"] == 2, timeout=2)
    finally:
        stop.set()
        t.join()


class FlakyCap(FakeCap):
    """Its read fails at the given frame numbers of this open."""

    def __init__(self, fail_at=()):
        super().__init__()
        self.fail_at = fail_at

    def read(self):
        if self.i in self.fail_at:
            self.i += 1
            return False, None
        return super().read()


def test_a_read_that_fails_right_after_open_marks_the_camera_offline(make_detector, monkeypatch):
    monkeypatch.setattr(yolo_detector, "stream_answers", lambda url: True)
    opens = []

    def open_cam(*a, **k):
        opens.append(1)
        return FlakyCap(fail_at={0} if len(opens) == 1 else ())   # the first open never gives a frame
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", open_cam)
    d = make_detector(PicModel())
    d.RETRY_BASE_S = 0.2
    d.start_stream("https://cams.example/dead-open.m3u8", {"camid": "dead"})
    assert wait_for(lambda: d.get_stats()["stream_error"] == "offline", timeout=1.5)
    assert wait_for(lambda: d.get_stats()["active"], timeout=6)
    d.stop_event.set()


def test_a_read_that_fails_after_good_frames_reconnects_without_offline(make_detector, monkeypatch):
    monkeypatch.setattr(yolo_detector, "stream_answers", lambda url: True)
    opens = []

    def open_cam(*a, **k):
        opens.append(1)
        return FlakyCap(fail_at={5} if len(opens) == 1 else ())   # good frames first, then a drop
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", open_cam)
    d = make_detector(PicModel())
    d.RETRY_BASE_S = 0.2
    d.start_stream("https://cams.example/drop.m3u8", {"camid": "drop"})
    seen = []

    def reconnected_and_live():
        seen.append(d.get_stats()["stream_error"])
        return len(opens) >= 2 and d.get_stats()["active"]
    assert wait_for(reconnected_and_live, timeout=8)
    assert "offline" not in seen
    d.stop_event.set()


class CarModel(PicModel):
    """One car, standing still, in every frame: ByteTrack gives it a track id from 1 after each new tracker."""

    def __call__(self, source, **kw):
        return [Results(source, path="", names=NAMES, boxes=torch.tensor([[10.0, 10.0, 50.0, 50.0, 0.9, 2.0]]))]


class _Done:
    def __init__(self, value):
        self.value = value

    def result(self):
        return self.value


@pytest.fixture
def violations(tmp_path, monkeypatch):
    from backend.vision import violation_service as vs
    monkeypatch.setattr(vs, "FLOW_DIR", str(tmp_path / "flow"))
    monkeypatch.setattr(vs, "EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setattr(vs, "ARCHIVE_DIR", str(tmp_path / "archive"))
    return vs.ViolationMonitor(str(tmp_path / "v.db"), load_models=False)


CAM = {"camid": "cam", "short_title": "Cam"}


def _seed_wrong_way(monitor):
    """Track 1 was a wrong-way car before the restart: its state and flag are still in the monitor."""
    monitor._tracks["cam"][1] = {"cls": 2, "prev": (600.0, 30.0, 30.0), "against_s": 9.0, "against_d": 9.0,
                                 "against_n": 9, "frames": 9, "helmet_done": True, "kind": "wrong_way", "t": 600.0}
    monitor.flagged["cam"] = {1: "wrong_way"}


def _publish(d, tracker, t, stop, out, pipe, done=None):
    frame = np.zeros((720, 1280, 3), np.uint8)
    if done is None:
        done = d._detect_one(frame, stop)
    return d._publish_in_order(_Done(done), t, tracker, CAM, stop, out, pipe)


def _assert_new_car_not_flagged(monitor):
    assert dict(monitor.flagged.get("cam", {})) == {}
    assert monitor._tracks["cam"].get(1, {}).get("kind") is None


def test_a_video_clock_restart_forgets_the_violation_state_of_the_old_tracks(make_detector, violations):
    d = make_detector(CarModel())
    d.violations = violations
    stop, out, pipe = threading.Event(), queue.Queue(), Pipe()
    tracker = VehicleTracker()
    tracker = _publish(d, tracker, 600.0, stop, out, pipe)
    assert set(tracker._tracks) == {1}
    _seed_wrong_way(violations)
    # the stream was reopened: its video clock starts again at 1 s
    tracker = _publish(d, tracker, 1.0, stop, out, pipe)
    tracker = _publish(d, tracker, 1.25, stop, out, pipe)
    _assert_new_car_not_flagged(violations)


def test_an_idle_gap_forgets_the_violation_state_of_the_old_tracks(make_detector, violations):
    d = make_detector(CarModel())
    d.violations = violations
    d.last_viewer = 0.0                       # nobody watches yet: the frames are held, not detected
    stop, out, pipe = threading.Event(), queue.Queue(), Pipe()
    raw = queue.Queue()
    frame = np.zeros((720, 1280, 3), np.uint8)
    raw.put((frame, 600.0))
    raw.put((frame, 600.25))
    _seed_wrong_way(violations)
    worker = threading.Thread(target=d._detect_in_order, args=(raw, out, CAM, stop, pipe), daemon=True)
    worker.start()
    assert wait_for(lambda: raw.empty())
    time.sleep(0.2)                           # the last held frame is taken
    d.mark_viewer()                           # a viewer comes back: the detector starts again with a new tracker
    raw.put((frame, 1.0))
    raw.put((frame, 1.25))
    assert wait_for(lambda: out.qsize() == 2, timeout=8)
    stop.set()
    worker.join(5)
    _assert_new_car_not_flagged(violations)


def test_a_yolo_off_pause_forgets_the_violation_state_of_the_old_tracks(make_detector, violations):
    d = make_detector(CarModel())
    d.violations = violations
    stop, out, pipe = threading.Event(), queue.Queue(), Pipe()
    tracker = VehicleTracker()
    tracker = _publish(d, tracker, 600.0, stop, out, pipe)
    _seed_wrong_way(violations)
    tracker = _publish(d, tracker, 600.25, stop, out, pipe, done=None)   # YOLO off: a new tracker comes back
    tracker = _publish(d, tracker, 1.0, stop, out, pipe)
    tracker = _publish(d, tracker, 1.25, stop, out, pipe)
    _assert_new_car_not_flagged(violations)

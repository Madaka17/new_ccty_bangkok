"""CountManager._loop: a camera that reopens with the same old video is not counted again. Fake capture and tracker,
fake wait and clock: no network, no real sleeps."""
import threading

import numpy as np

from backend.vision import count_workers
from backend.vision.count_workers import CountManager
from backend.vision.live_pipeline import FrozenCheck

FRAME = np.zeros((4, 4, 3), np.uint8)
clock = [0.0]        # fake time.monotonic() for FrozenCheck, advanced by every wait


class ClockedFrozen(FrozenCheck):
    def stuck(self, frame, now=None):
        return super().stuck(frame, now=clock[0])


class FastStop(threading.Event):
    def wait(self, timeout=None):
        clock[0] += timeout or 0.0
        return self.is_set()


class FakeTracker:
    """Reports one car on every frame it is given, so every frame that reaches the tracker is counted."""
    def update(self, result, frame, frame_t):
        return None, {'total': 0, 'moving_pct': 100, 'level': 'free'}, {'car': 1}


class FakeCap:
    opens = 0
    stop = None

    def __init__(self, url, *args):
        FakeCap.opens += 1
        self.reads = 0
        if FakeCap.opens == 3:          # the feed is still stuck after the reopen: end the test
            FakeCap.stop.set()
        self._open = FakeCap.opens != 3

    def isOpened(self):
        return self._open

    def read(self):
        self.reads += 1
        return (self.reads <= 40), FRAME.copy()   # 40 frames, then the read fails and the camera is reopened

    def get(self, prop):
        return 0

    def grab(self):
        return True

    def release(self):
        pass


class FakeLog:
    def __init__(self):
        self.added = []      # the capture open (1, 2, 3) each count was logged under

    def add(self, camid, title, **counts):
        self.added.append(FakeCap.opens)


class FakeDetector:
    is_running = False
    live_streams = None
    incidents = None

    def infer(self, frame):
        return None


def test_a_reopened_camera_with_the_same_old_video_is_not_counted_again(monkeypatch, tmp_path):
    clock[0] = 0.0
    FakeCap.opens = 0
    FakeCap.stop = FastStop()
    monkeypatch.setattr(count_workers.cv2, 'VideoCapture', FakeCap)
    monkeypatch.setattr(count_workers, 'VehicleTracker', FakeTracker)
    monkeypatch.setattr(count_workers, 'FrozenCheck', ClockedFrozen)
    vlog = FakeLog()
    manager = CountManager(FakeDetector(), vlog, str(tmp_path / 'count.json'))
    status = {'camid': 'c1', 'title': 'T', 'active': False, 'error': ''}
    manager._loop({'camid': 'c1', 'hls_url': 'http://example.invalid/x.m3u8', 'short_title': 'T'},
                  FakeCap.stop, status)
    assert FakeCap.opens == 3
    assert vlog.added and set(vlog.added) == {1}    # counted on the first open only: the stuck reopens add nothing


class DeadOpenCap:
    """Every open answers, but no read ever gives a frame."""
    opens = 0
    stop = None

    def __init__(self, url, *args):
        DeadOpenCap.opens += 1
        if DeadOpenCap.opens == 4:
            DeadOpenCap.stop.set()

    def isOpened(self):
        return True

    def read(self):
        return False, None

    def get(self, prop):
        return 0

    def release(self):
        pass


class RecordingStop(threading.Event):
    waits = []

    def wait(self, timeout=None):
        RecordingStop.waits.append(timeout)
        return self.is_set()


def test_a_camera_that_opens_without_a_frame_waits_longer_each_time(monkeypatch, tmp_path):
    DeadOpenCap.opens = 0
    RecordingStop.waits = []
    DeadOpenCap.stop = RecordingStop()
    monkeypatch.setattr(count_workers.cv2, 'VideoCapture', DeadOpenCap)
    monkeypatch.setattr(count_workers, 'VehicleTracker', FakeTracker)
    manager = CountManager(FakeDetector(), FakeLog(), str(tmp_path / 'count.json'))
    status = {'camid': 'c1', 'title': 'T', 'active': False, 'error': ''}
    manager._loop({'camid': 'c1', 'hls_url': 'http://example.invalid/x.m3u8', 'short_title': 'T'},
                  DeadOpenCap.stop, status)
    waits = RecordingStop.waits[:3]
    assert len(waits) == 3 and waits[0] < waits[1] < waits[2]     # the backoff grows like _read_stream's
    assert max(RecordingStop.waits) <= 30

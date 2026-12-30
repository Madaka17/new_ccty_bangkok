"""A learned direction map unlearns: after RELEARN_VEHICLES vehicles against it in one cell the whole camera is
forgotten (the camera was turned). A parked car, or one wrong-way car over many frames in one cell, counts once."""
import queue
import threading
from types import SimpleNamespace

import numpy as np

from backend.core.hourly_budget import HourlyBudget
from backend.vision import violation_service as vs
from backend.vision import wrongway_service as ww

X, Y, W, H = 5, 5, 100, 100          # one 100x100 frame: all of it is cell (0, 0)


def _heading_field(monkeypatch, tmp_path, agree_votes=50):
    monkeypatch.setattr(ww, "FIELD_DIR", str(tmp_path / "heading"))
    fl = ww.HeadingField("cam")
    fl.votes[0, 0, 0] = agree_votes            # cell (0, 0) learned: every vehicle goes toward the camera
    return fl


def _flow_field(monkeypatch, tmp_path, count=vs.FLOW_MIN_COUNT):
    monkeypatch.setattr(vs, "FLOW_DIR", str(tmp_path / "flow"))
    fl = vs.FlowField("cam")
    fl.sum[0, 0] = (count, 0.0)                # cell (0, 0) learned: motion along +x
    fl.count[0, 0] = count
    return fl


# ---- HeadingField

def test_heading_ten_against_vehicles_forget_the_field(monkeypatch, tmp_path):
    fl = _heading_field(monkeypatch, tmp_path)
    assert fl.known(X, Y, W, H) == 0
    results = [fl.vote(X, Y, W, H, agrees=False) for _ in range(10)]
    assert results == [False] * 9 + [True]
    assert fl.known(X, Y, W, H) is None
    assert fl.votes.sum() == 0 and fl.dirty


def test_heading_nine_against_with_nine_agreeing_keep_the_field(monkeypatch, tmp_path):
    fl = _heading_field(monkeypatch, tmp_path)
    for _ in range(9):
        assert fl.vote(X, Y, W, H, agrees=False) is False
        assert fl.vote(X, Y, W, H, agrees=True) is False
    assert fl.known(X, Y, W, H) == 0


def _patrol(monkeypatch, tmp_path, fl, dets):
    """A patrol on camera "cam" with the field fl; dets(i) -> the detections of pass i. Returns run(passes)."""
    monkeypatch.setattr(ww, "write_jpeg", lambda *a, **k: None)
    clock = {"t": 1000.0}
    monkeypatch.setattr(ww, "time", SimpleNamespace(time=lambda: clock["t"]))
    p = ww.WrongWayPatrol.__new__(ww.WrongWayPatrol)
    p.vision, p.scanner, p.lock = None, None, threading.Lock()
    p.fields, p._last_visit, p._last_frame, p._last_boxes, p._last_classify = {"cam": fl}, {}, {}, {}, {}
    p._budget, p._queue, p.last_check, p.agent_error, p.frames_seen = HourlyBudget(ww.MAX_PER_HOUR), queue.Queue(), 0, None, 0
    p.det, p.det_names, p.cls, p._det_lock = None, {}, object(), threading.Lock()
    p._insert = lambda row: None
    p._evidence = lambda frame, box, expected: (frame, frame, frame)

    def run(passes):
        for i in range(passes):
            p._classify_headings = lambda frame, boxes, i=i: dets(i)
            p.observe({"camid": "cam"}, np.zeros((360, 640, 3), np.uint8), None, force=True)
            clock["t"] += 1
    return run


PARKED = ("car", 1, 0.95, 100, 100, 160, 180)      # away from the learned 'toward', in cell (4, 2)


def test_heading_parked_car_votes_once_also_when_a_pass_misses_it(monkeypatch, tmp_path):
    fl = _heading_field(monkeypatch, tmp_path)
    fl.votes[4, 2, 0] = 50
    _patrol(monkeypatch, tmp_path, fl, lambda i: [] if i % 2 else [PARKED])(30)
    assert fl.known(130, 180, 640, 360) == 0
    assert fl.against[4, 2] == 1


def test_heading_different_cars_against_forget_the_field(monkeypatch, tmp_path):
    fl = _heading_field(monkeypatch, tmp_path)
    fl.votes[4, 2, 0] = 50
    boxes = [("car", 1, 0.95, 110, 100, 150, 162), ("car", 1, 0.95, 110, 175, 150, 198)]
    seen = lambda i: [boxes[i // 4 % 2]] if i % 4 == 0 else []      # noqa: E731 - another car after three empty passes
    _patrol(monkeypatch, tmp_path, fl, seen)(40)
    assert fl.known(130, 180, 640, 360) is None


def test_heading_car_reaching_into_its_own_lane_does_not_vote(monkeypatch, tmp_path):
    fl = _heading_field(monkeypatch, tmp_path)
    fl.votes[4, 2, 0] = 50        # toward
    fl.votes[4, 3, 1] = 50        # the next cell is the away lane
    boxes = [("car", 1, 0.95, 120, 100, 180, 162), ("car", 1, 0.95, 120, 175, 180, 198)]
    _patrol(monkeypatch, tmp_path, fl, lambda i: [boxes[i % 2]])(30)
    assert fl.against.sum() == 0 and fl.known(130, 180, 640, 360) == 0


# ---- FlowField

def test_flow_ten_against_vehicles_forget_the_flow(monkeypatch, tmp_path):
    fl = _flow_field(monkeypatch, tmp_path)
    assert fl.direction(X, Y, W, H) == (1.0, 0.0)
    results = [fl.vote(X, Y, W, H, agrees=False) for _ in range(10)]
    assert results == [False] * 9 + [True]
    assert fl.direction(X, Y, W, H) is None
    assert fl.sum.sum() == 0 and fl.count.sum() == 0 and fl.against.sum() == 0


def test_flow_nine_against_with_nine_agreeing_keep_the_flow(monkeypatch, tmp_path):
    fl = _flow_field(monkeypatch, tmp_path)
    for _ in range(9):
        assert fl.vote(X, Y, W, H, agrees=False) is False
        assert fl.vote(X, Y, W, H, agrees=True) is False
    assert fl.direction(X, Y, W, H) == (1.0, 0.0)


# ---- ViolationMonitor.observe

class _Tracker:
    MOVING_SPEED = 0.3

    def __init__(self):
        self._tracks = {7: {"speed": 1.0}}
        self.riders, self.persons = set(), []


def _monitor(monkeypatch, tmp_path):
    monkeypatch.setattr(vs, "EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setattr(vs, "ARCHIVE_DIR", str(tmp_path / "archive"))
    return vs.ViolationMonitor(str(tmp_path / "v.db"), load_models=False)


def test_wrong_way_vehicle_votes_once_per_cell_and_is_still_logged(monkeypatch, tmp_path):
    m = _monitor(monkeypatch, tmp_path)
    m.flows["cam"] = _flow_field(monkeypatch, tmp_path)
    frame = np.zeros((900, 1200, 3), np.uint8)
    tracker = _Tracker()
    for i in range(21):   # 20 frames at 3 px a step, 0.1 s apart, all inside cell (0, 0), against the +x flow
        cx = 90 - 3 * i
        m.observe("cam", "Cam", tracker, frame, [(2, 0.9, cx - 10, 50, cx + 10, 70, 7)], 10.0 + 0.1 * i)
    assert m.flows["cam"].against[0, 0] == 1
    assert len(m.recent(hours=24)["items"]) == 1


def test_wrong_way_vehicle_shaking_on_a_cell_border_does_not_forget_the_flow(monkeypatch, tmp_path):
    m = _monitor(monkeypatch, tmp_path)
    flow = m.flows["cam"] = _flow_field(monkeypatch, tmp_path)
    flow.sum[1, 0], flow.count[1, 0] = (vs.FLOW_MIN_COUNT, 0.0), vs.FLOW_MIN_COUNT
    frame = np.zeros((900, 1200, 3), np.uint8)
    for i in range(30):   # the centre swings between y 99 and 101: cells (0, 0) and (1, 0)
        cx, cy = 98 - 3 * i, 99 + 2 * (i % 2)
        m.observe("cam", "Cam", _Tracker(), frame, [(2, 0.9, cx - 10, cy - 10, cx + 10, cy + 10, 7)], 10.0 + 0.1 * i)
    assert flow.against[0, 0] == 1 and flow.against[1, 0] == 1
    assert len(m.recent(hours=24)["items"]) == 1

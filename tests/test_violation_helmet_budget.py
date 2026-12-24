"""The helmet check's hourly cap is a shared HourlyBudget, so it is safe across worker threads."""
from types import SimpleNamespace

from backend.core.hourly_budget import HourlyBudget
from backend.vision.violation_service import HELMET_MAX_PER_HOUR, ViolationMonitor


def _monitor_with_api_only():
    # Only the attributes _helmet_budget_ok reads: no threads, no models, no database.
    m = object.__new__(ViolationMonitor)
    m.helmet_cls = None
    m.vision = SimpleNamespace(client=object())   # an API client makes helmet checks "enabled"
    m._helmet_last = {}
    m._helmet_budget = HourlyBudget(HELMET_MAX_PER_HOUR)
    return m


def test_helmet_budget_stops_after_max_per_hour():
    m = _monitor_with_api_only()
    now = 1_000_000.0
    assert m._helmet_budget_ok("cam", now)
    for i in range(HELMET_MAX_PER_HOUR):
        m._helmet_budget.spend(now + i)   # spread out, so the per-camera cooldown is not the limit
    assert m._helmet_budget_ok("other-cam", now + HELMET_MAX_PER_HOUR) is False


def test_helmet_budget_frees_up_after_an_hour():
    m = _monitor_with_api_only()
    now = 1_000_000.0
    for i in range(HELMET_MAX_PER_HOUR):
        m._helmet_budget.spend(now + i)
    assert m._helmet_budget_ok("cam", now + 3600 + HELMET_MAX_PER_HOUR) is True


def test_constructor_creates_helmet_budget(tmp_path):
    m = ViolationMonitor(str(tmp_path / "v.db"), load_models=False)
    assert isinstance(m._helmet_budget, HourlyBudget)
    assert m._helmet_budget.limit == HELMET_MAX_PER_HOUR


# ---- the pre-check says yes, but the cap is already full: the call itself must be refused.
import threading
import types

import numpy as np

from backend.vision import violation_service as vs


class _FakeThread:
    started = []

    def __init__(self, target=None, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        _FakeThread.started.append(self.target)


def _forced_monitor(monkeypatch, helmet_cls=None):
    """Pre-check forced to True, cap already used up, and a recording thread stands in for the API call."""
    _FakeThread.started = []
    monkeypatch.setattr(vs, "threading", types.SimpleNamespace(Thread=_FakeThread, Lock=threading.Lock))
    monkeypatch.setattr(vs, "HELMET_CONFIRM_API", True)
    m = _monitor_with_api_only()
    m.helmet_cls = helmet_cls
    m._helmet_budget_ok = lambda camid, now: True
    m.lock = threading.Lock()
    m._cls_lock = threading.Lock()
    m._tracks = {"cam": {}}
    m.flagged = {"cam": {}}
    m.logged = []
    m._log = lambda camid, title, kind, p, text, tid, crop: m.logged.append((kind, p))
    now = 1_000_000.0
    for i in range(HELMET_MAX_PER_HOUR):
        assert m._helmet_budget.try_spend(now + i)
    return m, now


def test_api_helmet_check_with_full_cap_makes_no_call(monkeypatch):
    m, now = _forced_monitor(monkeypatch)
    frame = np.zeros((200, 200, 3), np.uint8)
    m._maybe_check_helmet("cam", "title", 1, frame, (50, 50, 120, 180), now)
    assert _FakeThread.started == []
    assert "cam" not in m._helmet_last


def test_classifier_no_helmet_with_full_cap_logs_the_local_verdict(monkeypatch):
    class Model:
        def __call__(self, crop, imgsz=None, verbose=False):
            probs = types.SimpleNamespace(top1=0, top1conf=0.95)
            return [types.SimpleNamespace(names={0: "no_helmet", 1: "helmet"}, probs=probs)]

    m, now = _forced_monitor(monkeypatch, helmet_cls=Model())
    crop = np.zeros((80, 80, 3), np.uint8)
    m._helmet_classify("cam", "title", 1, crop, now)
    assert _FakeThread.started == []
    assert m.logged == [("no_helmet", 0.95)]
    assert m.flagged["cam"][1] == "no_helmet"


def test_a_late_verdict_does_not_flag_the_next_vehicle_with_the_same_id(monkeypatch):
    m, now = _forced_monitor(monkeypatch)
    m._tracks["cam"][1] = {"kind": None}
    other = {"kind": None}

    def slow_answer(jpeg, context):
        m._tracks["cam"] = {1: other}     # the tracker restarted while the model was looking
        return '{"riders": 1, "no_helmet": 1, "confidence": 0.99}'
    m._ask = slow_answer
    m._helmet_verdict("cam", "title", 1, b"", None, m._tracks["cam"][1])
    assert m.logged == [("no_helmet", 0.99)]     # the finding itself is kept
    assert other["kind"] is None and 1 not in m.flagged["cam"]


def test_a_check_started_before_the_restart_keeps_its_own_vehicle(monkeypatch):
    """The classifier runs, the tracker restarts, then the API confirms: the thread must carry the first vehicle."""
    passed = []
    m, now = _forced_monitor(monkeypatch)
    m._helmet_budget.try_spend = lambda now: True
    m.vision = types.SimpleNamespace(client=object())
    first = m._tracks["cam"][1] = {"kind": None}

    def model(crop, imgsz=None, verbose=False):
        m._tracks["cam"] = {1: {"kind": None}}
        probs = types.SimpleNamespace(top1=0, top1conf=0.95)
        return [types.SimpleNamespace(names={0: "no_helmet"}, probs=probs)]
    m.helmet_cls = model
    monkeypatch.setattr(vs, "threading", types.SimpleNamespace(Thread=lambda target, args, daemon: passed.append(args) or types.SimpleNamespace(start=lambda: None)))
    m._helmet_classify("cam", "title", 1, np.zeros((80, 80, 3), np.uint8), now)
    assert passed and passed[0][-1] is first

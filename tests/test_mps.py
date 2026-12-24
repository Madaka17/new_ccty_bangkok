"""Apple GPU (MPS) wrapper for local YOLO models. No real MPS here: fakes and monkeypatch."""
import threading
import time

import pytest

from backend.vision import mps
from backend.vision.mps import MpsYolo, free_mps, on_mps
from backend.vision.remote_yolo import is_remote, load_yolo


class FakeResult:
    def __init__(self):
        self.cpu_called = False

    def cpu(self):
        self.cpu_called = mps._lock.locked()   # only counts inside the lock
        return self


class FakeModel:
    names = {0: "person"}

    def __init__(self, fail_to=False, work=None):
        self.device = None
        self.fail_to = fail_to
        self.work = work
        self.calls = []

    def to(self, device):
        if self.fail_to and device == "mps":
            raise RuntimeError("MPS not usable")
        self.device = device
        return self

    def __call__(self, source, **kwargs):
        self.calls.append((source, kwargs))
        if self.work:
            self.work()
        return [FakeResult(), FakeResult()]


@pytest.fixture
def mps_on(monkeypatch):
    monkeypatch.setattr(mps, "mps_available", lambda: True)


@pytest.fixture
def mps_off(monkeypatch):
    monkeypatch.setattr(mps, "mps_available", lambda: False)


def test_on_mps_returns_same_object_when_unavailable(mps_off):
    m = FakeModel()
    assert on_mps(m) is m
    assert m.device is None


def test_on_mps_moves_model_and_wraps(mps_on):
    m = FakeModel()
    w = on_mps(m)
    assert isinstance(w, MpsYolo)
    assert m.device == "mps"
    assert w.names == {0: "person"}


def test_call_passes_args_and_moves_results_to_cpu(mps_on):
    m = FakeModel()
    out = on_mps(m)("img", conf=0.1)
    assert m.calls == [("img", {"conf": 0.1})]
    assert len(out) == 2 and all(r.cpu_called for r in out)


def test_falls_back_to_plain_model_when_to_mps_raises(mps_on):
    m = FakeModel(fail_to=True)
    assert on_mps(m) is m
    assert m.device == "cpu"


def test_two_models_never_overlap(mps_on):
    active = []
    overlaps = []
    guard = threading.Lock()

    def work():
        with guard:
            active.append(1)
            if len(active) > 1:
                overlaps.append(len(active))
        time.sleep(0.01)
        with guard:
            active.pop()

    a = on_mps(FakeModel(work=work))
    b = on_mps(FakeModel(work=work))

    def run(w):
        for _ in range(5):
            w("img")

    threads = [threading.Thread(target=run, args=(w,)) for w in (a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert overlaps == []


def test_free_mps_swallows_errors(mps_on, monkeypatch):
    import torch

    def boom():
        raise RuntimeError("no cache")

    monkeypatch.setattr(torch.mps, "empty_cache", boom)
    free_mps()   # must not raise


def test_unloading_frees_the_mps_cache(mps_on, monkeypatch, tmp_path):
    import torch
    from backend.vision.ai_worker import ModelPool
    from backend.vision.yolo_switch import YoloSwitch

    freed = []
    monkeypatch.setattr(torch.mps, "empty_cache", lambda: freed.append(1))
    YoloSwitch(str(tmp_path / "state.json"), cuda=None)._free_cache()
    assert len(freed) == 1

    (tmp_path / "x.pt").write_bytes(b"w")
    now = [0.0]
    pool = ModelPool(str(tmp_path), factory=lambda p: FakeModel(), clock=lambda: now[0], idle_s=10)
    pool.get("x.pt")
    now[0] = 11.0
    assert pool.unload_idle() == ["x.pt"]
    assert len(freed) == 2


def test_load_yolo_wraps_when_mps_available(mps_on):
    # AI_WORKER_URL is unset (autouse fixture in conftest), so the local path runs
    m = load_yolo("x.pt", local_factory=lambda p: FakeModel())
    assert isinstance(m, MpsYolo)
    assert is_remote(m) is False


def test_ai_worker_default_factory_wraps_when_mps_available(mps_on, monkeypatch):
    import torch
    import ultralytics
    from backend.vision import ai_worker

    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(ultralytics, "YOLO", lambda path: FakeModel())
    assert isinstance(ai_worker._default_factory("x.pt"), MpsYolo)

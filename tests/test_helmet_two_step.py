"""Two-step helmet check: model 1 on every crop, model 2 on its "no helmet" answers, evidence only when both agree."""
import json
import queue
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from backend.core.hourly_budget import HourlyBudget
from backend.vision import helmet_service as hs
from backend.vision.frame_utils import write_jpeg

FRAME = np.zeros((40, 60, 3), np.uint8)
CAM = {"camid": "c1", "title": "Cam A", "district": "Dusit"}
NO, YES, DIM = (json.dumps({"riders": 1, "no_helmet": n, "confidence": c, "note_th": "x"}) for n, c in ((1, .9), (0, .9), (0, .3)))


class Model:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def chat(self, *a, **k):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def make(tmp_path, monkeypatch):
    def build(first, second, **attrs):
        monkeypatch.setattr(hs, "ARCHIVE_DIR", str(tmp_path / "arch"))
        monkeypatch.setattr(hs, "CACHE_DIR", str(tmp_path))
        monkeypatch.setattr(hs, "HELMET_AGENT", "cloud")
        models = [Model(first), Model(second)]
        monkeypatch.setattr(hs, "TWO_STEP", models)
        p = object.__new__(hs.HelmetPatrol)
        p.db_path, p.lock = str(tmp_path / "h.db"), threading.Lock()
        p._open_store()
        p._init_db()
        p._det_lock, p._two_step_lock = threading.Lock(), threading.Lock()
        p.local_det = p.vision = p.scanner = p.agent_error = None
        p._switched_off, p._budget = True, HourlyBudget(10)
        p._queue, p._two_step_paused_until = queue.Queue(), 0.0
        for k, v in attrs.items():
            setattr(p, k, v)
        return p, models
    return build


def add(p, i=0):
    hid = f"c1-{int(time.time())}-{i}"
    p._insert((hid, int(time.time()), "c1", "Cam A", "Dusit", "[1,2,3,4]", "pending", *[None] * 6))
    write_jpeg(p.crop_path(hid), FRAME)
    return hid


@pytest.fixture
def run(make):
    def go(first, second, agent="check", **attrs):
        p, models = make(first, second, **attrs)
        hid = add(p)
        p._analyse(hid, "c1", CAM, FRAME, FRAME, agent=agent)
        between = p._row(hid)["verdict"]
        p._second_pass()
        return between, p._row(hid), models, Path(hs.ARCHIVE_DIR)
    return go


@pytest.fixture
def helmet_agent(monkeypatch):
    """The helmet agent is on and says no helmet; returns the list of crops it was asked about."""
    asked = []
    monkeypatch.setattr(hs.HelmetPatrol, "provider", lambda self: "qwen")
    monkeypatch.setattr(hs.HelmetPatrol, "_ask", lambda self, jpeg, ctx: asked.append(ctx) or NO)
    return asked


def test_both_say_no_helmet_keeps_evidence(run):
    between, row, _, arch = run(NO, NO)
    assert (between, row["verdict"], row["source"]) == ("suspect", "no_helmet", "two-step")
    assert (arch / "helmet.csv").exists() and row["archive"]


@pytest.mark.parametrize("first,verdict", [(YES, "helmet"), (DIM, "unclear")])
def test_first_model_settles_the_rest_without_the_second(run, first, verdict):
    between, row, models, arch = run(first, NO)
    assert between == row["verdict"] == verdict
    assert models[1].calls == 0 and not arch.exists()


@pytest.mark.parametrize("second", [YES, DIM, "{broken}"])
def test_disagreement_accuses_nobody(run, second):
    _, row, _, arch = run(NO, second)
    assert row["verdict"] == "unclear" and not arch.exists()


def test_disagreement_goes_to_the_agent_when_there_is_one(run, monkeypatch):
    monkeypatch.setattr(hs.HelmetPatrol, "provider", lambda self: "qwen")
    monkeypatch.setattr(hs.HelmetPatrol, "_ask", lambda self, jpeg, ctx: NO)
    _, row, _, _ = run(NO, YES, agent="auto", _switched_off=False)
    assert (row["verdict"], row["source"]) == ("no_helmet", "qwen")


def test_models_down(run):
    down = RuntimeError("connection refused")
    assert run(down, NO)[1]["verdict"] == "unchecked"
    assert run(NO, down)[1]["verdict"] == "suspect"      # waits for the next pass


def test_yolo_off_leaves_automatic_checks_pending(run):
    between, _, models, _ = run(NO, NO, agent="auto")
    assert between == "pending" and models[0].calls == 0


def test_server_down_pauses_and_next_crop_goes_to_agent(make, helmet_agent):
    p, models = make(RuntimeError("connection refused"), NO, _switched_off=False)
    p._analyse(add(p, 1), "c1", CAM, FRAME, FRAME, agent="auto")
    h2 = add(p, 2)
    p._analyse(h2, "c1", CAM, FRAME, FRAME, agent="auto")
    assert models[0].calls == 1
    assert len(helmet_agent) == 2 and p._row(h2)["verdict"] == "no_helmet"


def test_pause_ends_after_the_time(make, helmet_agent, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(hs.time, "monotonic", lambda: clock[0])
    p, models = make(RuntimeError("connection refused"), NO, _switched_off=False)
    p._analyse(add(p, 1), "c1", CAM, FRAME, FRAME, agent="auto")      # paused until 1060
    clock[0] = 1059.0
    p._analyse(add(p, 2), "c1", CAM, FRAME, FRAME, agent="auto")
    assert models[0].calls == 1
    clock[0] = 1061.0
    models[0].reply = NO
    h3 = add(p, 3)
    p._analyse(h3, "c1", CAM, FRAME, FRAME, agent="auto")
    assert models[0].calls == 2 and p._row(h3)["verdict"] == "suspect"


def test_bad_json_does_not_pause(make, helmet_agent):
    p, models = make("{broken}", NO, _switched_off=False)
    p._analyse(add(p, 1), "c1", CAM, FRAME, FRAME, agent="auto")
    p._analyse(add(p, 2), "c1", CAM, FRAME, FRAME, agent="auto")
    assert models[0].calls == 2


def test_long_queue_skips_the_model(make, helmet_agent):
    p, models = make(NO, NO, _switched_off=False)
    for i in range(hs.TWO_STEP_MAX_QUEUE + 1):
        p._queue.put(i)
    p._analyse(add(p), "c1", CAM, FRAME, FRAME, agent="auto")
    assert models[0].calls == 0 and len(helmet_agent) == 1


def test_second_pass_does_nothing_while_paused(make, helmet_agent):
    p, models = make(NO, NO, _switched_off=False)
    hid = add(p)
    p._analyse(hid, "c1", CAM, FRAME, FRAME, agent="auto")
    assert p._row(hid)["verdict"] == "suspect"
    p._two_step_paused_until = time.monotonic() + 60
    assert p._second_pass() == 0
    assert models[1].calls == 0 and p._row(hid)["verdict"] == "suspect"


def test_second_pass_server_failure_pauses(make, helmet_agent):
    p, models = make(NO, RuntimeError("connection refused"), _switched_off=False)
    p._analyse(add(p), "c1", CAM, FRAME, FRAME, agent="auto")
    p._second_pass()
    assert models[1].calls == 1 and p._two_step_paused()

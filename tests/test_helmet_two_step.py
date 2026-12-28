"""Two-step helmet check: model 1 on every crop, model 2 on its "no helmet" answers, evidence only when both agree."""
import json
import threading
import time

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
def run(tmp_path, monkeypatch):
    def go(first, second, agent="check", **attrs):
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
        for k, v in attrs.items():
            setattr(p, k, v)
        hid = f"c1-{int(time.time())}-0"
        p._insert((hid, int(time.time()), "c1", "Cam A", "Dusit", "[1,2,3,4]", "pending", *[None] * 6))
        write_jpeg(p.crop_path(hid), FRAME)
        p._analyse(hid, "c1", CAM, FRAME, FRAME, agent=agent)
        between = p._row(hid)["verdict"]
        p._second_pass()
        return between, p._row(hid), models, tmp_path / "arch"
    return go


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

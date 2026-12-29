"""Two-step helmet check: model 1 on every crop, model 2 on its "no helmet" answers, evidence only when both agree."""
import json
import os
import queue
import threading
import time
from pathlib import Path

import numpy as np
import pytest
import requests

from backend.core import local_llm
from backend.core.hourly_budget import HourlyBudget
from backend.vision import flood_cam_service as fcs
from backend.vision import helmet_service as hs
from backend.vision import wrongway_service as ww
from backend.vision.frame_utils import write_jpeg


class Stop(Exception):
    """Ends _second_loop in a test (raised from the patched sleep)."""


class Runaway(BaseException):
    """Stops a test whose code would spin (BaseException: no except Exception in the code catches it)."""


def http_error(code):
    resp = requests.Response()
    resp.status_code = code
    return requests.HTTPError(f"{code} error", response=resp)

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
        monkeypatch.setattr(hs.local_llm.vision, "enabled", lambda: False)
        models = [Model(first), Model(second)]
        monkeypatch.setattr(hs, "TWO_STEP", models)
        p = object.__new__(hs.HelmetPatrol)
        p.db_path, p.lock = str(tmp_path / "h.db"), threading.Lock()
        p._open_store()
        p._init_db()
        p._det_lock, p._two_step_lock = threading.Lock(), threading.Lock()
        p.local_det = p.vision = p.scanner = p.agent_error = None
        p._switched_off, p._budget = True, HourlyBudget(10)
        p._queue, p._two_step_paused_until, p._two_step_down = queue.Queue(), 0.0, False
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


def test_both_say_no_helmet_waits_for_the_agent_and_archives_nothing(run, monkeypatch):
    monkeypatch.setattr(hs.HelmetPatrol, "provider", lambda self: None)
    between, row, _, arch = run(NO, NO)
    assert (between, row["verdict"], row["source"]) == ("suspect", "pending", "two-step")
    assert not arch.exists() and not row["archive"]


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
    down = requests.ConnectionError("connection refused")
    assert run(down, NO)[1]["verdict"] == "unchecked"
    assert run(NO, down)[1]["verdict"] == "suspect"      # waits for the next pass


def test_yolo_off_leaves_automatic_checks_pending(run):
    between, _, models, _ = run(NO, NO, agent="auto")
    assert between == "pending" and models[0].calls == 0


def test_server_down_pauses_and_next_crop_goes_to_agent(make, helmet_agent):
    p, models = make(requests.ConnectionError("connection refused"), NO, _switched_off=False)
    p._analyse(add(p, 1), "c1", CAM, FRAME, FRAME, agent="auto")
    h2 = add(p, 2)
    p._analyse(h2, "c1", CAM, FRAME, FRAME, agent="auto")
    assert models[0].calls == 1
    assert len(helmet_agent) == 2 and p._row(h2)["verdict"] == "no_helmet"


def test_pause_ends_after_the_time(make, helmet_agent, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(hs.time, "monotonic", lambda: clock[0])
    p, models = make(requests.ConnectionError("connection refused"), NO, _switched_off=False)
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
    p, models = make(NO, requests.ConnectionError("connection refused"), _switched_off=False)
    p._analyse(add(p), "c1", CAM, FRAME, FRAME, agent="auto")
    p._second_pass()
    assert models[1].calls == 1 and p._two_step_paused()


def test_settle_second_keeps_a_newer_verdict(make, helmet_agent):
    p, _ = make(NO, NO, _switched_off=False)
    hid = add(p)
    p._analyse(hid, "c1", CAM, FRAME, FRAME, agent="auto")
    stale = p._row(hid)                       # what the batch read: suspect
    p._update(hid, verdict="helmet", source="cloud")      # an operator reanalysed meanwhile
    p._settle_second(stale, FRAME, "no_helmet", 1, 1, 0.9, "x")
    assert p._row(hid)["verdict"] == "helmet" and not Path(hs.ARCHIVE_DIR).exists()


def test_second_loop_drains_the_backlog(make, helmet_agent, monkeypatch):
    monkeypatch.setattr(hs, "SECOND_BATCH", 2)
    p, models = make(NO, NO, _switched_off=False)
    hids = [add(p, i) for i in range(3)]
    for hid in hids:
        p._update(hid, verdict="suspect", source="two-step", confidence=0.9)
    naps = []

    def nap(s):
        naps.append(s)
        if len(naps) > 1:
            raise Stop()
    monkeypatch.setattr(hs.time, "sleep", nap)
    real_chat = models[1].chat

    def capped(*a, **k):
        if models[1].calls >= 10:
            raise Runaway()
        return real_chat(*a, **k)
    monkeypatch.setattr(models[1], "chat", capped)
    with pytest.raises(Stop):
        p._second_loop()
    assert [p._row(h)["verdict"] for h in hids] == ["no_helmet"] * 3


def test_row_missing_its_crop_does_not_block_the_batch(make, helmet_agent, monkeypatch):
    monkeypatch.setattr(hs, "SECOND_BATCH", 1)
    p, models = make(NO, NO, _switched_off=False)
    gone, here = add(p, 1), add(p, 2)
    for hid in (gone, here):
        p._update(hid, verdict="suspect", source="two-step", confidence=0.9)
    os.remove(p.crop_path(gone))
    assert p._second_pass() == 1          # the missing crop settles first, so the batch of one is not full of it
    assert p._row(gone)["verdict"] == "unclear" and p._row(here)["verdict"] == "suspect"


@pytest.mark.parametrize("error,pauses,calls,verdict", [
    (http_error(400), False, 2, "unclear"),
    (http_error(422), False, 2, "unclear"),
    (http_error(503), True, 1, "suspect"),
    (http_error(429), True, 1, "suspect"),
    (requests.ConnectionError("refused"), True, 1, "suspect"),
    (requests.Timeout("slow"), True, 1, "suspect"),
    (RuntimeError("no free slot on the AI endpoint in 60s"), True, 1, "suspect"),
    (RuntimeError("empty reply (finish_reason=length)"), False, 2, "unclear"),
    (TypeError("bad"), False, 2, "unclear"),
])
def test_second_pass_breaks_only_for_a_server_failure(make, error, pauses, calls, verdict, monkeypatch):
    monkeypatch.setattr(hs.HelmetPatrol, "provider", lambda self: None)
    p, models = make(NO, NO, _switched_off=False)
    hids = [add(p, 1), add(p, 2)]
    for hid in hids:
        p._analyse(hid, "c1", CAM, FRAME, FRAME, agent="auto")
    models[1].reply = error
    p._second_pass()
    assert models[1].calls == calls and p._two_step_paused() is pauses
    assert p._row(hids[0])["verdict"] == verdict


def test_unreadable_crop_is_unclear_and_not_asked(make, helmet_agent):
    p, models = make(NO, NO, _switched_off=False)
    hid = add(p)
    p._analyse(hid, "c1", CAM, FRAME, FRAME, agent="auto")
    with open(p.crop_path(hid), "wb") as f:
        f.write(b"not a picture")
    p._second_pass()
    assert models[1].calls == 0 and p._row(hid)["verdict"] == "unclear"


def test_failed_agent_call_after_disagreement_keeps_unclear(make, monkeypatch):
    monkeypatch.setattr(hs.HelmetPatrol, "provider", lambda self: "qwen")

    def down(self, jpeg, ctx):
        raise requests.ConnectionError("connection refused")
    monkeypatch.setattr(hs.HelmetPatrol, "_ask", down)
    p, _ = make(NO, YES, _switched_off=False)
    hid = add(p)
    p._analyse(hid, "c1", CAM, FRAME, FRAME, agent="auto")
    p._second_pass()
    assert p._row(hid)["verdict"] == "unclear"


def test_probe_flag_stops_the_others_waiting_on_the_lock(make, helmet_agent):
    p, models = make(NO, NO, _switched_off=False, _two_step_down=True)
    p._two_step_lock.acquire()            # a worker is probing the model
    worker = threading.Thread(target=p._analyse, args=(add(p), "c1", CAM, FRAME, FRAME), kwargs={"agent": "auto"})
    try:
        worker.start()
        worker.join(5)
        assert not worker.is_alive()      # did not queue behind the probe
    finally:
        p._two_step_lock.release()
        worker.join(5)
    assert models[0].calls == 0 and len(helmet_agent) == 1


def test_a_good_reply_clears_the_down_flag(make, helmet_agent):
    p, models = make(NO, NO, _switched_off=False, _two_step_down=True)
    p._analyse(add(p), "c1", CAM, FRAME, FRAME, agent="auto")
    assert models[0].calls == 1 and p._two_step_down is False


def test_suspects_count_as_pending_today(make, helmet_agent):
    p, _ = make(NO, NO, _switched_off=False)
    p._analyse(add(p, 1), "c1", CAM, FRAME, FRAME, agent="auto")
    p._update(add(p, 2), verdict="suspect")
    assert p.status()["today"]["pending"] == 2


def test_suspects_are_rechecked_when_two_step_is_off(make, helmet_agent, monkeypatch):
    p, _ = make(NO, NO, _switched_off=False)
    p._analyse(add(p, 1), "c1", CAM, FRAME, FRAME, agent="auto")
    p.reanalyse = lambda rid, agent="cloud": None
    monkeypatch.setattr(hs, "TWO_STEP", [])
    assert p.reanalyse_pending()["queued"] == 1
    monkeypatch.setattr(hs, "TWO_STEP", [object(), object()])
    assert p.reanalyse_pending()["queued"] == 0


def test_wrong_way_reanalyse_verdicts_unchanged():
    assert object.__new__(ww.WrongWayPatrol)._reanalyse_verdicts() == ("unclear", "unchecked", "error", "pending")


def test_flood_call_waits_for_the_second_batch_then_goes_through(make, monkeypatch, tmp_path):
    monkeypatch.setattr(fcs, "STATE_FILE", str(tmp_path / "flood_cams.json"))
    monkeypatch.setattr(fcs, "FRAME_DIR", str(tmp_path / "frames"))
    p, models = make(NO, NO, _switched_off=False)
    p._analyse(add(p), "c1", CAM, FRAME, FRAME, agent="auto")      # suspect, waiting for model 2
    started, release, timeline = threading.Event(), threading.Event(), []
    real_chat = models[1].chat

    def slow_second(*a, **k):
        started.set()
        release.wait(5)
        timeline.append("model 2")
        return real_chat(*a, **k)
    monkeypatch.setattr(models[1], "chat", slow_second)
    monkeypatch.setattr(fcs.eyes, "url", "http://flood-llm.test/v1")
    monkeypatch.setattr(fcs.eyes, "chat", lambda *a, **k: timeline.append("flood") or "{}")
    watch = fcs.FloodCamWatch([])
    batch = threading.Thread(target=p._second_pass)
    flood = threading.Thread(target=watch._ask, args=(b"jpeg", "prompt", "text", 50))
    try:
        batch.start()
        assert started.wait(5)
        flood.start()
        flood.join(0.3)
        assert flood.is_alive()            # waits for the batch
    finally:
        release.set()
        batch.join(5)
        flood.join(5)
    assert not batch.is_alive() and not flood.is_alive()
    assert timeline == ["model 2", "flood"]


def test_second_pass_releases_both_locks_on_a_server_failure(make, helmet_agent):
    p, models = make(NO, requests.ConnectionError("refused"), _switched_off=False)
    p._analyse(add(p, 1), "c1", CAM, FRAME, FRAME, agent="auto")
    p._analyse(add(p, 2), "c1", CAM, FRAME, FRAME, agent="auto")
    worker = threading.Thread(target=p._second_pass)
    worker.start()
    worker.join(5)
    assert not worker.is_alive()
    assert not local_llm.local_turn.locked() and not p._two_step_lock.locked()


def test_both_agree_and_the_agent_confirms_archives_once(make, helmet_agent):
    p, _ = make(NO, NO, _switched_off=False)
    hid = add(p)
    p._analyse(hid, "c1", CAM, FRAME, FRAME, agent="auto")
    p._second_pass()
    row = p._row(hid)
    assert (row["verdict"], row["source"]) == ("no_helmet", "qwen")
    assert len((Path(hs.ARCHIVE_DIR) / "helmet.csv").read_text().splitlines()) == 2   # header + one row


def test_agent_says_helmet_settles_helmet(make, monkeypatch):
    monkeypatch.setattr(hs.HelmetPatrol, "provider", lambda self: "qwen")
    monkeypatch.setattr(hs.HelmetPatrol, "_ask", lambda self, jpeg, ctx: YES)
    p, _ = make(NO, NO, _switched_off=False)
    hid = add(p)
    p._analyse(hid, "c1", CAM, FRAME, FRAME, agent="auto")
    p._second_pass()
    assert p._row(hid)["verdict"] == "helmet" and not Path(hs.ARCHIVE_DIR).exists()


@pytest.mark.parametrize("failure", ["agent_down", "over_budget"])
def test_agent_refused_or_failing_leaves_the_row_pending(make, monkeypatch, failure):
    monkeypatch.setattr(hs.HelmetPatrol, "provider", lambda self: "qwen")

    def down(self, jpeg, ctx):
        raise RuntimeError("connection refused")
    monkeypatch.setattr(hs.HelmetPatrol, "_ask", down)
    budget = HourlyBudget(0) if failure == "over_budget" else HourlyBudget(10)
    p, models = make(NO, NO, _switched_off=False, _budget=budget)
    hid = add(p)
    p._analyse(hid, "c1", CAM, FRAME, FRAME, agent="auto")
    p._second_pass()
    row = p._row(hid)
    assert (row["verdict"], row["source"]) == ("pending", "two-step")
    assert not Path(hs.ARCHIVE_DIR).exists()


def test_resume_of_a_waiting_row_asks_the_agent_only(make, helmet_agent, monkeypatch):
    p, models = make(NO, NO, _switched_off=False)
    hid = add(p)
    p._update(hid, verdict="pending", source="two-step", riders=1, no_helmet=1, confidence=0.9, note="x")
    monkeypatch.setattr(hs.HelmetPatrol, "_local_verdict", lambda self, crop: pytest.fail("local detector used"))
    p._resume_once()
    assert models[0].calls == 0 and models[1].calls == 0
    assert len(helmet_agent) == 1 and p._row(hid)["verdict"] == "no_helmet"


def test_resume_of_an_ordinary_pending_row_still_runs_the_checks(make, helmet_agent):
    p, models = make(NO, NO, _switched_off=False)
    hid = add(p)
    p._update(hid, verdict="pending", note="x")
    p._resume_once()
    assert models[0].calls == 1 and p._row(hid)["verdict"] == "suspect"
    assert helmet_agent == []

"""A person's verdict on a helmet capture: no_helmet files the evidence once, the AI never overwrites a person."""
import csv
import importlib
import queue
import sys
import threading
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core import access_guard
from backend.core.hourly_budget import HourlyBudget
from backend.vision import helmet_service as hs
from backend.vision.frame_utils import write_jpeg

FRAME = np.zeros((40, 60, 3), np.uint8)
CAM = {"camid": "c1", "title": "Cam A", "district": "Dusit"}
NO_HELMET_REPLY = '{"riders": 1, "no_helmet": 1, "confidence": 0.9, "note_th": "x"}'
TRUSTED = {"x-admin-token": "secret"}


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(hs, "ARCHIVE_DIR", str(tmp_path / "arch"))
    monkeypatch.setattr(hs, "CACHE_DIR", str(tmp_path))

    p = object.__new__(hs.HelmetPatrol)
    p.db_path, p.lock = str(tmp_path / "h.db"), threading.Lock()
    p._open_store()
    p._init_db()
    p._det_lock, p._two_step_lock = threading.Lock(), threading.Lock()
    p.local_det = p.vision = p.scanner = p.agent_error = None
    p._switched_off, p._budget = True, HourlyBudget(10)
    p._queue, p._two_step_paused_until, p._two_step_down = queue.Queue(), 0.0, False
    return p


def add(p, hid="c1-1700000000-0", verdict="pending", crop=True):
    p._insert((hid, 1700000000, "c1", "Cam A", "Dusit", "[1,2,3,4]", verdict, *[None] * 6))
    if crop:
        write_jpeg(p.crop_path(hid), FRAME)
    return hid


def csv_rows(tmp_path):
    index = tmp_path / "arch" / "helmet.csv"
    if not index.exists():
        return 0
    with open(index, encoding="utf-8-sig") as f:
        return len(list(csv.reader(f))) - 1


def test_no_helmet_files_the_evidence_once(make, tmp_path):
    hid = add(make)

    row = make.confirm(hid, "no_helmet")

    assert row["verdict"] == "no_helmet" and row["source"] == "human"
    assert row["note"] == "คนยืนยันแล้วว่าไม่สวมหมวก" and row["archive"]
    assert csv_rows(tmp_path) == 1


def test_repeated_no_helmet_returns_the_row_and_adds_no_second_evidence(make, tmp_path):
    hid = add(make)
    first = make.confirm(hid, "no_helmet")

    again = make.confirm(hid, "no_helmet")

    assert again == first
    assert csv_rows(tmp_path) == 1


@pytest.mark.parametrize("verdict,note", [("helmet", "คนตรวจแล้วว่าสวมหมวก"), ("unclear", "คนดูแล้วมองไม่ชัด")])
def test_helmet_and_unclear_only_update_the_row(make, tmp_path, verdict, note):
    hid = add(make)

    row = make.confirm(hid, verdict)

    assert (row["verdict"], row["source"], row["note"]) == (verdict, "human", note)
    assert row["archive"] is None and csv_rows(tmp_path) == 0


def test_helmet_clears_the_no_helmet_count(make):
    hid = add(make, verdict="suspect")
    make._update(hid, no_helmet=1)

    assert make.confirm(hid, "helmet")["no_helmet"] == 0


def test_missing_row_is_gone(make):
    assert make.confirm("c1-1700000000-9", "no_helmet") == "gone"
    assert make.confirm("c1-1700000000-9", "helmet") == "gone"


def test_missing_crop_is_gone_for_no_helmet(make, tmp_path):
    hid = add(make, crop=False)

    assert make.confirm(hid, "no_helmet") == "gone"
    assert make._row(hid)["verdict"] == "pending" and csv_rows(tmp_path) == 0


def test_no_helmet_after_helmet_is_recorded_and_unchanged(make):
    hid = add(make)
    before = make.confirm(hid, "no_helmet")

    assert make.confirm(hid, "helmet") == "recorded"
    assert make._row(hid) == before


@pytest.mark.parametrize("verdict", ["helmet", "no_helmet"])
def test_an_ai_answer_that_comes_after_a_person_is_dropped(make, tmp_path, verdict):
    """The AI was asked before the person clicked: every way it can end leaves the person's verdict and evidence."""
    hid = add(make)
    before = make.confirm(hid, verdict)
    filed = csv_rows(tmp_path)

    make._apply_verdict(hid, "c1", CAM, FRAME, FRAME, NO_HELMET_REPLY, "qwen")
    make._settle_without_agent(hid, "c1", CAM, FRAME, FRAME, None, "reason", "qwen")
    make._settle_local(hid, "c1", CAM, FRAME, FRAME, ("helmet", 0.9))
    make._update(hid, verdict="error", note="worker failed")

    assert make._row(hid) == before and csv_rows(tmp_path) == filed


def test_a_person_clicking_while_the_agent_answers_wins(make, monkeypatch, tmp_path):
    hid = add(make)
    make._switched_off = False
    monkeypatch.setattr(hs, "TWO_STEP", [])
    make.provider = lambda: "qwen"

    def ask(jpeg, context):
        make.confirm(hid, "helmet")
        return NO_HELMET_REPLY
    make._ask = ask

    make._analyse(hid, "c1", CAM, FRAME, FRAME, agent="auto")

    assert (make._row(hid)["verdict"], make._row(hid)["source"]) == ("helmet", "human")
    assert csv_rows(tmp_path) == 0


def test_operator_reanalyse_does_overwrite_a_person(make):
    hid = add(make)
    make.confirm(hid, "helmet")
    make.provider = lambda: "qwen"
    make._ask = lambda jpeg, context: NO_HELMET_REPLY

    assert make.reanalyse(hid, "cloud")["ok"]

    assert (make._row(hid)["verdict"], make._row(hid)["source"]) == ("no_helmet", "qwen")


def test_evidence_that_cannot_be_saved_records_nothing(make, tmp_path, monkeypatch):
    hid = add(make)
    (tmp_path / "file").write_text("x")
    monkeypatch.setattr(hs, "ARCHIVE_DIR", str(tmp_path / "file" / "sub"))

    assert make.confirm(hid, "no_helmet") == "unfiled"
    assert make._row(hid)["verdict"] == "pending"


def test_an_empty_frame_file_falls_back_to_the_crop(make, tmp_path):
    hid = add(make)
    open(make.frame_path(hid), "w").close()

    assert make.confirm(hid, "no_helmet")["verdict"] == "no_helmet" and csv_rows(tmp_path) == 1


@pytest.fixture
def services_stub(monkeypatch):
    before = set(sys.modules)
    stub = types.ModuleType("backend.services")
    stub.__getattr__ = lambda attr: MagicMock(name=attr)
    monkeypatch.setitem(sys.modules, "backend.services", stub)
    monkeypatch.setattr(access_guard, "ADMIN_TOKEN", "secret")
    yield stub
    for name in set(sys.modules) - before:
        if name.startswith("backend.api."):
            sys.modules.pop(name, None)


@pytest.fixture
def api(services_stub):
    rows = {"c1-1-0": {"id": "c1-1-0", "verdict": "no_helmet", "source": "human"}}

    def confirm(hid, verdict, riders=1, no_helmet=1):
        if hid == "c1-5-0":
            return "unfiled"
        if hid not in rows:
            return "gone"
        if verdict == "helmet":
            return "recorded"
        return rows[hid]

    services_stub.helmet = SimpleNamespace(confirm=confirm)
    module = importlib.import_module("backend.api.patrols")
    app = FastAPI()
    app.middleware("http")(access_guard.guard)
    app.include_router(module.router)
    return TestClient(app, client=("198.51.100.7", 5000))


def test_confirm_route_answers_200_404_409_422_and_503(api):
    url = "/api/helmet/{}/confirm"

    ok = api.post(url.format("c1-1-0") + "?verdict=no_helmet", headers=TRUSTED)
    assert ok.status_code == 200 and ok.json() == {"ok": True, "item": {"id": "c1-1-0", "verdict": "no_helmet", "source": "human"}}
    assert api.post(url.format("c1-9-9") + "?verdict=no_helmet", headers=TRUSTED).status_code == 404
    assert api.post(url.format("c1-1-0") + "?verdict=helmet", headers=TRUSTED).status_code == 409
    assert api.post(url.format("c1-5-0") + "?verdict=no_helmet", headers=TRUSTED).status_code == 503
    assert api.post(url.format("c1-1-0") + "?verdict=maybe", headers=TRUSTED).status_code == 422
    assert api.post(url.format("c1-1-0") + "?verdict=unclear&riders=21", headers=TRUSTED).status_code == 422


def test_access_guard_refuses_confirm_from_untrusted_address(api):
    assert api.post("/api/helmet/c1-1-0/confirm?verdict=no_helmet").status_code == 403

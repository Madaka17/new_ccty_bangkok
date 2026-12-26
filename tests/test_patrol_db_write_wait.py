"""The helmet and wrong-way patrols wait for a long writer (the nightly prune + VACUUM) instead of losing the check
with "database is locked", and a check that waits does not hold up the pages that only read."""
import queue
import sqlite3
import threading
import time
from contextlib import contextmanager

import numpy as np
import pytest

from backend.core.hourly_budget import HourlyBudget
from backend.core.sqlite_wal import ensure_wal
from backend.vision import helmet_service as hs
from backend.vision import wrongway_service as ws

SPEED = 20          # every SQLite timeout runs 20 times faster: the old 10 s is 0.5 s here, 30 s is 1.5 s
HOLD_SECONDS = 0.9  # stands for an 18 s VACUUM

HELMET_ROW = ("1604-1700000000-0", 1700000000, "1604", "Cam A", "Dusit", "[1,2,3,4]", "pending",
              None, None, None, None, None, None)
WRONGWAY_ROW = ("1604-1700000000-0", 1700000000, "1604", "Cam A", "Dusit", "[1,2,3,4]", "toward", "away", 0.9,
                "pending", None, None, None, None)
PATROLS = [(hs.HelmetPatrol, HELMET_ROW), (ws.WrongWayPatrol, WRONGWAY_ROW)]

_real_connect = sqlite3.connect


def _patrol(cls, tmp_path):
    """A patrol without __init__ (no threads, no models), on a WAL database as services.py sets it up."""
    p = object.__new__(cls)
    p.db_path = str(tmp_path / "v.db")
    ensure_wal(p.db_path)
    p.lock = threading.Lock()
    p._open_store()
    return p


@contextmanager
def _long_writer(path, monkeypatch):
    """Another connection holds the write lock for HOLD_SECONDS, while SQLite's timeouts run SPEED times faster."""
    def fast_connect(*args, timeout=5.0, **kwargs):
        return _real_connect(*args, timeout=timeout / SPEED, **kwargs)

    holder = _real_connect(path, check_same_thread=False, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    release = threading.Timer(HOLD_SECONDS, lambda: holder.execute("ROLLBACK"))
    monkeypatch.setattr(sqlite3, "connect", fast_connect)
    release.start()
    try:
        yield
    finally:
        release.join()
        holder.close()


def test_helmet_capture_is_kept_after_a_long_writer(tmp_path, monkeypatch):
    """The call from the log: the scanner hands over a snapshot with one motorcycle while the database is busy."""
    monkeypatch.setattr(hs, "CACHE_DIR", str(tmp_path))
    p = _patrol(hs.HelmetPatrol, tmp_path)
    p._init_db()
    p._last_visit, p._last_frame, p._last_boxes = {}, {}, {}
    p._queue = queue.Queue()
    p.enabled = lambda: True
    frame = np.zeros((288, 352, 3), np.uint8)
    with _long_writer(p.db_path, monkeypatch):
        ids = p.observe({"camid": "1604", "title": "Cam A"}, frame, [(hs.MOTO_CLASS, 0.9, 100, 100, 150, 180)])
    assert len(ids) == 1
    assert p._row(ids[0])["verdict"] == "pending"
    assert p._queue.qsize() == 1


@pytest.mark.parametrize("cls,row", PATROLS)
def test_insert_waits_for_a_long_writer(tmp_path, monkeypatch, cls, row):
    p = _patrol(cls, tmp_path)
    p._init_db()
    with _long_writer(p.db_path, monkeypatch):
        p._insert(row)
    assert p._row(row[0])["verdict"] == "pending"


@pytest.mark.parametrize("cls,row", PATROLS)
def test_verdict_waits_for_a_long_writer(tmp_path, monkeypatch, cls, row):
    p = _patrol(cls, tmp_path)
    p._init_db()
    p._insert(row)
    with _long_writer(p.db_path, monkeypatch):
        p._update(row[0], verdict="unclear")
    assert p._row(row[0])["verdict"] == "unclear"


READS = {
    "status": lambda p, rid: p.status(),          # /api/health calls the helmet one; the monitor gives up after 10 s
    "recent": lambda p, rid: p.recent(),
    "cameras": lambda p, rid: p.cameras(),
    "row": lambda p, rid: p._row(rid),
    "resume": lambda p, rid: p._resume_once(),
    "reanalyse_pending": lambda p, rid: p.reanalyse_pending(),
}


@pytest.mark.parametrize("read", READS)
@pytest.mark.parametrize("cls,row", PATROLS)
def test_reads_do_not_wait_behind_a_waiting_write(tmp_path, monkeypatch, cls, row, read):
    p = _patrol(cls, tmp_path)
    p._init_db()
    p._insert(row)
    p._queue, p._budget = queue.Queue(), HourlyBudget(10)
    p.provider = lambda: "claude"
    p.vision = p.scanner = p.agent_error = p.local_det = p.cls = p.det = None
    p.last_check = p.frames_seen = 0
    p.fields = {}
    with _long_writer(p.db_path, monkeypatch):
        write = threading.Thread(target=p._update, args=(row[0],), kwargs={"verdict": "unclear"}, daemon=True)
        write.start()
        end = time.monotonic() + 5
        while not p.lock.locked() and time.monotonic() < end:
            time.sleep(0.005)
        assert p.lock.locked()          # the write is waiting for the database
        READS[read](p, row[0])
        assert p.lock.locked(), f"{read} waited until the write was over"
        write.join()
    assert p._row(row[0])["verdict"] == "unclear"


@pytest.mark.parametrize("cls,row", PATROLS)
def test_start_waits_for_a_long_writer(tmp_path, monkeypatch, cls, row):
    p = _patrol(cls, tmp_path)
    with _long_writer(p.db_path, monkeypatch):
        p._init_db()
    p._insert(row)
    assert p._row(row[0])["id"] == row[0]

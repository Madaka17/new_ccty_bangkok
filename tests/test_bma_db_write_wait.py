"""The BMA count writes wait for a long writer (the nightly prune + VACUUM) instead of failing with "database is locked"."""
import sqlite3
import threading
from contextlib import contextmanager

import pytest

from backend.bma.bma_archive import CycleArchiver
from backend.bma.bma_db import BmaDatabase
from backend.core.sqlite_wal import ensure_wal

CAM = {"camid": "1568", "camera_code": "X1", "title": "t", "road": "r", "district": "d",
       "latitude": 13.7, "longitude": 100.5}
SPEED = 20          # every SQLite timeout runs 20 times faster: the default 5 s is 0.25 s here
HOLD_SECONDS = 0.6  # stands for a 12 s VACUUM

_real_connect = sqlite3.connect


@pytest.fixture
def store(tmp_path):
    path = str(tmp_path / "v.db")
    ensure_wal(path)   # as services.py does before the scanner starts
    db = BmaDatabase(db_path=path)
    archiver = CycleArchiver(db, data_dir=str(tmp_path / "data"), cycle_minutes=60)
    db.update_camera_count(CAM, 4, 2, 1, 7, "moderate", "online", 120.0, [])
    return db, archiver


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


def test_count_is_stored_after_a_long_writer(store, monkeypatch):
    db, _ = store
    with _long_writer(db.db_path, monkeypatch):
        db.update_camera_count(CAM, 9, 0, 0, 9, "moderate", "online", 120.0, [])
    row = db.get_camera_latest("1568")
    assert (row["total"], row["acc_total"], row["acc_scans"]) == (9, 16, 2)


def test_prune_waits_for_a_long_writer(store, monkeypatch):
    db, _ = store
    with _long_writer(db.db_path, monkeypatch):
        assert db.prune_latest(set()) == 1
    assert db.get_all_latest() == []


def test_cycle_archive_waits_for_a_long_writer(store, monkeypatch):
    db, archiver = store
    with _long_writer(db.db_path, monkeypatch):
        result = archiver.archive_and_reset(auto=True)
    assert result["status"] == "ok"
    assert result["total"] == 7
    assert db.get_camera_latest("1568")["acc_total"] == 0

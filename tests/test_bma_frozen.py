"""Frozen BMA cameras: a camera that sends the same picture FROZEN_AFTER scans in a row adds nothing to the counts."""
import os
import sqlite3
import threading
import time

import cv2
import numpy as np

from backend.bma import bma_service
from backend.bma.bma_archive import CycleArchiver
from backend.bma.bma_db import BmaDatabase
from backend.bma.bma_service import BmaScanner, counted_cameras, frame_streak


def test_streak_counts_repeats_and_resets():
    assert frame_streak(0, False) == 1
    assert frame_streak(2, False) == 3
    assert frame_streak(5, True) == 0


def test_frozen_camera_not_counted():
    now = int(time.time())
    latest = [
        {"camid": "1", "status": "frozen", "total": 30, "ts": now},
        {"camid": "2", "status": "online", "total": 5, "ts": now},
        {"camid": "3", "status": "offline", "total": 9, "ts": now},
    ]
    assert [c["camid"] for c in counted_cameras(latest, now)] == ["2"]


def test_recent_counted_camera_with_other_status_still_counts():
    now = int(time.time())
    latest = [{"camid": "4", "status": "checking", "total": 4, "ts": now - 60}]
    assert [c["camid"] for c in counted_cameras(latest, now)] == ["4"]


class _Db:
    def __init__(self):
        self.calls = []

    def update_camera_count(self, cam, cars, motos, trucks, total, level, status, latency_ms, detections):
        self.calls.append({"cam": cam, "cars": cars, "total": total, "status": status, "detections": detections})


class _Session:
    def __init__(self, body):
        self.body = body

    def fetch_snapshot(self, camid, timeout=7.0):
        return self.body


class _Detector:
    def __init__(self):
        self.calls = 0

    def detect_boxes(self, img):
        self.calls += 1
        return [(2, 0.9, 10, 10, 50, 50), (2, 0.8, 60, 60, 90, 90)]


def _jpeg(shade):
    """A flat grey 352x288 picture: the same shade gives the same bytes, another shade other pixels."""
    ok, buf = cv2.imencode(".jpg", np.full((288, 352, 3), shade, np.uint8))
    assert ok
    return buf.tobytes()


def _scanner(session, detector, db):
    s = BmaScanner.__new__(BmaScanner)
    s.db = db
    s.session = session
    s.detector = detector
    s.flood = None
    s.helmet = None
    s.wrongway = None
    s.lock = threading.Lock()
    s.infer_lock = threading.Lock()
    s.current_index = 0
    s._frame_ids = {}
    s._same_frames = {}
    s._last_fresh = None
    return s


def test_scan_marks_frozen_after_three_same_frames(tmp_path, monkeypatch):
    # Keep the snapshot files out of the real cache; no file on disk means the first frame counts as new
    monkeypatch.setattr(bma_service, "RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setattr(bma_service, "CACHE_DIR", str(tmp_path / "cache"))
    (tmp_path / "raw").mkdir()
    (tmp_path / "cache").mkdir()
    session = _Session(_jpeg(100))
    detector = _Detector()
    db = _Db()
    s = _scanner(session, detector, db)
    cam = {"camid": "c1", "camera_code": "X1", "short_title": "test"}
    tally = {"ok": 0, "new": 0}

    for _ in range(3):
        s._process_camera(cam, tally)
    assert [c["status"] for c in db.calls] == ["online", "online", "online"]
    assert all(c["cars"] == 2 for c in db.calls)

    s._process_camera(cam, tally)   # the 4th identical picture: streak reaches FROZEN_AFTER
    frozen = db.calls[-1]
    assert frozen["status"] == "frozen"
    assert frozen["cars"] == 0
    assert frozen["total"] == 0
    assert frozen["detections"] == []
    assert detector.calls == 3   # YOLO did not run on the frozen picture

    session.body = _jpeg(200)   # a new picture counts again
    s._process_camera(cam, tally)
    assert db.calls[-1]["status"] == "online"
    assert db.calls[-1]["cars"] == 2
    assert detector.calls == 4


def test_frozen_write_clears_latest_counts_but_not_accumulates(tmp_path):
    db_path = str(tmp_path / "counts.db")
    db = BmaDatabase(db_path)
    CycleArchiver(db, data_dir=str(tmp_path / "archive"), cycle_minutes=60)   # adds the acc_* columns, as in production
    cam = {"camid": "c1", "camera_code": "X1", "title": "t", "road": "r", "district": "d",
           "latitude": 13.7, "longitude": 100.5}
    db.update_camera_count(cam, 4, 2, 1, 7, "heavy", "online", 120.0, [])
    db.update_camera_count(cam, 0, 0, 0, 0, "free", "frozen", 0.0, [])

    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT total, level, status, acc_total, acc_scans FROM bma_latest WHERE camid = 'c1'").fetchone()
    conn.close()
    assert row == (0, "free", "frozen", 7, 1)   # latest shows zero; the online scan stays in the accumulators


def _scan_online(tmp_path, monkeypatch):
    monkeypatch.setattr(bma_service, "RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setattr(bma_service, "CACHE_DIR", str(tmp_path / "cache"))
    (tmp_path / "raw").mkdir()
    (tmp_path / "cache").mkdir()
    db = _Db()
    s = _scanner(_Session(_jpeg(100)), _Detector(), db)
    s._process_camera({"camid": "c1", "camera_code": "X1", "short_title": "test"}, {"ok": 0, "new": 0})
    return db


def test_annotated_snapshot_is_replaced_whole(tmp_path, monkeypatch):
    # The API serves the cache file: it must be swapped in complete (temp file, then replace), with no temp file left
    swaps = []
    real_replace = os.replace
    monkeypatch.setattr(bma_service.os, "replace", lambda src, dst: (swaps.append(dst), real_replace(src, dst))[1])
    _scan_online(tmp_path, monkeypatch)
    assert str(tmp_path / "cache" / "c1.jpg") in swaps
    picture = cv2.imread(str(tmp_path / "cache" / "c1.jpg"))
    assert picture is not None and picture.shape == (288, 352, 3)
    assert [f for f in os.listdir(tmp_path / "cache") if f.endswith(".tmp")] == []


def test_failed_snapshot_write_still_counts(tmp_path, monkeypatch):
    def refuse(src, dst):
        raise PermissionError("file in use")
    monkeypatch.setattr(bma_service.os, "replace", refuse)
    db = _scan_online(tmp_path, monkeypatch)
    assert [c["status"] for c in db.calls] == ["online"]
    assert db.calls[0]["cars"] == 2

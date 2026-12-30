"""An hourly cycle is filed under the day, week and month it counted, not the day it was archived."""
import csv
import os
import sqlite3
import threading
from datetime import datetime


from backend.bma import bma_archive
from backend.bma.bma_archive import CycleArchiver, _period_dt
from backend.bma.bma_db import BmaDatabase


def ts(*args):
    return datetime(*args).timestamp()


def test_cycle_ending_after_midnight_is_previous_day():
    start = ts(2026, 12, 13, 23, 0, 1)
    end = ts(2026, 12, 14, 0, 0, 1)

    dt = _period_dt(int(start), int(end), 3600)

    assert dt.strftime("%Y-%m-%d") == "2026-12-13"


def test_long_gap_uses_last_cycle_length():
    # The server was down for days: only the last hour of the gap is the cycle that counted
    start = ts(2026, 12, 9, 21, 0, 1)
    end = ts(2026, 12, 13, 21, 0, 1)

    dt = _period_dt(int(start), int(end), 3600)

    assert dt == datetime(2026, 12, 13, 20, 30, 1)


def test_archive_rows_use_period_date(tmp_path, monkeypatch):
    db = BmaDatabase(db_path=str(tmp_path / "bma.db"))
    data_dir = str(tmp_path / "data")
    archiver = CycleArchiver(db, data_dir=data_dir, cycle_minutes=60)

    # One camera with one scan in the cycle that ran 23:00:01 -> 00:00:01
    conn = sqlite3.connect(db.db_path)
    conn.execute("INSERT INTO bma_latest (camid, title, road, status, level, acc_cars, acc_total, acc_scans) "
                 "VALUES ('cam1', 'Test cam', 'Test road', 'online', 'free', 3, 3, 1)")
    conn.commit()
    conn.close()
    archiver._set_meta("cycle_started", str(int(ts(2026, 12, 13, 23, 0, 1))))

    monkeypatch.setattr(bma_archive.time, "time", lambda: ts(2026, 12, 14, 0, 0, 1))
    result = archiver.archive_and_reset(auto=True)

    assert result["status"] == "ok"
    conn = sqlite3.connect(db.db_path)
    dates = [r[0] for r in conn.execute("SELECT date FROM bma_cycles").fetchall()]
    months = [r[0] for r in conn.execute("SELECT month FROM bma_cycles").fetchall()]
    archive_ids = [r[0] for r in conn.execute("SELECT archive_id FROM bma_archives").fetchall()]
    conn.close()
    assert dates == ["2026-12-13"]
    assert months == ["2026-12"]
    # The archive log keeps the time it was archived
    assert archive_ids == ["CYC-20261214-000001"]
    assert os.path.isfile(os.path.join(data_dir, "daily", "2026-12-13", "summary.csv"))
    assert not os.path.exists(os.path.join(data_dir, "daily", "2026-12-14"))


def test_archive_reads_and_resets_under_one_lock(tmp_path, monkeypatch):
    # Counts added between the read and the reset would be lost, so both happen under one lock hold
    db = BmaDatabase(db_path=str(tmp_path / "bma.db"))
    archiver = CycleArchiver(db, data_dir=str(tmp_path / "data"), cycle_minutes=60)
    conn = sqlite3.connect(db.db_path)
    conn.execute("INSERT INTO bma_latest (camid, title, road, status, level, acc_cars, acc_total, acc_scans) "
                 "VALUES ('cam1', 'Test cam', 'Test road', 'online', 'free', 3, 3, 1)")
    conn.commit()
    conn.close()
    archiver._set_meta("cycle_started", str(int(ts(2026, 12, 13, 23, 0, 1))))

    seen = []
    real_period_dt = bma_archive._period_dt
    monkeypatch.setattr(bma_archive, "_period_dt", lambda *a: (seen.append(db.lock.locked()), real_period_dt(*a))[1])
    monkeypatch.setattr(bma_archive.time, "time", lambda: ts(2026, 12, 14, 0, 0, 1))
    archiver.archive_and_reset(auto=True)

    assert seen == [True]


def test_rebuild_files_by_stored_date(tmp_path):
    db = BmaDatabase(db_path=str(tmp_path / "bma.db"))
    data_dir = str(tmp_path / "data")
    archiver = CycleArchiver(db, data_dir=data_dir, cycle_minutes=60)

    # An old-style row: archived after midnight, so its stored date is the end day
    conn = sqlite3.connect(db.db_path)
    conn.execute("INSERT INTO bma_cycles (cycle_start, cycle_end, date, week, month, camid, camera_code, title, road, "
                 "district, scans, cars, motorcycles, trucks, total, level) VALUES (?, ?, '2026-12-14', '2026-W51', "
                 "'2026-12', 'cam1', '', 'Test cam', 'Test road', '', 1, 3, 0, 0, 3, 'free')",
                 (int(ts(2026, 12, 13, 23, 0, 1)), int(ts(2026, 12, 14, 0, 0, 1))))
    conn.commit()
    conn.close()

    assert archiver.rebuild_files() == 1

    assert os.path.isfile(os.path.join(data_dir, "daily", "2026-12-14", "Test road.csv"))
    assert not os.path.exists(os.path.join(data_dir, "daily", "2026-12-13"))
    with open(os.path.join(data_dir, "daily", "2026-12-14", "summary.csv"), encoding="utf-8-sig") as f:
        summary = list(csv.reader(f))
    assert summary[1][:2] == ["2026-12-14", "Test road"]


def _seed_cycles(db):
    conn = sqlite3.connect(db.db_path)
    for day in (12, 13):
        for road, total in (("Road A", 100), ("Road B", 40)):
            conn.execute("INSERT INTO bma_cycles (cycle_start, cycle_end, date, week, month, camid, title, road, scans, cars, "
                         "motorcycles, trucks, total, level) VALUES (?, ?, ?, '2026-W51', '2026-12', ?, ?, ?, 1, ?, 0, 0, ?, 'free')",
                         (int(ts(2026, 12, day, 9)), int(ts(2026, 12, day, 10)), f"2026-12-{day}", f"cam-{road}", road, road, total, total))
    conn.commit()
    conn.close()


def _period_files(data_dir):
    out = {}
    for root, _, names in os.walk(data_dir):
        for n in names:
            with open(os.path.join(root, n), encoding="utf-8-sig") as f:
                out[os.path.relpath(os.path.join(root, n), data_dir)] = f.read()
    return out


def test_period_files_and_comparison_do_not_wait_for_the_db_lock(tmp_path, monkeypatch):
    # The scanner and the camera page hold db.lock: the heavy reads must run without it
    db = BmaDatabase(db_path=str(tmp_path / "bma.db"))
    data_dir = str(tmp_path / "data")
    archiver = CycleArchiver(db, data_dir=data_dir, cycle_minutes=60)
    _seed_cycles(db)
    now = datetime(2026, 12, 13, 12, 30)
    monkeypatch.setattr(bma_archive, "datetime", type("Frozen", (datetime,), {"now": classmethod(lambda cls, tz=None: now)}))

    archiver.write_period_files(datetime(2026, 12, 13))
    expected_files = _period_files(data_dir)
    expected_compare = archiver.comparison(period="month")["metrics"]

    results = {}

    def run():
        archiver.write_period_files(datetime(2026, 12, 13))
        results["compare"] = archiver.comparison(period="month")["metrics"]

    with db.lock:
        worker = threading.Thread(target=run)
        worker.start()
        worker.join(timeout=5)
        finished = not worker.is_alive()
    assert finished, "the reads waited for db.lock"
    assert _period_files(data_dir) == expected_files
    assert results["compare"] == expected_compare

"""An hourly cycle is filed under the day, week and month it counted, not the day it was archived."""
import os
import sqlite3
from datetime import datetime

import pytest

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

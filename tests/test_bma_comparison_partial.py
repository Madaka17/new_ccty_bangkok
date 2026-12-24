"""The comparison sets a partial current period against the same part of the previous period."""
import sqlite3
from datetime import datetime, timedelta

from backend.bma import bma_archive
from backend.bma.bma_archive import CycleArchiver
from backend.bma.bma_db import BmaDatabase


def freeze_now(monkeypatch, now):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(bma_archive, "datetime", Frozen)


def add_cycle(db, end, road, total):
    """One archived cycle that ended at `end`, filed under the day, week and month it counted (as the archiver does)."""
    mid = end - timedelta(minutes=30)
    conn = sqlite3.connect(db.db_path)
    conn.execute("INSERT INTO bma_cycles (cycle_start, cycle_end, date, week, month, camid, title, road, scans, cars, "
                 "motorcycles, trucks, total, level) VALUES (?, ?, ?, ?, ?, ?, 'cam', ?, 1, ?, 0, 0, ?, 'free')",
                 (int((end - timedelta(hours=1)).timestamp()), int(end.timestamp()), mid.strftime("%Y-%m-%d"),
                  mid.strftime("%G-W%V"), mid.strftime("%Y-%m"), road, road, total, total))
    conn.commit()
    conn.close()


def make(tmp_path):
    db = BmaDatabase(db_path=str(tmp_path / "bma.db"))
    return db, CycleArchiver(db, data_dir=str(tmp_path / "data"), cycle_minutes=60)


def at(*args):
    return datetime(*args)


def test_noon_compares_with_the_same_hours_of_yesterday(tmp_path, monkeypatch):
    db, archiver = make(tmp_path)
    freeze_now(monkeypatch, at(2026, 12, 24, 12, 30))
    for h in range(1, 25):   # yesterday: a cycle every hour, 100 vehicles each
        add_cycle(db, at(2026, 12, 23) + timedelta(hours=h, seconds=1), "Road A", 100)
    for h in range(1, 13):   # today until noon: the same traffic
        add_cycle(db, at(2026, 12, 24) + timedelta(hours=h, seconds=1), "Road A", 100)

    result = archiver.comparison(period="day")

    m = result["metrics"]
    assert m["current_total"] == 1200
    assert m["previous_total"] == 1200   # not the whole of yesterday (2400)
    assert m["diff_pct"] == 0.0
    assert result["prev_label"] == "เมื่อวาน ถึงเวลาเดียวกัน"
    assert len(result["chart_data"]) == 2   # the chart keeps whole periods


def test_just_after_midnight_has_no_current_cycle(tmp_path, monkeypatch):
    db, archiver = make(tmp_path)
    freeze_now(monkeypatch, at(2026, 12, 24, 0, 10))
    for h in range(1, 25):   # yesterday, including the cycle that ends at midnight
        add_cycle(db, at(2026, 12, 23) + timedelta(hours=h, seconds=1), "Road A", 100)

    m = archiver.comparison(period="day")["metrics"]

    assert m["current_total"] is None
    assert m["previous_total"] is None
    assert m["diff"] is None
    assert m["diff_pct"] is None


def test_partial_month_is_not_cut_short_by_a_shorter_previous_month(tmp_path, monkeypatch):
    db, archiver = make(tmp_path)
    freeze_now(monkeypatch, at(2027, 3, 31, 12, 30))   # 30.5 days into March, February has 28
    for d in range(1, 29):
        add_cycle(db, at(2027, 2, d, 6) + timedelta(seconds=1), "Road A", 100)
        add_cycle(db, at(2027, 2, d, 20) + timedelta(seconds=1), "Road A", 100)
    for d in range(1, 32):
        add_cycle(db, at(2027, 3, d, 12) + timedelta(seconds=1), "Road A", 100)

    result = archiver.comparison(period="month")

    assert result["previous_key"] == "2027-02"
    assert result["metrics"]["previous_total"] == 5600   # all of February
    assert result["metrics"]["current_total"] == 3100
    assert result["prev_label"] == "เดือนที่แล้ว ถึงเวลาเดียวกัน"


def test_road_missing_today_has_no_comparison(tmp_path, monkeypatch):
    db, archiver = make(tmp_path)
    freeze_now(monkeypatch, at(2026, 12, 24, 12, 30))
    add_cycle(db, at(2026, 12, 23, 10, 0, 1), "Road A", 100)
    add_cycle(db, at(2026, 12, 23, 10, 0, 1), "Road B", 50)
    add_cycle(db, at(2026, 12, 24, 12, 0, 1), "Road A", 80)

    rows = {r["road"]: r for r in archiver.comparison(period="day")["road_comparisons"]}

    assert rows["Road B"]["current_volume"] is None
    assert rows["Road B"]["previous_volume"] == 50
    assert rows["Road B"]["diff"] is None
    assert rows["Road B"]["diff_pct"] is None
    assert rows["Road A"]["diff"] == 80 - 100


def test_no_current_cycle_has_no_vehicle_types(tmp_path, monkeypatch):
    db, archiver = make(tmp_path)
    freeze_now(monkeypatch, at(2026, 12, 24, 0, 10))
    add_cycle(db, at(2026, 12, 23, 10, 0, 1), "Road A", 100)

    m = archiver.comparison(period="day")["metrics"]

    assert m["current_cars"] is None and m["current_motos"] is None and m["current_trucks"] is None


def test_road_without_current_row_has_no_vehicle_types(tmp_path, monkeypatch):
    db, archiver = make(tmp_path)
    freeze_now(monkeypatch, at(2026, 12, 24, 12, 30))
    add_cycle(db, at(2026, 12, 23, 10, 0, 1), "Road B", 50)
    add_cycle(db, at(2026, 12, 24, 12, 0, 1), "Road A", 80)

    row = {r["road"]: r for r in archiver.comparison(period="day")["road_comparisons"]}["Road B"]

    assert row["cars"] is None and row["motorcycles"] is None and row["trucks"] is None and row["avg_per_scan"] is None

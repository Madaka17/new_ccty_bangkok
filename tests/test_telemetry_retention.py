"""Old view rows are pruned, but the all-time visitor total and the counting-since date do not change."""
import sqlite3
import time

from backend.core.telemetry_service import Telemetry

A = "browser-aaaaaaaa"    # has an old view and a recent view
B = "browser-bbbbbbbb"    # has only old views
C = "browser-cccccccc"    # only an old session row, no views
DAY = 86400


def _seed(t, now):
    old = now - 100 * DAY
    with t.lock:
        t.conn.executemany("INSERT INTO views VALUES (?, ?, ?)", [
            (old, A, "dashboard"),
            (old + 60, B, "map"),
            (old + 120, B, "map"),
            (now - 60, A, "water"),
        ])
        t.conn.execute("INSERT INTO sessions VALUES (?, ?, ?)", (C, old, "map"))
        t.conn.commit()


def _count(t, sql, *args):
    with t.lock:
        return t.conn.execute(sql, args).fetchone()[0]


def test_old_views_and_session_are_pruned_and_totals_kept(tmp_path):
    t = Telemetry(str(tmp_path / "t.db"))
    now = int(time.time())
    _seed(t, now)
    before = t.stats()

    assert t.view(A, "dashboard") is True            # first view after start triggers the prune

    cutoff = now - 90 * DAY
    assert _count(t, "SELECT COUNT(*) FROM views WHERE ts < ?", cutoff) == 0
    assert _count(t, "SELECT COUNT(*) FROM views WHERE ts >= ?", cutoff) == 2   # the recent water view and the new one
    assert _count(t, "SELECT COUNT(*) FROM sessions WHERE sid = ?", C) == 0
    assert _count(t, "SELECT COUNT(*) FROM sessions WHERE sid = ?", A) == 1
    assert _count(t, "SELECT COUNT(*) FROM visitors") == 2
    assert _count(t, "SELECT first_ts FROM visitors WHERE sid = ?", B) == now - 100 * DAY + 60

    after = t.stats()
    assert after["visitors_total"] == before["visitors_total"] == 2
    assert after["counting_since"] == before["counting_since"] == now - 100 * DAY


def test_failing_delete_keeps_every_old_view(tmp_path):
    t = Telemetry(str(tmp_path / "t.db"))
    now = int(time.time())
    _seed(t, now)
    with t.lock:
        t.conn.execute("CREATE TRIGGER no_delete BEFORE DELETE ON views BEGIN SELECT RAISE(ABORT, 'x'); END")
        t.conn.commit()

    assert t.view(A, "dashboard") is True            # a failed prune must not fail the view

    assert _count(t, "SELECT COUNT(*) FROM views") == 5   # 4 seeded + the new view, nothing lost
    assert _count(t, "SELECT COUNT(*) FROM visitors") == 0
    assert t._pruned >= now                          # not retried on every view


def test_a_clock_that_jumped_ahead_deletes_nothing(tmp_path, monkeypatch):
    from backend.core import telemetry_service

    t = Telemetry(str(tmp_path / "t.db"))
    assert t.view("session-1", "map")
    real = telemetry_service.time.time
    monkeypatch.setattr(telemetry_service.time, "time", lambda: real() + 365 * 86400)
    assert t.view("session-2", "map")
    assert t.conn.execute("SELECT COUNT(*) FROM views WHERE sid = 'session-1'").fetchone()[0] == 1

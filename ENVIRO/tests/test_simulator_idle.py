"""The simulator alerts only for a quake someone started, and a stopped one stays stopped."""
import pytest

from server import db as dbmod
from server import signal as dsp
from server import simulator


@pytest.fixture
def sim(temp_db, monkeypatch):
    alerts = []
    monkeypatch.setattr(simulator.telegram_notify, "notify_alert", lambda event, is_new: alerts.append(event["id"]))
    monkeypatch.setattr(simulator.world_quakes, "find_corroborating_quake", lambda *a, **k: None)
    s = simulator.Simulator(lambda message: None)
    s.alerts = alerts
    return s


def _run(sim, seconds):
    for _ in range(int(seconds * dsp.SAMPLE_RATE_HZ)):
        sim.tick()


def _events():
    conn = dbmod.get_conn()
    try:
        return conn.execute("SELECT COUNT(*) c FROM events").fetchone()["c"]
    finally:
        conn.close()


def _start(sim):
    sim.trigger_manual_quake(18.8, 99.0, 6.0, "test", "test fault", "เชียงใหม่")


def test_no_quake_by_itself_after_a_start(sim):
    _run(sim, 45)
    assert _events() == 0 and sim.alerts == []


def test_a_started_quake_is_declared_and_a_stopped_one_does_not_come_back(sim):
    _start(sim)
    _run(sim, 30)
    assert _events() == 1 and sim.alerts
    assert sim.clear_active_event() is True
    sim.alerts.clear()
    _run(sim, 30)
    assert _events() == 1 and sim.alerts == []
    assert sim.clear_active_event() is False


def test_a_quake_stopped_before_it_starts_never_comes(sim):
    _start(sim)
    assert sim.clear_active_event() is True
    _run(sim, 45)
    assert _events() == 0

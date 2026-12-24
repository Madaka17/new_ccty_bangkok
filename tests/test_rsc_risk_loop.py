"""One loop rebuilds the camera risk: every 6 hours, 10 minutes after a failure; a failed rebuild keeps the last good data."""
import pytest

from backend.traffic import rsc_service


class Stop(Exception):
    pass


def run_loop_once(monkeypatch, status):
    """Run _risk_loop until its first sleep; return the sleep time and the build calls."""
    calls, sleeps = [], []

    def fake_build(cameras, years=None, radius_m=None, force=False, background=True):
        calls.append((years, background))
        rsc_service._risk["status"] = status
        return rsc_service.risk_status()

    def fake_sleep(seconds):
        sleeps.append(seconds)
        raise Stop

    monkeypatch.setattr(rsc_service, "build_camera_risk", fake_build)
    monkeypatch.setattr(rsc_service.time, "sleep", fake_sleep)
    with pytest.raises(Stop):
        rsc_service._risk_loop([])
    return sleeps[0], calls


def test_rebuild_every_six_hours_after_success(monkeypatch):
    sleep, calls = run_loop_once(monkeypatch, "ready")

    assert sleep == 6 * 3600
    assert calls == [(None, False)]   # years are worked out by the build, on every run


def test_retry_after_ten_minutes_on_failure(monkeypatch):
    sleep, _ = run_loop_once(monkeypatch, "error")

    assert sleep == 600


def test_failed_build_keeps_last_good_points_and_rows(monkeypatch):
    point = {"lat": 13.7, "lon": 100.5, "date": "2026-01-01", "dead": 0, "injured": 0, "place": "x", "district": "y"}
    monkeypatch.setitem(rsc_service._risk, "points", [point])
    monkeypatch.setitem(rsc_service._risk, "cameras", [{"camid": "1"}])
    monkeypatch.setattr(rsc_service, "_district_codes", lambda: (_ for _ in ()).throw(OSError("down")))

    rsc_service._build([], [2026], rsc_service.RADIUS_M, False)

    assert rsc_service._risk["status"] == "error"
    assert rsc_service._risk["points"] == [point]
    assert rsc_service._risk["cameras"] == [{"camid": "1"}]

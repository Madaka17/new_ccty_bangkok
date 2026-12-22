"""get_summary(force=True) is public (?refresh=true): a forced call reuses a summary younger than REFRESH_MIN_AGE."""
import time

import pytest

from backend.traffic import analytics_service


@pytest.fixture
def builds(monkeypatch):
    calls = []

    def fake_build():
        calls.append(1)
        return {"generated_at": len(calls)}

    monkeypatch.setattr(analytics_service, "_build", fake_build)
    monkeypatch.setattr(analytics_service, "_cache", {"ts": 0, "data": None})
    return calls


def test_two_forced_calls_in_a_row_build_once(builds):
    first = analytics_service.get_summary(force=True)
    second = analytics_service.get_summary(force=True)
    assert len(builds) == 1
    assert second is first


def test_forced_call_rebuilds_only_when_summary_is_older_than_refresh_min_age(builds, monkeypatch):
    monkeypatch.setattr(analytics_service, "_cache", {"ts": time.time() - 11, "data": {"old": True}})
    analytics_service.get_summary(force=False)     # younger than SUMMARY_TTL: no build
    assert builds == []
    analytics_service.get_summary(force=True)      # 11 s old, past REFRESH_MIN_AGE: builds
    assert len(builds) == 1

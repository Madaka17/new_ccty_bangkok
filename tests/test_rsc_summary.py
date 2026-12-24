"""rsc_service.get_summary: old data is answered at once while one background refresh runs; with no data, concurrent
callers share one fetch; a failed refresh keeps the old data; a corrupt cache file counts as no cache.
The network fetch is replaced by a fake; the cache file lives in tmp_path."""
import json
import os
import threading
import time

import pytest

from backend.traffic import rsc_service as rsc

OLD = {"districts": [], "source": "old"}
NEW = {"districts": [], "source": "new"}


@pytest.fixture
def cache(monkeypatch, tmp_path):
    monkeypatch.setattr(rsc, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(rsc, "SUMMARY_CACHE_FILE", str(tmp_path / "summary.json"))
    monkeypatch.setattr(rsc, "_camera_load_by_district", lambda: {})
    monkeypatch.setattr(rsc, "_refreshing", False)
    monkeypatch.setattr(rsc, "_failed_at", None)
    monkeypatch.setitem(rsc._summary_cache, "data", None)
    monkeypatch.setitem(rsc._summary_cache, "ts", 0)
    return tmp_path


def wait_until(cond, limit=5.0):
    end = time.time() + limit
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_fresh_memory_is_returned_without_a_fetch(cache, monkeypatch):
    rsc._summary_cache.update(ts=time.time(), data=OLD)
    monkeypatch.setattr(rsc, "_fetch_aggregates", lambda: pytest.fail("no fetch expected"))
    assert rsc.get_summary() is OLD


def test_stale_data_is_returned_at_once_and_only_one_refresh_runs(cache, monkeypatch):
    rsc._summary_cache.update(ts=time.time() - rsc.SUMMARY_TTL - 1, data=OLD)
    gate, calls = threading.Event(), []

    def slow_fetch():
        calls.append(1)
        gate.wait(5)
        return NEW

    monkeypatch.setattr(rsc, "_fetch_aggregates", slow_fetch)
    results = [rsc.get_summary() for _ in range(3)]      # the refresh is still blocked: no waiting
    assert all(r is OLD for r in results)
    assert wait_until(lambda: len(calls) == 1)
    gate.set()
    assert wait_until(lambda: not rsc._refreshing)
    assert len(calls) == 1
    assert rsc.get_summary()["source"] == "new"


def test_failed_refresh_keeps_the_old_data(cache, monkeypatch, capsys):
    rsc._summary_cache.update(ts=time.time() - rsc.SUMMARY_TTL - 1, data=OLD)

    def failing_fetch():
        raise RuntimeError("500 from RSC")

    monkeypatch.setattr(rsc, "_fetch_aggregates", failing_fetch)
    assert rsc.get_summary() is OLD
    assert wait_until(lambda: not rsc._refreshing)
    assert rsc.get_summary() is OLD
    assert time.time() - rsc._summary_cache["ts"] < 5          # retried only after SUMMARY_TTL
    assert "keeping the data from before" in capsys.readouterr().out


def test_no_data_concurrent_callers_share_one_fetch(cache, monkeypatch):
    calls = []

    def slow_fetch():
        calls.append(1)
        time.sleep(0.2)
        return NEW

    monkeypatch.setattr(rsc, "_fetch_aggregates", slow_fetch)
    out = []
    threads = [threading.Thread(target=lambda: out.append(rsc.get_summary())) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(calls) == 1
    assert len(out) == 5 and all(r["source"] == "new" for r in out)


def test_no_data_and_a_failed_fetch_raises(cache, monkeypatch):
    def failing_fetch():
        raise RuntimeError("down")

    monkeypatch.setattr(rsc, "_fetch_aggregates", failing_fetch)
    with pytest.raises(RuntimeError):
        rsc.get_summary()


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", "null"])
def test_a_corrupt_cache_file_counts_as_no_cache(cache, monkeypatch, content):
    (cache / "summary.json").write_text(content, encoding="utf-8")
    monkeypatch.setattr(rsc, "_fetch_aggregates", lambda: NEW)
    assert rsc.get_summary()["source"] == "new"


def test_disk_cache_is_used_whatever_its_age_and_refreshed_in_background(cache, monkeypatch):
    f = cache / "summary.json"
    f.write_text(json.dumps({"districts": [], "source": "disk"}), encoding="utf-8")
    old = time.time() - 10 * rsc.SUMMARY_TTL
    os.utime(f, (old, old))
    calls = []
    monkeypatch.setattr(rsc, "_fetch_aggregates", lambda: calls.append(1) or NEW)
    assert rsc.get_summary()["source"] == "disk"
    assert wait_until(lambda: not rsc._refreshing and calls)
    assert rsc.get_summary()["source"] == "new"


def test_callers_queued_behind_a_failed_fetch_do_not_repeat_it(cache, monkeypatch):
    calls, errors = [], []

    def down():
        calls.append(1)
        time.sleep(0.2)
        raise OSError("down")

    def ask():
        try:
            rsc.get_summary()
        except Exception as e:
            errors.append(e)

    monkeypatch.setattr(rsc, "_fetch_aggregates", down)
    threads = [threading.Thread(target=ask) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(5) for t in threads]
    assert len(calls) == 1 and len(errors) == 8
    monkeypatch.setattr(rsc, "_failed_at", time.monotonic() - rsc.FETCH_RETRY_S - 1)   # later: asked again
    monkeypatch.setattr(rsc, "_fetch_aggregates", lambda: dict(NEW))
    assert rsc.get_summary()["source"] == "new"


def test_points_geojson_is_gone():
    """The 23 MB whole-country GeoJSON had no caller: its builder is removed with its route."""
    assert not hasattr(rsc, "get_points_geojson")

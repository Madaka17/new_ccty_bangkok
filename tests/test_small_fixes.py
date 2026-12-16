"""Small backend fixes: BMA scan errors reach the log, incident snapshot ids cannot leave their folder."""
import threading
import time

import pytest

from backend.bma import bma_service, bma_site
from backend.vision import incident_service


def _incidents(snapshot_dir):
    m = incident_service.IncidentManager.__new__(incident_service.IncidentManager)
    m.snapshot_dir = str(snapshot_dir)
    return m


def test_incident_snapshot_path_rejects_traversal(tmp_path):
    snap = tmp_path / "snap"
    (snap / "a").mkdir(parents=True)
    (snap / "a" / "b.jpg").write_bytes(b"x")          # would be found by "a/b" if it were joined
    (tmp_path / "outside.jpg").write_bytes(b"x")      # would be found by "..\\outside"
    m = _incidents(snap)
    assert m.snapshot_path("a/b") is None
    assert m.snapshot_path("..\\outside") is None
    assert m.snapshot_path("../outside") is None


def test_incident_snapshot_path_finds_normal_id(tmp_path):
    (tmp_path / "1234-1700000000.jpg").write_bytes(b"x")
    assert _incidents(tmp_path).snapshot_path("1234-1700000000") == str(tmp_path / "1234-1700000000.jpg")


def _scanner():
    s = bma_service.BmaScanner.__new__(bma_service.BmaScanner)
    s.is_scanning = False
    s.scan_interval = 180
    s._last_tick_error = None
    return s


def test_bma_loop_logs_start_scan_error(capsys, monkeypatch):
    s = _scanner()

    def boom():
        raise RuntimeError("boom")

    monkeypatch.setattr(s, "start_scan", boom)
    last = s._scan_tick(0.0)
    out = capsys.readouterr().out
    assert "[BMA]" in out and "boom" in out
    assert last > 0.0   # the cycle was due, so the tick counts it as started

    s._scan_tick(0.0)   # same error again: stays quiet
    assert capsys.readouterr().out == ""


def test_bma_tick_does_nothing_before_interval(monkeypatch):
    s = _scanner()
    calls = []
    monkeypatch.setattr(s, "start_scan", lambda: calls.append(1))
    now = time.time()
    assert s._scan_tick(now) == now
    assert calls == []


def test_bma_cycle_reports_failed_cameras(capsys, monkeypatch):
    s = bma_service.BmaScanner.__new__(bma_service.BmaScanner)

    class _Session:
        def fetch_snapshot(self, camid, timeout=7.0):
            raise RuntimeError("net down")

    class _Db:
        def get_all_latest(self):
            return []

    class _Archiver:
        def write_live_snapshot(self, rows):
            pass

    monkeypatch.setattr(bma_site, "failover", lambda: False)
    s.cameras = [{"camid": "c1"}, {"camid": "c2"}]
    s.session = _Session()
    s.db = _Db()
    s.archiver = _Archiver()
    s.download_workers = 2
    s.lock = threading.Lock()
    s.current_index = 0
    s.cycle_count = 0
    s.is_scanning = True
    s.last_scan_duration = 0.0
    s.last_scan_time = None
    s._frame_ids = {}
    s._last_fresh = None
    s.source = {}
    s.flood = s.helmet = s.wrongway = None
    s._run_scan_cycle()
    out = capsys.readouterr().out
    assert "[BMA] 2 cameras failed this cycle, first: net down" in out


def test_bma_cycle_error_clears_is_scanning(capsys, monkeypatch):
    s = bma_service.BmaScanner.__new__(bma_service.BmaScanner)
    s.cameras = [{"camid": "c1"}]
    s.download_workers = 2
    s.is_scanning = True
    s.cycle_count = 0
    s.last_scan_time = None
    s.current_index = 0
    s.last_scan_duration = 0.0

    def boom(*args, **kwargs):
        raise RuntimeError("no threads")

    monkeypatch.setattr(bma_service, "ThreadPoolExecutor", boom)
    s._run_scan_cycle()
    assert s.is_scanning is False
    assert s.cycle_count == 0 and s.last_scan_time is None   # /healthz goes stale instead of lying
    assert "scan cycle failed: no threads" in capsys.readouterr().out


def test_start_scan_thread_failure_clears_is_scanning(monkeypatch):
    s = bma_service.BmaScanner.__new__(bma_service.BmaScanner)
    s.fetch_enabled = True
    s.lock = threading.Lock()
    s.is_scanning = False
    s.current_index = 0
    s.total_cameras = 0

    class _NoThread(threading.Thread):
        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(bma_service.threading, "Thread", _NoThread)
    with pytest.raises(RuntimeError):
        s.start_scan()
    assert s.is_scanning is False


def test_incident_blank_keys_mean_no_vision_provider(monkeypatch):
    # The test launcher blanks every AI key with " " to keep the test server off the paid providers
    monkeypatch.setattr(incident_service, "VISION_AGENT", "none")
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.setenv(name, " ")
    monkeypatch.setattr(incident_service.os.path, "exists", lambda p: False)
    assert incident_service.IncidentManager._client() == (None, None)

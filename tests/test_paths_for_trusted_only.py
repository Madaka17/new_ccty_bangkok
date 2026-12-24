"""Server paths and file names reach only trusted callers (the operator's network or the admin token)."""
import importlib
import queue
import sys
import time
import types
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.bma.bma_archive import public_comparison
from backend.core import access_guard, response_cache

TRUSTED = {"x-admin-token": "secret"}


@pytest.fixture
def services_stub(monkeypatch):
    before = set(sys.modules)
    stub = types.ModuleType("backend.services")
    stub.__getattr__ = lambda attr: MagicMock(name=attr)
    monkeypatch.setitem(sys.modules, "backend.services", stub)
    monkeypatch.setattr(access_guard, "ADMIN_TOKEN", "secret")
    yield stub
    for name in set(sys.modules) - before:
        if name.startswith("backend.api."):
            sys.modules.pop(name, None)


class _Scanner:
    def __init__(self, status=None, comparison=None, files=None):
        self._status, self._comparison, self._files = status or {}, comparison, files

    def get_status(self):
        return {"last_scan_time": datetime.fromtimestamp(time.time() - 60).strftime("%Y-%m-%d %H:%M:%S"),
                "cycle_count": 3, "is_scanning": False, "source": "test"}

    def get_comparison(self, period="day", trusted=True):
        return self._comparison if trusted else public_comparison(self._comparison)

    archiver = None


FILES = {"path": "D:\\Data", "exists": True, "total_files": 2, "root_files": ["secret.csv"],
         "folders": {"daily": {"count": 2, "latest": ["2026-12-23", "2026-12-24"]}}}
CYCLE = {"data_dir": "D:\\Data", "cycle_minutes": 60, "cycle_started": 1, "next_reset": 2, "cycle": {"total": 5},
         "last_error": "cannot write D:\\Data\\roads\\x.csv"}


@pytest.fixture
def system(services_stub, monkeypatch, tmp_path):
    module = importlib.import_module("backend.api.system")
    (tmp_path / "vehicle_counts.db").write_bytes(b"")
    monkeypatch.setattr(module, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(module, "bma_scanner", _Scanner())
    monkeypatch.setattr(module, "detector", SimpleNamespace(get_stats=lambda: {"fps": 1}))
    monkeypatch.setattr(module, "helmet", SimpleNamespace(status=lambda: {}))
    monkeypatch.setattr(module, "wrongway", SimpleNamespace(enabled=lambda: False, _queue=queue.Queue()))
    monkeypatch.setattr(module, "gpu_memory", lambda: None)
    monkeypatch.setattr(module, "SERVER_START", time.time() - 10_000)
    return module


@pytest.fixture
def bma(services_stub, monkeypatch):
    module = importlib.import_module("backend.api.bma")
    monkeypatch.setattr(response_cache, "_cache", response_cache.ResponseCache())
    monkeypatch.setattr(module, "bma_scanner", _Scanner(comparison={"period": "day", "cycle": dict(CYCLE), "drive_d": dict(FILES),
                                                                    "metrics": {"current_total": 5}}))
    return module


def client(module):
    app = FastAPI()
    app.include_router(module.router)
    return TestClient(app)


def test_health_hides_paths_from_untrusted(system):
    body = client(system).get("/api/health").json()

    assert "path" not in body["data_disk"]
    assert "data_dir" not in body["instance"]
    assert "free_gb" in body["data_disk"] and body["instance"]["port"] is not None


def test_health_shows_paths_to_trusted(system):
    body = client(system).get("/api/health", headers=TRUSTED).json()

    assert body["data_disk"]["path"]
    assert body["instance"]["data_dir"]


def test_comparison_hides_paths_from_untrusted(bma):
    body = client(bma).get("/api/bma/comparison?period=day").json()

    assert "data_dir" not in body["cycle"]
    assert body["cycle"]["last_error"] is True          # the page only checks that there was an error
    assert "path" not in body["drive_d"] and "root_files" not in body["drive_d"]
    assert body["drive_d"]["folders"] == {"daily": {"count": 2}}
    assert body["metrics"]["current_total"] == 5


def test_comparison_shows_paths_to_trusted(bma):
    body = client(bma).get("/api/bma/comparison?period=day", headers=TRUSTED).json()

    assert body["cycle"]["data_dir"] == "D:\\Data"
    assert body["drive_d"]["root_files"] == ["secret.csv"]


def test_drive_d_status_hides_names_from_untrusted(bma, monkeypatch):
    monkeypatch.setattr(bma.bma_scanner, "archiver", SimpleNamespace(files_status=lambda: dict(FILES)), raising=False)

    body = client(bma).get("/api/bma/drive_d_status").json()

    assert "path" not in body and "root_files" not in body
    assert body["folders"] == {"daily": {"count": 2}}
    assert body["total_files"] == 2

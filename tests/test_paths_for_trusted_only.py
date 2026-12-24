"""Server paths, file names and error text reach only trusted callers (the operator's network or the admin token)."""
import importlib
import os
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

from backend.bma.bma_archive import CycleArchiver
from backend.bma.bma_db import BmaDatabase
from backend.bma.bma_service import BmaScanner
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
    def __init__(self):
        self.last = datetime.fromtimestamp(time.time() - 60).strftime("%Y-%m-%d %H:%M:%S")

    def get_status(self):
        return {"last_scan_time": self.last, "cycle_count": 3, "is_scanning": False, "source": "test"}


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
def bma(services_stub, monkeypatch, tmp_path):
    """The api module with the real BmaScanner methods, run on a stand-in that holds a real archiver."""
    module = importlib.import_module("backend.api.bma")
    monkeypatch.setattr(response_cache, "_cache", response_cache.ResponseCache())
    data_dir = tmp_path / "D"
    (data_dir / "daily" / "2026-12-24").mkdir(parents=True)
    (data_dir / "daily" / "2026-12-24" / "Road A.csv").write_text("x", encoding="utf-8")
    (data_dir / "secret.csv").write_text("x", encoding="utf-8")
    archiver = CycleArchiver(BmaDatabase(db_path=str(tmp_path / "bma.db")), data_dir=str(data_dir), cycle_minutes=60)
    archiver.last_error = f"cannot write {data_dir}\\roads\\x.csv"
    scanner = SimpleNamespace(archiver=archiver, get_comparison=lambda **kw: BmaScanner.get_comparison(scanner, **kw),
                              get_cycle_status=lambda **kw: BmaScanner.get_cycle_status(scanner, **kw))
    monkeypatch.setattr(module, "bma_scanner", scanner)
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


def test_cycle_hides_folder_and_error_text_from_untrusted(bma):
    body = client(bma).get("/api/bma/cycle").json()

    assert "data_dir" not in body
    assert body["last_error"] is True
    assert "cycle_minutes" in body and "cycle" in body


def test_cycle_shows_everything_to_trusted_and_is_cached_apart(bma):
    c = client(bma)
    hidden = c.get("/api/bma/cycle").json()
    shown = c.get("/api/bma/cycle", headers=TRUSTED).json()

    assert "data_dir" not in hidden
    assert shown["data_dir"] and "\\roads\\x.csv" in shown["last_error"]


def test_comparison_hides_paths_from_untrusted(bma):
    body = client(bma).get("/api/bma/comparison?period=day").json()

    assert "data_dir" not in body["cycle"]
    assert body["cycle"]["last_error"] is True          # the page only checks that there was an error
    assert "path" not in body["drive_d"] and "root_files" not in body["drive_d"]
    assert body["drive_d"]["folders"]["daily"] == {"count": 1}
    assert "latest" not in body["drive_d"]["folders"]["daily"]


def test_comparison_shows_paths_to_trusted(bma):
    body = client(bma).get("/api/bma/comparison?period=day", headers=TRUSTED).json()

    assert body["cycle"]["data_dir"]
    assert body["drive_d"]["root_files"] == ["secret.csv"]


def test_drive_d_status_hides_names_from_untrusted(bma):
    body = client(bma).get("/api/bma/drive_d_status").json()

    assert "path" not in body and "root_files" not in body
    assert body["folders"]["daily"] == {"count": 1}
    assert "latest" not in body["folders"]["daily"]
    assert body["total_files"] == 1


def test_archive_folder_reaches_only_trusted_callers(services_stub):
    body = {"archive_dir": "/srv/archive", "archive_ok": True}
    fake = SimpleNamespace(status=lambda **kw: body, recent=lambda **kw: body)
    services_stub.helmet = services_stub.wrongway = services_stub.violations = fake
    app = FastAPI()
    for name in ("patrols", "live_ai"):
        app.include_router(importlib.import_module(f"backend.api.{name}").router)
    c = TestClient(app, client=("198.51.100.7", 5000))
    for path in ("/api/helmet/status", "/api/wrongway/status", "/api/ai/violations", "/api/ai/violations/status"):
        assert c.get(path).json() == {"archive_dir": "", "archive_ok": True}, path
        assert c.get(path, headers=TRUSTED).json() == body, path

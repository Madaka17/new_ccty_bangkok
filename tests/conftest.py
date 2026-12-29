import importlib.abc
import os
import socket
import sys

# Make the backend package importable from the project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

# Read when helmet_service is imported; load_dotenv() does not replace a name that is already set. The test
# server's .env turns the two-step helmet check on.
os.environ["HELMET_LLM_MODEL"] = ""


class _NoRealServices(importlib.abc.MetaPathFinder):
    """The real backend.services starts the BMA scanner on import: a test run would then fetch hundreds of camera
    pictures, from the same public IP as production. Tests put a stub in sys.modules before importing a router."""

    def find_spec(self, name, path=None, target=None):
        if name == "backend.services":
            raise ImportError("tests must stub backend.services: the real one starts scanning the BMA cameras")
        return None


sys.meta_path.insert(0, _NoRealServices())

_connect = socket.socket.connect


def _local_connect(self, address):
    """Tests never leave this machine, background threads included."""
    host = address[0] if isinstance(address, tuple) else None
    if host is not None and host != "localhost" and not host.startswith("127.") and host != "::1":
        raise OSError(f"tests must not use the network: {host}")
    return _connect(self, address)


socket.socket.connect = _local_connect

# Per-machine switches (the Pi's .env sets them). A module that calls load_dotenv() during a test would leak
# them into every later test, so each test starts without them; a test that needs one sets it with monkeypatch.
MACHINE_ENV = ("AI_WORKER_URL", "AI_WORKER_TOKEN", "AI_LIVE_WORKER_URL", "AI_LIVE_WORKER_TOKEN", "AI_LIVE_MODEL",
               "YOLO_ALLOWED", "BMA_FETCH")


@pytest.fixture(autouse=True)
def _no_machine_env(monkeypatch):
    for name in MACHINE_ENV:
        monkeypatch.delenv(name, raising=False)
    yield
    for name in MACHINE_ENV:
        os.environ.pop(name, None)

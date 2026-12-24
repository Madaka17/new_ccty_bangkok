"""Which camera the live AI starts on at boot: the one the operator last chose (remember_live_camera), else the first
one that answers, else the first with a stream (camera_health.pick_live_camera).

backend.services is read with ast and only the needed functions run, because importing it loads YOLO and starts threads.
backend.api.live_ai is imported with a stub backend.services."""
import ast
import json
import os
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend.core.atomic_file import write_json_atomic
from backend.vision.camera_health import pick_live_camera

SERVICES = Path(__file__).resolve().parent.parent / "backend" / "services.py"
SERVICE_FUNCS = {"remember_live_camera", "_remembered_live_camera", "_start_live_camera"}


def test_online_camera_is_preferred_over_an_earlier_offline_one():
    cams = [{"camid": "DOHBHS0016", "hls_url": "https://a/broken.m3u8"},
            {"camid": "DOH0002", "hls_url": "https://b/ok.m3u8"}]
    status = {"DOHBHS0016": "offline", "DOH0002": "online"}
    assert pick_live_camera(cams, status)["camid"] == "DOH0002"


def test_falls_back_to_the_first_camera_with_a_stream_when_none_is_online():
    cams = [{"camid": "A", "hls_url": "https://a/x.m3u8"},
            {"camid": "B", "vdourl": "https://b/mjpg"}]
    status = {"A": "offline", "B": "offline"}
    assert pick_live_camera(cams, status)["camid"] == "A"


def test_falls_back_when_status_is_empty():
    cams = [{"camid": "A", "hls_url": "https://a/x.m3u8"}]
    assert pick_live_camera(cams, {})["camid"] == "A"


def test_cameras_without_a_stream_url_are_skipped():
    cams = [{"camid": "NOURL"},
            {"camid": "EMPTY", "hls_url": "", "vdourl": ""},
            {"camid": "OK", "vdourl": "https://c/mjpg"}]
    status = {"NOURL": "online", "EMPTY": "online", "OK": "offline"}
    assert pick_live_camera(cams, status)["camid"] == "OK"


def test_an_online_camera_without_a_url_is_not_picked():
    cams = [{"camid": "NOURL"}, {"camid": "OK", "hls_url": "https://c/x.m3u8"}]
    assert pick_live_camera(cams, {"NOURL": "online"})["camid"] == "OK"


def test_nothing_with_a_stream_returns_none():
    assert pick_live_camera([{"camid": "X"}], {"X": "online"}) is None
    assert pick_live_camera([], {}) is None


# --- preferred camera (the one the operator chose last) ---

CAMS = [{"camid": "A", "hls_url": "https://a/x.m3u8"}, {"camid": "B", "hls_url": "https://b/x.m3u8"}]


def test_preferred_online_wins_over_an_earlier_online_one():
    assert pick_live_camera(CAMS, {"A": "online", "B": "online"}, preferred="B")["camid"] == "B"


def test_preferred_with_no_status_is_used():
    assert pick_live_camera(CAMS, {"A": "online"}, preferred="B")["camid"] == "B"


def test_preferred_offline_falls_back():
    assert pick_live_camera(CAMS, {"A": "online", "B": "offline"}, preferred="B")["camid"] == "A"


def test_preferred_unknown_falls_back():
    assert pick_live_camera(CAMS, {"A": "online"}, preferred="ZZZ")["camid"] == "A"


def test_preferred_without_a_stream_url_falls_back():
    cams = [{"camid": "NOURL"}, {"camid": "A", "hls_url": "https://a/x.m3u8"}]
    assert pick_live_camera(cams, {"NOURL": "online"}, preferred="NOURL")["camid"] == "A"


# --- services: the saved camera file (functions read from backend/services.py) ---

def _services(tmp_path, camera_health=None, detector=None, cameras=(), log=None):
    tree = ast.parse(SERVICES.read_text(encoding="utf-8"))
    body = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in SERVICE_FUNCS)
            or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "LIVE_CAMERA_FILE")]
    assert {n.name for n in body if isinstance(n, ast.FunctionDef)} == SERVICE_FUNCS
    ns = {"os": os, "json": json, "pick_live_camera": pick_live_camera, "write_json_atomic": write_json_atomic,
          "log": log or MagicMock(), "log_warning": log or MagicMock(), "camera_health": camera_health,
          "detector": detector, "cameras_data": list(cameras), "DATA_DIR": str(tmp_path)}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(SERVICES), "exec"), ns)
    return ns


def test_save_then_read_round_trip(tmp_path):
    ns = _services(tmp_path)
    ns["remember_live_camera"]("DOH0002")
    assert ns["_remembered_live_camera"]() == "DOH0002"


@pytest.mark.parametrize("content", ["", "null", "[]", '{"a"', "{}"])
def test_bad_saved_file_reads_as_none(tmp_path, content):
    ns = _services(tmp_path)
    (tmp_path / "live_camera.json").write_text(content, encoding="utf-8")
    assert ns["_remembered_live_camera"]() is None


def test_missing_saved_file_reads_as_none(tmp_path):
    assert _services(tmp_path)["_remembered_live_camera"]() is None


def test_write_failure_does_not_raise(tmp_path):
    log = MagicMock()
    ns = _services(tmp_path, log=log)
    def fail(*args, **kwargs):
        raise OSError("disk full")
    ns["write_json_atomic"] = fail
    ns["remember_live_camera"]("DOH0002")
    log.warning.assert_called_once()


def _start(tmp_path, status, saved):
    camera_health = MagicMock()
    camera_health.get.return_value = {"items": status}
    detector = MagicMock(current_stream_url=None)
    cams = [{"camid": "DOHBHS0016", "hls_url": "https://broken/x.m3u8"},
            {"camid": "DOH0002", "hls_url": "https://ok/x.m3u8"}]
    ns = _services(tmp_path, camera_health=camera_health, detector=detector, cameras=cams)
    if saved is not None:
        (tmp_path / "live_camera.json").write_text(json.dumps({"camid": saved}), encoding="utf-8")
    ns["_start_live_camera"]()
    return detector


def test_start_uses_the_saved_camera(tmp_path):
    detector = _start(tmp_path, {"DOHBHS0016": "online", "DOH0002": "online"}, saved="DOH0002")
    assert detector.start_stream.call_args.args[0] == "https://ok/x.m3u8"


def test_start_with_saved_camera_offline_starts_another_and_keeps_the_file(tmp_path):
    detector = _start(tmp_path, {"DOHBHS0016": "online", "DOH0002": "offline"}, saved="DOH0002")
    assert detector.start_stream.call_args.args[0] == "https://broken/x.m3u8"
    assert json.loads((tmp_path / "live_camera.json").read_text(encoding="utf-8")) == {"camid": "DOH0002"}


# --- switch_camera endpoint: saves only on success ---

@pytest.fixture
def live_ai(monkeypatch):
    stub = types.ModuleType("backend.services")
    stub.__getattr__ = lambda attr: MagicMock(name=attr)
    stub.cameras_data = [{"camid": "cam-1", "hls_url": "https://cams.example/1.m3u8"}]
    stub.remember_live_camera = MagicMock(name="remember_live_camera")
    monkeypatch.setitem(sys.modules, "backend.services", stub)
    sys.modules.pop("backend.api.live_ai", None)
    module = __import__("backend.api.live_ai", fromlist=["switch_camera"])
    yield module, stub.remember_live_camera
    sys.modules.pop("backend.api.live_ai", None)


def test_switch_camera_saves_the_camera_on_success(live_ai):
    module, remember = live_ai
    resp = module.switch_camera(camid="cam-1", stream_url=None, title=None, province=None)
    assert resp["status"] == "success"
    remember.assert_called_once_with("cam-1")


def test_switch_camera_does_not_save_on_404(live_ai):
    module, remember = live_ai
    resp = module.switch_camera(camid="nope", stream_url=None, title=None, province=None)
    assert resp.status_code == 404
    remember.assert_not_called()

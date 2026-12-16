"""While YOLO is off: no cloud calls from the helmet patrol, check_now says so, live frames stay plain."""
import numpy as np
import pytest
import ultralytics

from backend.vision import helmet_service, wrongway_service
from backend.vision.yolo_switch import YoloOff


class Vision:
    provider, client = "fake", object()


class OffScanner:
    cameras = [{"camid": "1", "title": "t"}]
    infer_lock = __import__("threading").Lock()

    class session:
        @staticmethod
        def fetch_snapshot(camid, timeout=0):
            import cv2
            return cv2.imencode(".jpg", np.zeros((64, 64, 3), np.uint8))[1].tobytes()

    @staticmethod
    def _detect(img):
        raise YoloOff("off")


def _patrol(monkeypatch, tmp_path, mod, cls, load_models=False, **kw):
    for attr in ("CACHE_DIR", "EVIDENCE_DIR", "ARCHIVE_DIR"):
        if hasattr(mod, attr):
            monkeypatch.setattr(mod, attr, str(tmp_path / attr))
    return cls(str(tmp_path / "v.db"), load_models=load_models, **kw)


def _pending_row(p, hid="h1"):
    p._insert((hid, 1, "1", "t", "d", "[0,0,1,1]", "pending", None, None, None, None, "wait", None))


def test_helmet_analyse_auto_while_off_makes_no_agent_call(monkeypatch, tmp_path):
    p = _patrol(monkeypatch, tmp_path, helmet_service, helmet_service.HelmetPatrol, vision=Vision())
    calls = []
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: calls.append(1) or '{"riders":1,"no_helmet":0,"confidence":0.9,"note_th":"x"}')
    _pending_row(p)
    crop = np.zeros((40, 40, 3), np.uint8)
    p._analyse("h1", "1", {"camid": "1"}, crop, crop, agent="auto")
    assert calls == []
    assert p._row("h1")["verdict"] == "pending"


def test_helmet_analyse_auto_after_load_calls_agent_again(monkeypatch, tmp_path):
    monkeypatch.setattr(ultralytics, "YOLO", lambda path: (_ for _ in ()).throw(RuntimeError("no weights")))
    p = _patrol(monkeypatch, tmp_path, helmet_service, helmet_service.HelmetPatrol, vision=Vision())
    calls = []
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: calls.append(1) or '{"riders":1,"no_helmet":0,"confidence":0.9,"note_th":"x"}')
    p.load_models()
    _pending_row(p)
    crop = np.zeros((40, 40, 3), np.uint8)
    p._analyse("h1", "1", {"camid": "1"}, crop, crop, agent="auto")
    assert calls == [1]


def test_helmet_explicit_cloud_still_works_while_off(monkeypatch, tmp_path):
    p = _patrol(monkeypatch, tmp_path, helmet_service, helmet_service.HelmetPatrol, vision=Vision())
    calls = []
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: calls.append(1) or '{"riders":1,"no_helmet":0,"confidence":0.9,"note_th":"x"}')
    _pending_row(p)
    crop = np.zeros((40, 40, 3), np.uint8)
    p._analyse("h1", "1", {"camid": "1"}, crop, crop, agent="cloud")
    assert calls == [1]


def test_helmet_unload_sets_switched_off(monkeypatch, tmp_path):
    p = _patrol(monkeypatch, tmp_path, helmet_service, helmet_service.HelmetPatrol, load_models=True)
    p.unload_models()
    assert p._switched_off is True


def test_helmet_check_now_while_off(monkeypatch, tmp_path):
    p = _patrol(monkeypatch, tmp_path, helmet_service, helmet_service.HelmetPatrol, scanner=OffScanner())
    assert p.check_now("1") == {"ok": False, "error": "YOLO ปิดอยู่"}


def test_wrongway_check_now_while_off(monkeypatch, tmp_path):
    p = _patrol(monkeypatch, tmp_path, wrongway_service, wrongway_service.WrongWayPatrol, scanner=OffScanner())
    p.cls = object()     # a loaded classifier, so observe() asks the scanner's detector
    monkeypatch.setattr(p, "enabled", lambda: True)
    assert p.check_now("1") == {"ok": False, "error": "YOLO ปิดอยู่"}


def test_process_image_and_detect_returns_plain_frame_when_off(capsys):
    import cv2
    from backend.bma.bma_service import BmaScanner

    class OffDetector:
        def detect_boxes(self, img):
            raise YoloOff("off")

    s = BmaScanner.__new__(BmaScanner)
    s.detector = OffDetector()
    raw = cv2.imencode(".jpg", np.zeros((64, 64, 3), np.uint8))[1].tobytes()
    assert s.process_image_and_detect({"camid": "1"}, raw) == (raw, None)
    assert capsys.readouterr().out == ""


import time


def _write_frame(path):
    import cv2
    cv2.imwrite(path, np.zeros((40, 60, 3), np.uint8))


def test_wrongway_built_off_is_switched_off(monkeypatch, tmp_path):
    p = _patrol(monkeypatch, tmp_path, wrongway_service, wrongway_service.WrongWayPatrol, load_models=False)
    assert p._switched_off is True


def test_wrongway_unload_sets_switched_off(monkeypatch, tmp_path):
    monkeypatch.setattr(wrongway_service, "weights_available", lambda p: False)
    p = _patrol(monkeypatch, tmp_path, wrongway_service, wrongway_service.WrongWayPatrol, load_models=True)
    assert p._switched_off is False
    p.unload_models()
    assert p._switched_off is True


def test_wrongway_resume_asks_nothing_while_off(monkeypatch, tmp_path):
    p = _patrol(monkeypatch, tmp_path, wrongway_service, wrongway_service.WrongWayPatrol, vision=Vision())
    calls = []
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: calls.append(1) or '{"wrong_way": false, "confidence": 0.9}')
    p._insert(("w1", int(time.time()), "1", "t", "d", "[0,0,1,1]", "toward", "away", 0.9, "pending", None, None, None, None))
    _write_frame(p.frame_path("w1"))
    p._resume_once()
    assert calls == []
    assert p._row("w1")["verdict"] == "pending"


def test_wrongway_resume_asks_again_after_load(monkeypatch, tmp_path):
    monkeypatch.setattr(wrongway_service, "weights_available", lambda p: False)
    p = _patrol(monkeypatch, tmp_path, wrongway_service, wrongway_service.WrongWayPatrol, vision=Vision())
    p.load_models()
    calls = []
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: calls.append(1) or '{"wrong_way": false, "confidence": 0.9}')
    p._insert(("w1", int(time.time()), "1", "t", "d", "[0,0,1,1]", "toward", "away", 0.9, "pending", None, None, None, None))
    _write_frame(p.frame_path("w1"))
    p._resume_once()
    assert calls == [1]

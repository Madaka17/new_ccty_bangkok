"""The violation monitor's per-track state: a flag kept for a track seen again must not crash the overlay update,
and forget() drops only the track-keyed state, never a saved violation."""
from types import SimpleNamespace

import numpy as np

from backend.vision import violation_service as vs
from backend.vision.violation_service import ViolationMonitor


def _monitor(tmp_path, monkeypatch):
    monkeypatch.setattr(vs, "FLOW_DIR", str(tmp_path / "flow"))
    monkeypatch.setattr(vs, "EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setattr(vs, "ARCHIVE_DIR", str(tmp_path / "archive"))
    return ViolationMonitor(str(tmp_path / "v.db"), load_models=False)


def test_a_flag_kept_for_a_track_seen_again_does_not_crash(tmp_path, monkeypatch):
    m = _monitor(tmp_path, monkeypatch)
    m.flagged["cam"] = {7: "wrong_way"}
    tracker = SimpleNamespace(_tracks={7: {"speed": None}}, MOVING_SPEED=0.3, riders=set(), persons=[])
    dets = [(2, 0.9, 100, 100, 150, 180, 7)]
    m.observe("cam", "Cam", tracker, np.zeros((300, 300, 3), np.uint8), dets, 10.0)
    assert m.flagged["cam"] == {7: "wrong_way"}     # the old flag is kept while the track is still seen


def test_forget_drops_the_track_state_and_keeps_saved_violations(tmp_path, monkeypatch):
    m = _monitor(tmp_path, monkeypatch)
    m._log("cam", "Cam", "wrong_way", 0.8, "วิ่งสวนทาง", 1, np.zeros((20, 20, 3), np.uint8))
    m._tracks["cam"][1] = {"kind": "wrong_way"}
    m.flagged["cam"] = {1: "wrong_way"}
    m.forget("cam")
    assert m._tracks.get("cam") is None or "cam" not in m._tracks
    assert "cam" not in m.flagged
    assert len(m.recent(hours=24)["items"]) == 1

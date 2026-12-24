"""The hourly AI budget is spread over the hour: one batch every PACE_S seconds, not the whole budget in one burst (_take)."""
import time

import cv2
import numpy as np
import pytest

from backend.vision import flood_cam_service as fcs
from backend.vision.frame_utils import fingerprint


def _street(seed=0):
    rng = np.random.default_rng(seed)
    img = np.full((288, 352, 3), (100, 110, 105), np.uint8)
    return np.clip(img.astype(np.int16) + rng.normal(0, 4, img.shape), 0, 255).astype(np.uint8)


def _jpeg(img, q=90):
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes()


@pytest.fixture
def watch(tmp_path, monkeypatch):
    monkeypatch.setattr(fcs, "STATE_FILE", str(tmp_path / "flood_cams.json"))
    monkeypatch.setattr(fcs, "FRAME_DIR", str(tmp_path / "frames"))
    cams = [{"camid": f"cam{i}"} for i in range(10)]
    w = fcs.FloodCamWatch(cams)
    now = time.time()
    for i, c in enumerate(cams):
        img = _street(seed=i)
        w._frames[c["camid"]] = (_jpeg(img), now, fingerprint(img))   # every camera has a fresh frame, never checked
    return w


def test_pace_is_the_hourly_budget_spread_over_the_hour():
    # 40 calls an hour -> one batch every 90 s; the formula is what the module computes from MAX_PER_HOUR
    assert fcs.PACE_S == pytest.approx(3600 / fcs.MAX_PER_HOUR)


def test_first_batch_goes_out_then_the_next_waits_for_the_pace(watch):
    first = watch._take()
    assert first, "the first batch should go out at once"
    assert watch._take() == [], "an immediate second batch must wait for the pace"
    remaining = watch._next_take - time.time()
    assert remaining == pytest.approx(fcs.PACE_S, abs=2)


def test_next_batch_goes_out_once_the_pace_has_passed(watch):
    watch._take()
    watch._next_take = time.time() - 1   # as if PACE_S has passed
    assert watch._take() != []


def test_an_empty_take_does_not_move_the_pace(watch):
    watch._frames.clear()   # nothing worth a look, so no batch
    before = watch._next_take
    assert watch._take() == []
    assert watch._next_take == before

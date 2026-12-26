"""A screen reply with a closing bracket missing: the whole tiles in it are used, not the grid thrown away."""
import json
import time

import numpy as np
import cv2
import pytest

from backend.vision import flood_cam_service as fcs
from backend.vision.frame_utils import fingerprint

TILES = ", ".join('{"tile": %d, "level": "none", "confidence": 0.9}' % n for n in range(1, 10))
NO_BRACE = '```json\n{"tiles": [' + TILES + ']\n```'      # the last } is missing
NO_BRACKETS = '```json\n{"tiles": [' + TILES + '\n```'    # the last ]} is missing


def test_the_reply_gives_the_error_in_the_production_log():
    with pytest.raises(json.JSONDecodeError) as e:
        json.JSONDecoder().raw_decode(NO_BRACE, NO_BRACE.find("{"))
    assert str(e.value) == "Expecting ',' delimiter: line 3 column 1 (char 460)"


@pytest.mark.parametrize("reply", [NO_BRACE, NO_BRACKETS, "[" + TILES])
def test_missing_closing_bracket_keeps_every_tile(reply):
    assert [t["tile"] for t in fcs._parse(reply)["tiles"]] == list(range(1, 10))


def test_reply_cut_inside_a_tile_keeps_the_whole_ones():
    reply = '{"tiles": [{"tile": 1, "level": "none", "confidence": 0.9}, {"tile": 2, "lev'
    assert fcs._parse(reply) == {"tiles": [{"tile": 1, "level": "none", "confidence": 0.9}]}


def test_broken_confirm_reply_still_raises():
    with pytest.raises(ValueError):
        fcs._parse('{"note_th": "ถนนแห้ง", "level": "none"')


def test_screen_records_every_camera_of_the_grid(tmp_path, monkeypatch):
    monkeypatch.setattr(fcs, "STATE_FILE", str(tmp_path / "flood_cams.json"))
    monkeypatch.setattr(fcs, "FRAME_DIR", str(tmp_path / "frames"))
    camids = [f"cam{n}" for n in range(1, 10)]
    watch = fcs.FloodCamWatch([{"camid": c} for c in camids])
    img = np.full((288, 352, 3), 110, np.uint8)
    jpeg = cv2.imencode(".jpg", img)[1].tobytes()
    for c in camids:
        watch._frames[c] = (jpeg, time.time(), fingerprint(img))
    monkeypatch.setattr(watch, "_ask", lambda *a, **k: NO_BRACE)
    watch._screen(camids)
    assert {c: st["level"] for c, st in watch._state.items()} == {c: "none" for c in camids}

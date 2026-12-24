"""The BMA camera list follows the live bmatraffic home page: parsed, merged with the old list, saved in the instance dir."""
import json
import sqlite3

import pytest

from backend.bma import bma_service
from backend.bma.bma_camera_list import (
    MIN_CAMERAS, merge_cameras, parse_locations, valid_coord, camera_code_from_title,
)
from backend.bma.bma_db import BmaDatabase
from backend.bma.bma_service import BmaScanner

PROVINCE = "กรุงเทพมหานคร"
ORG = "สำนักการจราจรและขนส่ง (สจส.) กทม."


def _page(rows):
    body = ",\n".join(rows)
    return f"<html><script>var locations = [\n{body}\n];</script></html>"


ROW_DASH = "['1712','แนวถนนพระราม 4/4','Rama 4/4','-','-',13.73237,100.53033,'10.0.0.1','pin-right.png']"
ROW_BR = "['603','BR-05-01 แยกสีลม-นราธิวาส','Silom-Naradhiwas Intersection','แยกสีลม-นราธิวาส','From Surasak',13.7262,100.52797,'10.104.101.29','pin-right.png']"


def _cam(camid, title="จุด", lat=13.75, lng=100.55, road="ถนน", district="", code=""):
    return {
        "camid": camid, "camera_code": code, "title": title, "short_title": title, "road": road,
        "district": district, "province": PROVINCE, "organization": ORG, "direction": "",
        "latitude": lat, "longitude": lng, "ip_camera": "10.0.0.1",
    }


def _fresh(n=MIN_CAMERAS + 5):
    """n fresh rows in the parsed shape, each with its own title and a Bangkok position."""
    return [
        {"camid": str(i), "title": f"จุด {i}", "road": f"ถนน {i}", "direction": "",
         "latitude": 13.7 + i * 0.0001, "longitude": 100.5, "ip_camera": "10.1.0.%d" % (i % 250)}
        for i in range(1, n + 1)
    ]


def test_parse_reads_rows_and_dashes():
    cams = parse_locations(_page([ROW_BR, ROW_DASH]))
    assert [c["camid"] for c in cams] == ["603", "1712"]
    assert all(isinstance(c["camid"], str) for c in cams)
    br, dash = cams
    assert br["road"] == "แยกสีลม-นราธิวาส"
    assert br["direction"] == "From Surasak"
    assert br["latitude"] == 13.7262 and br["longitude"] == 100.52797
    assert br["ip_camera"] == "10.104.101.29"
    assert dash["road"] == dash["title"]          # road "-" falls back to the title
    assert dash["direction"] == ""                # direction "-" becomes empty
    assert isinstance(dash["latitude"], float)


def test_parse_without_block_is_empty():
    assert parse_locations("<html></html>") == []


def test_parse_first_row_wins_for_repeated_camid():
    first = "['5','A','A','ถนน','ทิศ',13.7,100.5,'10.0.0.5','x.png']"
    second = "['5','B','B','ถนน2','ทิศ2',13.8,100.6,'10.0.0.6','x.png']"
    cams = parse_locations(_page([first, second]))
    assert len(cams) == 1 and cams[0]["title"] == "A"


def test_valid_coord_is_inside_bangkok_box():
    assert valid_coord(13.7262, 100.52797)
    assert not valid_coord(13.73237, 13.73237)   # longitude typed as latitude
    assert not valid_coord(None, None)


def test_merge_refuses_short_list():
    old = [_cam("A")]
    assert merge_cameras(old, _fresh()[:10]) is None


def test_merge_drops_removed_and_adds_new():
    old = [_cam("A", lat=13.75, lng=100.55, district="ดินแดง"), _cam("B", lat=13.9, lng=100.9)]
    fresh = [f for f in _fresh() if f["camid"] != "A"]
    fresh.append({"camid": "N", "title": "TF1-BE-01 ถนนใหม่", "road": "ถนนใหม่", "direction": "",
                  "latitude": 13.7501, "longitude": 100.5501, "ip_camera": "10.9.9.9"})
    merged = {c["camid"]: c for c in merge_cameras(old, fresh)}
    assert "A" not in merged
    assert merged["N"]["province"] == PROVINCE
    assert merged["N"]["district"] == "ดินแดง"   # nearest old camera is within 1.5 km


def test_merge_keeps_old_fields():
    old = [_cam("7", code="TF2-DD-S09-02", district="ดินแดง", lat=13.7, lng=100.5)]
    fresh = _fresh()
    fresh[0] = dict(fresh[0], camid="7", ip_camera="10.126.128.99")
    merged = {c["camid"]: c for c in merge_cameras(old, fresh)}
    assert merged["7"]["camera_code"] == "TF2-DD-S09-02"
    assert merged["7"]["district"] == "ดินแดง"
    assert merged["7"]["ip_camera"] == "10.126.128.99"


def test_bad_longitude_borrows_twin():
    fresh = _fresh()
    fresh.append({"camid": "1712", "title": "แนวถนนพระราม 4/4", "road": "แนวถนนพระราม 4/4", "direction": "",
                  "latitude": 13.73237, "longitude": 13.73237, "ip_camera": "10.0.0.2"})
    fresh.append({"camid": "1713", "title": "แนวถนนพระราม 4/4", "road": "แนวถนนพระราม 4/4", "direction": "",
                  "latitude": 13.73233, "longitude": 100.53033, "ip_camera": "10.0.0.3"})
    merged = {c["camid"]: c for c in merge_cameras([], fresh)}
    assert (merged["1712"]["latitude"], merged["1712"]["longitude"]) == (13.73233, 100.53033)


def test_bad_longitude_borrows_old_twin():
    fresh = _fresh()
    fresh.append({"camid": "1712", "title": "แนวถนนพระราม 4/4", "road": "แนวถนนพระราม 4/4", "direction": "",
                  "latitude": 13.73237, "longitude": 13.73237, "ip_camera": "10.0.0.2"})
    old = [_cam("1713", title="แนวถนนพระราม 4/4", lat=13.73233, lng=100.53033)]
    merged = {c["camid"]: c for c in merge_cameras(old, fresh)}
    assert (merged["1712"]["latitude"], merged["1712"]["longitude"]) == (13.73233, 100.53033)


def test_bad_coordinate_without_twin_is_none():
    fresh = _fresh()
    fresh.append({"camid": "9999", "title": "ไม่มีคู่", "road": "ไม่มีคู่", "direction": "",
                  "latitude": None, "longitude": None, "ip_camera": "10.0.0.4"})
    merged = {c["camid"]: c for c in merge_cameras([], fresh)}
    assert merged["9999"]["latitude"] is None and merged["9999"]["longitude"] is None


def test_camera_code_from_title():
    assert camera_code_from_title("TF1-BE-01 ถนนกัลปพฤกษ์") == "TF1-BE-01"
    assert camera_code_from_title("แยกบ้านแขก") == ""


def test_prune_latest_removes_gone_cameras(tmp_path):
    db_path = str(tmp_path / "counts.db")
    db = BmaDatabase(db_path)
    conn = sqlite3.connect(db_path)
    conn.executemany("INSERT INTO bma_latest (camid) VALUES (?)", [("A",), ("B",)])
    conn.commit()
    conn.close()

    assert db.prune_latest({"A"}) == 1
    conn = sqlite3.connect(db_path)
    assert [r[0] for r in conn.execute("SELECT camid FROM bma_latest")] == ["A"]
    conn.close()


class _Db:
    def __init__(self):
        self.pruned = None

    def prune_latest(self, keep):
        self.pruned = set(keep)
        return 0


class _Resp:
    def __init__(self, html):
        self.content = html.encode("utf-8")


def _scanner(cameras, db):
    s = BmaScanner.__new__(BmaScanner)
    s.cameras = cameras
    s.total_cameras = len(cameras)
    s.lock = bma_service.threading.Lock()
    s.db = db
    return s


def test_refresh_updates_list_in_place(tmp_path, monkeypatch):
    live = tmp_path / "cameras_bma.json"
    monkeypatch.setattr(bma_service, "LIVE_CAMERAS_FILE", str(live))
    old = [_cam("A"), _cam("B")]
    other_reference = old                         # FloodCamWatch and others hold the same list object
    db = _Db()
    s = _scanner(old, db)

    rows = [
        f"['{f['camid']}','{f['title']}','x','{f['road']}','-',{f['latitude']},{f['longitude']},'10.0.0.1','p.png']"
        for f in _fresh()
    ]
    monkeypatch.setattr(bma_service.requests, "get", lambda *a, **k: _Resp(_page(rows)))

    assert s.refresh_camera_list() is True
    assert other_reference is s.cameras
    assert len(other_reference) == MIN_CAMERAS + 5
    assert s.total_cameras == MIN_CAMERAS + 5
    assert db.pruned == {str(i) for i in range(1, MIN_CAMERAS + 6)}

    saved = json.loads(live.read_text(encoding="utf-8"))
    assert set(saved) == {"total", "source", "updated_at", "items"}
    assert saved["total"] == len(saved["items"]) == MIN_CAMERAS + 5


def test_refresh_short_page_changes_nothing(tmp_path, monkeypatch):
    live = tmp_path / "cameras_bma.json"
    monkeypatch.setattr(bma_service, "LIVE_CAMERAS_FILE", str(live))
    old = [_cam("A"), _cam("B")]
    db = _Db()
    s = _scanner(old, db)
    rows = [ROW_BR, ROW_DASH, "['7','t','x','r','-',13.7,100.5,'10.0.0.1','p.png']",
            "['8','t','x','r','-',13.7,100.5,'10.0.0.1','p.png']", "['9','t','x','r','-',13.7,100.5,'10.0.0.1','p.png']"]
    monkeypatch.setattr(bma_service.requests, "get", lambda *a, **k: _Resp(_page(rows)))

    assert s.refresh_camera_list() is False
    assert [c["camid"] for c in s.cameras] == ["A", "B"]
    assert db.pruned is None
    assert not live.exists()


def test_refresh_waits_for_running_scan():
    s = _scanner([], _Db())
    s.fetch_enabled = True
    s.is_scanning = True
    runs = []

    def fake_refresh():
        runs.append(1)
        return True

    s.refresh_camera_list = fake_refresh
    last = s._refresh_tick(None)
    assert last is None and runs == []          # due, but a scan is running: not run, not stamped

    s.is_scanning = False
    last = s._refresh_tick(last)
    assert len(runs) == 1 and last is not None  # the next pass runs it and stamps the time

    s._refresh_tick(last)
    assert len(runs) == 1                       # not due again for REFRESH_SECONDS


def test_failed_refresh_retries_after_an_hour(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(bma_service.time, "time", lambda: now[0])
    s = _scanner([], _Db())
    s.fetch_enabled = True
    s.is_scanning = False
    runs = []

    def failing_refresh():
        runs.append(1)
        return False                            # the page was down, rate-limited or not the list

    s.refresh_camera_list = failing_refresh
    last = s._refresh_tick(None)
    assert len(runs) == 1
    now[0] += 30 * 60
    last = s._refresh_tick(last)
    assert len(runs) == 1                       # 30 minutes later: not due yet
    now[0] += 31 * 60                           # 61 minutes after the failure
    s._refresh_tick(last)
    assert len(runs) == 2                       # due again, not a day later


def test_corrupt_live_file_falls_back_to_config(tmp_path, monkeypatch):
    live = tmp_path / "cameras_bma.json"
    live.write_text("{not json", encoding="utf-8")
    config = tmp_path / "cameras_config.json"
    config.write_text(json.dumps({"items": [_cam("A"), _cam("B")]}), encoding="utf-8")
    monkeypatch.setattr(bma_service, "LIVE_CAMERAS_FILE", str(live))
    s = _scanner([], _Db())
    s.cameras_file = str(config)
    s.total_cameras = 0
    s._load_cameras()
    assert [c["camid"] for c in s.cameras] == ["A", "B"]
    assert s.total_cameras == 2

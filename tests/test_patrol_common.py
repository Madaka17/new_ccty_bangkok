"""Helmet and wrong-way patrols share storage, archive and cloud-vision code: same rows, files, CSV and log text."""
import csv
import os
import sqlite3
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from backend.core import local_llm
from backend.vision import helmet_service as hs
from backend.vision import wrongway_service as ws

FRAME = np.zeros((40, 60, 3), np.uint8)
CAM = {"title": "Cam A", "district": "Dusit"}


def _bare(cls, path, tmp_path):
    """A patrol without __init__ (no threads, no models): only what the storage/archive/ask methods read."""
    p = object.__new__(cls)
    p.db_path = str(tmp_path / path)
    p.lock = threading.Lock()
    if hasattr(p, "_open_store"):   # absent on the pre-refactor classes
        p._open_store()
    return p


def _helmet(tmp_path):
    return _bare(hs.HelmetPatrol, "h.db", tmp_path)


def _wrongway(tmp_path):
    return _bare(ws.WrongWayPatrol, "w.db", tmp_path)


HELMET_ROW = ("h-1700000000-1", 1700000000, "c1", "Cam A", "Dusit", "[1,2,3,4]", "pending", None, None, None, None, None, None)
WW_ROW = ("w-1700000000-1", 1700000000, "c1", "Cam A", "Dusit", "[1,2,3,4]", "toward", "away", 0.9,
          "pending", None, None, None, None)


@pytest.mark.parametrize("make,table,row", [(_helmet, "helmet_checks", HELMET_ROW), (_wrongway, "wrongway_checks", WW_ROW)])
def test_storage_roundtrip(tmp_path, make, table, row):
    p = make(tmp_path)
    p._init_db()
    p._init_db()   # idempotent
    p._insert(row)
    p._update(row[0], verdict="unclear", note="n")
    conn = p._db()
    try:
        assert conn.row_factory is sqlite3.Row
        r = conn.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        conn.close()
    assert len(r) == 1
    assert r[0]["id"] == row[0] and r[0]["verdict"] == "unclear" and r[0]["note"] == "n"
    p._insert(row)   # INSERT OR REPLACE: back to pending, still one row
    conn = p._db()
    try:
        rows = conn.execute(f"SELECT verdict FROM {table}").fetchall()
    finally:
        conn.close()
    assert [x["verdict"] for x in rows] == ["pending"]


def _read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


def test_helmet_archive(tmp_path, monkeypatch):
    arch = str(tmp_path / "arch")
    monkeypatch.setattr(hs, "ARCHIVE_DIR", arch)
    p = _helmet(tmp_path)
    out = p._archive("h-1700000000-1", "c1", CAM, FRAME, FRAME, 2, 1, 0.876, "note")
    stem = out[:-4]
    assert out.endswith("_1.jpg") and os.path.basename(out).startswith("c1_")
    assert os.path.isfile(out) and os.path.isfile(stem + "_crop.jpg")
    rows = _read_csv(os.path.join(arch, "helmet.csv"))
    assert rows[0] == ["id", "datetime", "camid", "camera", "district", "riders", "no_helmet", "confidence", "note", "frame", "crop"]
    assert rows[1][0] == "h-1700000000-1" and rows[1][2:9] == ["c1", "Cam A", "Dusit", "2", "1", "0.88", "note"]
    assert rows[1][9] == out and rows[1][10] == stem + "_crop.jpg"
    p._archive("h-1700000000-2", "c1", CAM, FRAME, FRAME, 1, 1, 0.5, "again")
    assert len(_read_csv(os.path.join(arch, "helmet.csv"))) == 3   # header written once


def test_wrongway_archive(tmp_path, monkeypatch):
    arch = str(tmp_path / "arch")
    monkeypatch.setattr(ws, "ARCHIVE_DIR", arch)
    p = _wrongway(tmp_path)
    out = p._archive("w-1700000000-1", "c1", CAM, FRAME, FRAME, 0.876, "note")
    assert os.path.isfile(out) and os.path.isfile(out[:-4] + "_crop.jpg")
    rows = _read_csv(os.path.join(arch, "wrongway.csv"))
    assert rows[0] == ["id", "datetime", "camid", "camera", "district", "confidence", "note", "frame", "crop"]
    assert rows[1][2:7] == ["c1", "Cam A", "Dusit", "0.88", "note"] and rows[1][7] == out


def test_archive_failure_logs_and_returns_none(tmp_path, monkeypatch, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    bad = str(blocker / "sub")
    monkeypatch.setattr(hs, "ARCHIVE_DIR", bad)
    monkeypatch.setattr(ws, "ARCHIVE_DIR", bad)
    assert _helmet(tmp_path)._archive("h-1-1", "c1", CAM, FRAME, FRAME, 1, 1, 0.5, "n") is None
    assert _wrongway(tmp_path)._archive("w-1-1", "c1", CAM, FRAME, FRAME, 0.5, "n") is None
    out = capsys.readouterr().out
    assert f"[Helmet] archive to {bad} failed:" in out
    assert f"[WrongWay] archive to {bad} failed:" in out


class FakeModels:
    def __init__(self, fail_first=1):
        self.tried = []
        self.fail_first = fail_first

    def generate_content(self, model, contents, config):
        self.tried.append(model)
        if len(self.tried) <= self.fail_first:
            raise RuntimeError("503 UNAVAILABLE")
        return SimpleNamespace(text=' {"ok":1} ', usage_metadata=None, usage=None)


def _vision(models):
    return SimpleNamespace(provider="gemini", client=SimpleNamespace(models=models))


def test_helmet_ask_falls_back_and_logs(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(hs, "HELMET_MODEL", "main-m")
    monkeypatch.setattr(hs, "FALLBACK_MODEL", "fallback-m")
    monkeypatch.setattr(hs, "HELMET_AGENT", "cloud")
    monkeypatch.setattr(local_llm, "_usage", local_llm.deque())
    models = FakeModels()
    p = _helmet(tmp_path)
    p.vision = _vision(models)
    assert p._ask(b"jpg", "ctx") == '{"ok":1}'
    assert models.tried == ["main-m", "fallback-m"]
    assert "[Helmet] main-m overloaded (503), trying fallback-m" in capsys.readouterr().out
    assert any(c["caller"] == hs.__name__ for c in local_llm.usage(5)["callers"])


def test_wrongway_ask_falls_back_silently(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ws, "AGENT_MODEL", "main-m")
    monkeypatch.setattr(ws, "FALLBACK_MODEL", "fallback-m")
    monkeypatch.setattr(local_llm, "_usage", local_llm.deque())
    models = FakeModels()
    p = _wrongway(tmp_path)
    p.vision = _vision(models)
    assert p._ask(b"jpg", "ctx") == '{"ok":1}'
    assert models.tried == ["main-m", "fallback-m"]
    assert capsys.readouterr().out == ""
    assert any(c["caller"] == ws.__name__ for c in local_llm.usage(5)["callers"])


def test_ask_gives_up_when_every_model_is_overloaded(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "AGENT_MODEL", "a")
    monkeypatch.setattr(ws, "FALLBACK_MODEL", "b")
    p = _wrongway(tmp_path)
    p.vision = _vision(FakeModels(fail_first=9))
    with pytest.raises(RuntimeError, match="503 Gemini overloaded on every model"):
        p._ask(b"jpg", "ctx")


def test_ask_reraises_other_errors(tmp_path):
    class Boom(FakeModels):
        def generate_content(self, **kw):
            raise ValueError("bad key")
    p = _wrongway(tmp_path)
    p.vision = _vision(Boom())
    with pytest.raises(ValueError):
        p._ask(b"jpg", "ctx")


def test_ask_claude_branch(tmp_path):
    seen = {}

    def create(**kw):
        seen.update(kw)
        return SimpleNamespace(model="claude-x", usage=None, content=[SimpleNamespace(type="text", text=" hi "),
                                                                        SimpleNamespace(type="tool", text="no")])
    p = _wrongway(tmp_path)
    p.vision = SimpleNamespace(provider="claude", client=SimpleNamespace(messages=SimpleNamespace(create=create)))
    assert p._ask(b"jpg", "ctx") == "hi"
    assert seen["max_tokens"] == 200 and seen["output_config"] == {"effort": "low"}


# ---------------------------------------------------------------- patrol_common itself
def _store(tmp_path):
    from backend.vision.patrol_common import PatrolStore
    schema = "CREATE TABLE IF NOT EXISTS t (id TEXT PRIMARY KEY, ts INTEGER NOT NULL, verdict TEXT, note TEXT)"
    return PatrolStore(str(tmp_path / "s.db"), "t", schema, "CREATE INDEX IF NOT EXISTS t_ts ON t(ts)", threading.Lock())


def test_store_insert_update_connect(tmp_path):
    s = _store(tmp_path)
    s.init()
    s.insert(("a", 1, "ok", None))
    s.update("a", verdict="bad", note="x")
    conn = s.connect()
    try:
        assert conn.row_factory is sqlite3.Row
        row = conn.execute("SELECT * FROM t").fetchone()
    finally:
        conn.close()
    assert (row["verdict"], row["note"]) == ("bad", "x")


def test_store_delete_older_keeps_verdict(tmp_path):
    s = _store(tmp_path)
    s.init()
    for i, v in enumerate(["ok", "keep", "ok"]):
        s.insert((f"id{i}", 10 + i, v, None))
    s.delete_older(12, "keep")   # id0 (ts 10, ok) goes; id1 kept by verdict; id2 is not older
    conn = s.connect()
    try:
        ids = sorted(r["id"] for r in conn.execute("SELECT id FROM t"))
    finally:
        conn.close()
    assert ids == ["id1", "id2"]


def test_clean_cache_dir_removes_old_and_survives_errors(tmp_path, monkeypatch):
    from backend.vision import patrol_common as pc
    old, new, locked = tmp_path / "old.jpg", tmp_path / "new.jpg", tmp_path / "locked.jpg"
    for f in (old, new, locked):
        f.write_text("x")
    os.utime(old, (100, 100))
    os.utime(locked, (100, 100))
    real_remove = os.remove

    def remove(p):
        if p.endswith("locked.jpg"):
            raise PermissionError("in use")
        real_remove(p)
    monkeypatch.setattr(pc.os, "remove", remove)
    pc.clean_cache_dir(str(tmp_path), 1000)
    assert not old.exists() and new.exists() and locked.exists()


def test_archive_evidence_writes_files_and_csv(tmp_path):
    from backend.vision.patrol_common import archive_evidence
    out = archive_evidence(str(tmp_path / "a"), "x.csv", "i-1700000000-3", "c/1", CAM, FRAME, FRAME,
                           "LABEL {datetime}", 22, 16, 0.5, ["id", "datetime", "camid", "camera", "district", "v", "frame", "crop"],
                           [7], "Tag")
    assert out.endswith("_3.jpg") and os.path.isfile(out) and os.path.isfile(out[:-4] + "_crop.jpg")
    rows = _read_csv(str(tmp_path / "a" / "x.csv"))
    assert rows[1][2:6] == ["c/1", "Cam A", "Dusit", "7"] and rows[1][6] == out


def test_archive_evidence_failure(tmp_path, capsys):
    from backend.vision.patrol_common import archive_evidence
    blocker = tmp_path / "f"
    blocker.write_text("x")
    assert archive_evidence(str(blocker / "d"), "x.csv", "i-1-1", "c", CAM, FRAME, FRAME, "L {datetime}", 18, 13, 0.4,
                            ["id"], [], "Tag") is None
    assert "[Tag] archive to" in capsys.readouterr().out


def test_ask_cloud_vision_log_tag_optional(monkeypatch, capsys):
    from backend.vision.patrol_common import ask_cloud_vision
    m = FakeModels()
    assert ask_cloud_vision(_vision(m), "sys", b"j", "ctx", ["a", "b"], 1000) == '{"ok":1}'
    assert m.tried == ["a", "b"] and capsys.readouterr().out == ""
    m = FakeModels()
    ask_cloud_vision(_vision(m), "sys", b"j", "ctx", ["a", "b"], 1000, log_tag="T")
    assert "[T] a overloaded (503), trying b" in capsys.readouterr().out


def test_ask_cloud_vision_counts_usage_under_caller(monkeypatch):
    from backend.vision.patrol_common import ask_cloud_vision
    monkeypatch.setattr(local_llm, "_usage", local_llm.deque())
    ask_cloud_vision(_vision(FakeModels(fail_first=0)), "sys", b"j", "ctx", ["a"], 1000, caller="my.module")
    assert any(c["caller"] == "my.module" for c in local_llm.usage(5)["callers"])


# ---------------------------------------------------------------- characterisation: the two patrols' API and agent handling
import queue
import time

from backend.core.hourly_budget import HourlyBudget


def _full(make, tmp_path, monkeypatch, **extra):
    """A patrol with every attribute its status / cameras / analyse reads, no threads, no models, no cloud."""
    p = make(tmp_path)
    p._init_db()
    p._queue = queue.Queue()
    p._budget = HourlyBudget(hs.MAX_PER_HOUR if make is _helmet else ws.MAX_PER_HOUR)
    p.last_check = 0
    p.agent_error = None
    p.vision = None
    p.scanner = None
    p._det_lock = threading.Lock()
    p._switched_off = False
    p._last_visit, p._last_frame, p._last_boxes, p._last_classify = {}, {}, {}, {}
    p.fields = {}
    p.cls = p.det = None
    p.det_names = {}
    p.frames_seen = 0
    p.local_det = None
    for k, v in extra.items():
        setattr(p, k, v)
    return p


def _helmet_full(tmp_path, monkeypatch, **extra):
    monkeypatch.setattr(hs, "ARCHIVE_DIR", str(tmp_path / "arch"))
    monkeypatch.setattr(hs, "HELMET_AGENT", "cloud")
    return _full(_helmet, tmp_path, monkeypatch, **extra)


def _wrongway_full(tmp_path, monkeypatch, **extra):
    monkeypatch.setattr(ws, "ARCHIVE_DIR", str(tmp_path / "arch"))
    return _full(_wrongway, tmp_path, monkeypatch, **extra)


def _cam_scanner(**latest):
    cams = [{"camid": 1, "title": "Cam A", "district": "Dusit"}, {"camid": "2", "short_title": "B"}]
    return SimpleNamespace(cameras=cams, db=SimpleNamespace(get_all_latest=lambda: list(latest.values())))


def test_helmet_row_and_recent_shape(tmp_path, monkeypatch):
    p = _helmet_full(tmp_path, monkeypatch)
    p._insert(HELMET_ROW)
    expected = {"id": "h-1700000000-1", "ts": 1700000000, "camid": "c1", "title": "Cam A", "district": "Dusit",
                "box": [1, 2, 3, 4], "verdict": "pending", "source": None, "riders": None, "no_helmet": None,
                "confidence": None, "note": None, "archive": None, "verdict_th": "รอตรวจ",
                "crop": "/api/helmet/h-1700000000-1/crop", "frame": "/api/helmet/h-1700000000-1/frame"}
    assert p._row("h-1700000000-1") == expected
    assert p._row("nope") is None
    now = int(time.time())
    p._insert(("h-now", now, "c1", "Cam A", "Dusit", "[1,2,3,4]", "no_helmet", "local", 1, 1, 0.9, "n", "a.jpg"))
    out = p.recent(hours=24 * 365 * 100)
    assert out["hours"] == 24 * 365 * 100 and set(out) == {"updated", "hours", "items"}
    assert [r["id"] for r in p.recent(hours=24 * 365 * 100, verdict="no_helmet")["items"]] == ["h-now"]
    assert [r["id"] for r in p.recent(hours=24 * 365 * 100, camid="zz")["items"]] == []


def test_wrongway_row_and_recent_shape(tmp_path, monkeypatch):
    p = _wrongway_full(tmp_path, monkeypatch)
    p._insert(WW_ROW)
    expected = {"id": "w-1700000000-1", "ts": 1700000000, "camid": "c1", "title": "Cam A", "district": "Dusit",
                "box": [1, 2, 3, 4], "heading": "toward", "expected": "away", "det_conf": 0.9, "verdict": "pending",
                "source": None, "confidence": None, "note": None, "archive": None, "verdict_th": "รอตรวจ",
                "heading_th": "วิ่งเข้าหากล้อง", "expected_th": "วิ่งออกจากกล้อง",
                "crop": "/api/wrongway/w-1700000000-1/crop", "frame": "/api/wrongway/w-1700000000-1/frame"}
    assert p._row("w-1700000000-1") == expected
    out = p.recent(hours=24 * 365 * 100)
    assert out["items"] == [expected]


def test_helmet_status_shape_and_values(tmp_path, monkeypatch):
    p = _helmet_full(tmp_path, monkeypatch)
    now = int(time.time())
    p._insert(("h-a", now, "c1", "Cam A", "Dusit", "[1,2,3,4]", "pending", None, None, None, None, None, None))
    p._insert(("h-b", now, "c1", "Cam A", "Dusit", "[1,2,3,4]", "no_helmet", "local", 1, 1, 0.9, "n", "a.jpg"))
    s = p.status()
    assert set(s) == {"updated", "enabled", "agent", "agent_model", "local_detector", "archive_dir", "archive_ok",
                      "calls_last_hour", "calls_per_hour_max", "queue", "agent_error", "agent_down", "last_check", "cooldown_s",
                      "per_camera", "min_box_h", "today", "total_no_helmet"}
    assert {k: v for k, v in s.items() if k != "updated"} == {
        "enabled": False, "agent": "off", "agent_model": None, "local_detector": None,
        "archive_dir": str(tmp_path / "arch"), "archive_ok": True, "calls_last_hour": 0,
        "calls_per_hour_max": hs.MAX_PER_HOUR, "queue": 0, "agent_error": None, "agent_down": None, "last_check": 0,
        "cooldown_s": hs.COOLDOWN, "per_camera": hs.PER_CAM, "min_box_h": hs.MIN_BOX_H,
        "today": {"captures": 2, "pending": 1, "helmet": 0, "no_helmet": 1, "unchecked": 0, "unclear": 0},
        "total_no_helmet": 1}


def test_wrongway_status_shape_and_values(tmp_path, monkeypatch):
    p = _wrongway_full(tmp_path, monkeypatch)
    now = int(time.time())
    p._insert(("w-a", now, "c1", "Cam A", "Dusit", "[1,2,3,4]", "toward", "away", 0.9, "pending", None, None, None, None))
    p._insert(("w-b", now, "c1", "Cam A", "Dusit", "[1,2,3,4]", "toward", "away", 0.9, "wrong_way", "local", 0.8, "n", "a"))
    p._insert(("w-c", now, "c1", "Cam A", "Dusit", "[1,2,3,4]", "toward", "away", 0.9, "ok", "gemini", 0.9, "n", None))
    s = p.status()
    assert set(s) == {"updated", "enabled", "detector", "detector_path", "agent", "agent_model", "archive_dir",
                      "archive_ok", "calls_last_hour", "calls_per_hour_max", "queue", "agent_error", "agent_down", "last_check",
                      "cooldown_s", "per_camera", "min_votes", "frames_seen", "cameras_seen", "cameras_learned",
                      "today", "total_wrong_way"}
    assert {k: v for k, v in s.items() if k != "updated"} == {
        "enabled": False, "detector": None, "detector_path": ws.DET_PATH, "agent": "off", "agent_model": None,
        "archive_dir": str(tmp_path / "arch"), "archive_ok": True, "calls_last_hour": 0,
        "calls_per_hour_max": ws.MAX_PER_HOUR, "queue": 0, "agent_error": None, "agent_down": None, "last_check": 0,
        "cooldown_s": ws.COOLDOWN, "per_camera": ws.PER_CAM, "min_votes": ws.HEADING_MIN_VOTES, "frames_seen": 0,
        "cameras_seen": 0, "cameras_learned": 0,
        "today": {"captures": 3, "pending": 1, "wrong_way": 1, "ok": 1, "unclear": 0}, "total_wrong_way": 1}


def test_helmet_cameras_shape_and_order(tmp_path, monkeypatch):
    p = _helmet_full(tmp_path, monkeypatch, scanner=_cam_scanner(a={"camid": "1", "status": "ok", "motorcycles": 3, "total": 7}))
    now = int(time.time())
    p._insert(("h-1", now, "1", "Cam A", "Dusit", "[1,2,3,4]", "no_helmet", "local", 1, 1, 0.9, "n", "a"))
    p._insert(("h-2", now, "1", "Cam A", "Dusit", "[1,2,3,4]", "no_helmet", "local", 1, 1, 0.9, "n", "a"))
    p._insert(("h-3", now, "1", "Cam A", "Dusit", "[1,2,3,4]", "helmet", "local", 1, 0, 0.9, "n", None))
    p._insert(("h-4", now, "2", "B", None, "[1,2,3,4]", "pending", None, None, None, None, None, None))
    out = p.cameras()
    assert set(out) == {"updated", "total", "items"} and out["total"] == 2
    assert out["items"] == [
        {"camid": "1", "title": "Cam A", "district": "Dusit", "status": "ok", "motorcycles": 3, "total": 7,
         "captures": 3, "no_helmet": 2, "last": now},
        {"camid": "2", "title": "B", "district": None, "status": "unknown", "motorcycles": 0, "total": 0,
         "captures": 1, "no_helmet": 0, "last": now},
    ]


def test_wrongway_cameras_shape_and_order(tmp_path, monkeypatch):
    p = _wrongway_full(tmp_path, monkeypatch, scanner=_cam_scanner(a={"camid": "1", "status": "ok", "total": 7}))
    now = int(time.time())
    p._insert(("w-1", now, "1", "Cam A", "Dusit", "[1,2,3,4]", "toward", "away", 0.9, "wrong_way", None, None, None, None))
    p._insert(("w-2", now, "1", "Cam A", "Dusit", "[1,2,3,4]", "toward", "away", 0.9, "ok", None, None, None, None))
    out = p.cameras()
    assert out["total"] == 2
    assert out["items"] == [
        {"camid": "1", "title": "Cam A", "district": "Dusit", "status": "ok", "total": 7, "known": 0, "active": 0,
         "votes": 0, "captures": 2, "wrong_way": 1, "last": now},
        {"camid": "2", "title": "B", "district": None, "status": "unknown", "total": 0, "known": 0, "active": 0,
         "votes": 0, "captures": 0, "wrong_way": 0, "last": 0},
    ]


@pytest.mark.parametrize("msg,text,secs", [
    ("429 RATE_LIMIT: slow down", "เรียกใช้ถี่เกินไป", 60),
    ("402 Payment Required: credits", "โควตา AI หมด", 600),
    ("503 Server Error: Service Unavailable", "AI ไม่ตอบ", 120),
    ("Read timed out", "AI ไม่ตอบ", 120),
    ("401 bad API key", "ตั้งค่า AI ไม่ถูกต้อง", 600),
])
def test_helmet_agent_error_pauses_and_settles_unchecked(tmp_path, monkeypatch, msg, text, secs):
    p = _helmet_full(tmp_path, monkeypatch)
    p.vision = _vision(FakeModels())
    p._insert(HELMET_ROW)
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: (_ for _ in ()).throw(RuntimeError(msg)))
    p._analyse("h-1700000000-1", "c1", {"camid": "c1", "title": "Cam A"}, FRAME, FRAME)
    assert p.agent_error["message"] == text and p.agent_error["for"] == secs
    r = p._row("h-1700000000-1")
    assert (r["verdict"], r["source"], r["note"]) == ("unchecked", None, "AI ตรวจซ้ำไม่ตอบ")


@pytest.mark.parametrize("msg,text,secs", [
    ("429 RATE_LIMIT: slow down", "เรียกใช้ถี่เกินไป", 60),
    ("402 Payment Required: credits", "โควตา AI หมด", 600),
    ("503 Server Error: Service Unavailable", "AI ไม่ตอบ", 120),
    ("Read timed out", "AI ไม่ตอบ", 120),
])
def test_wrongway_agent_error_pauses_and_stays_pending(tmp_path, monkeypatch, msg, text, secs):
    p = _wrongway_full(tmp_path, monkeypatch)
    p.vision = _vision(FakeModels())
    p._insert(WW_ROW)
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: (_ for _ in ()).throw(RuntimeError(msg)))
    p._analyse("w-1700000000-1", "c1", {"camid": "c1", "title": "Cam A"}, FRAME, FRAME)
    assert p.agent_error["message"] == text and p.agent_error["for"] == secs
    r = p._row("w-1700000000-1")
    assert r["verdict"] == "pending"
    assert r["note"] == "AI ของระบบเห็นรถวิ่งเข้าหากล้อง แต่ช่องทางนี้ปกติวิ่งออกจากกล้อง (มั่นใจ 90%) · รอ AI ตรวจซ้ำ (AI ไม่ตอบ)"


def test_helmet_reply_without_json_is_unclear_and_broken_json_raises(tmp_path, monkeypatch):
    p = _helmet_full(tmp_path, monkeypatch)
    p._insert(HELMET_ROW)
    p._apply_verdict("h-1700000000-1", "c1", CAM, FRAME, FRAME, "sorry, no answer", "gemini")
    r = p._row("h-1700000000-1")
    assert (r["verdict"], r["riders"]) == ("unclear", 0)
    with pytest.raises(ValueError):
        p._apply_verdict("h-1700000000-1", "c1", CAM, FRAME, FRAME, "{not json}", "gemini")


def test_wrongway_reply_without_json_is_unclear_and_broken_json_raises(tmp_path, monkeypatch):
    p = _wrongway_full(tmp_path, monkeypatch)
    p.vision = _vision(FakeModels())
    p._insert(WW_ROW)
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: "sorry, no answer")
    p._analyse("w-1700000000-1", "c1", CAM, FRAME, FRAME)
    assert p._row("w-1700000000-1")["verdict"] == "unclear"
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: "{not json}")
    with pytest.raises(ValueError):
        p._analyse("w-1700000000-1", "c1", CAM, FRAME, FRAME)


class _StopLoop(Exception):
    pass


class _Log:
    def __init__(self):
        self.lines = []

    def warning(self, msg):
        self.lines.append(msg)


def test_resume_pending_goes_on_after_an_error_without_flooding_the_log(tmp_path, monkeypatch):
    from backend.vision import patrol_common as pc
    p = _helmet(tmp_path)
    p.log = _Log()
    errors = iter(["db locked", "db locked", "db locked", "disk full"])
    calls = []

    def resume_once():
        calls.append(1)
        err = next(errors, None)
        if err:
            raise sqlite3.OperationalError(err)
    p._resume_once = resume_once
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        if len(sleeps) > 5:          # 1 start-up pause and 5 rounds, then the test stops the loop
            raise _StopLoop()
    monkeypatch.setattr(pc.time, "sleep", sleep)
    with pytest.raises(_StopLoop):
        p._resume_pending()
    assert len(calls) == 5           # the error did not end the loop
    assert len(p.log.lines) == 2     # the repeated "db locked" is logged once, the new error again


def test_worker_goes_on_when_marking_the_check_as_error_fails(tmp_path):
    import queue
    import time as _time
    p = _helmet(tmp_path)
    p.log = _Log()
    p._queue = queue.Queue()
    done = []

    def analyse(rid, *rest):
        done.append(rid)
        raise RuntimeError("model down")

    def update(rid, **fields):
        raise sqlite3.OperationalError("database is locked")
    p._analyse = analyse
    p._update = update
    p._queue.put(("first",))
    p._queue.put(("second",))
    threading.Thread(target=p._worker, daemon=True).start()
    end = _time.monotonic() + 5
    while p._queue.unfinished_tasks and _time.monotonic() < end:
        _time.sleep(0.02)
    assert done == ["first", "second"]
    assert p._queue.unfinished_tasks == 0


def test_resume_once_one_bad_row_does_not_hold_up_the_older_ones(tmp_path):
    import time as _time
    from types import SimpleNamespace as NS
    p = _helmet(tmp_path)
    p._init_db()
    now = int(_time.time())
    for rid, ts in (("newer", now), ("older", now - 60)):
        p._insert((rid, ts, "c1", "Cam A", "Dusit", "[1,2,3,4]", "pending", None, None, None, None, None, None))
        (tmp_path / f"{rid}.jpg").write_bytes(b"x")
    p.log = _Log()
    p.provider = lambda: "claude"
    p.agent_error = None
    p._budget = NS(allows=lambda t: True)
    p._switched_off = False
    p.evidence_path = lambda rid: str(tmp_path / f"{rid}.jpg")
    asked = []

    def reanalyse(rid, agent):
        asked.append(rid)
        if rid == "newer":
            raise RuntimeError("bad crop")
    p.reanalyse = reanalyse
    p._resume_once()     # must not raise
    assert asked == ["newer", "older"]
    assert len(p.log.lines) == 1


def test_repeated_agent_failure_is_reported_between_pauses_until_a_reply(tmp_path, monkeypatch):
    p = _helmet_full(tmp_path, monkeypatch)
    for _ in range(4):                                                            # four workers, one blip
        p._note_agent_error("503 Server Error", 1000)
    assert p._agent_down(1001) == "AI ไม่ตอบ" and p._agent_down(1200) is None      # one failure: over with its pause
    p._note_agent_error("503 Server Error", 1200)
    assert not p._paused(1400) and p._agent_down(1400) == "AI ไม่ตอบ"
    p.agent_error = None                                                          # what a reply does
    assert p._agent_down(1400) is None


def test_empty_reply_about_one_picture_does_not_pause_the_agent(tmp_path, monkeypatch):
    p = _helmet_full(tmp_path, monkeypatch)
    assert p._note_agent_error("empty reply (finish_reason=stop)", 1000) is None and p.agent_error is None


def test_wrongway_reply_with_false_as_text_is_not_a_wrong_way(tmp_path, monkeypatch):
    p = _wrongway_full(tmp_path, monkeypatch)
    p.vision = _vision(FakeModels())
    p._insert(WW_ROW)
    monkeypatch.setattr(p, "_ask", lambda jpeg, ctx: '{"wrong_way": "false", "confidence": 0.9}')
    p._analyse("w-1700000000-1", "c1", CAM, FRAME, FRAME)
    assert p._row("w-1700000000-1")["verdict"] == "ok"

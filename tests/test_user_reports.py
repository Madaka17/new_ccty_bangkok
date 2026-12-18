"""Own flood reports: validation, persistence, photos and compatibility with existing reports."""
import base64
import io
import sqlite3
import time

import pytest
from PIL import Image

from backend.water import user_reports as ur


@pytest.fixture
def reports(tmp_path, monkeypatch):
    monkeypatch.setattr(ur, "DB_PATH", str(tmp_path / "reports.db"))
    monkeypatch.setattr(ur, "PHOTO_DIR", str(tmp_path / "photos"))
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: False)
    return ur.UserReports()


def payload(**changes):
    return {"lat": 13.7563, "lng": 100.5018, "province": "กรุงเทพมหานคร",
            "district": "พระนคร", "depth": "chest", **changes}


def test_choices_cover_all_provinces_and_bangkok_districts():
    choices = ur.report_locations()
    assert len(choices) == 77
    assert len(choices["กรุงเทพมหานคร"]) == 50
    assert any(d["name"] == "พระนคร" for d in choices["กรุงเทพมหานคร"])
    for districts in choices.values():
        assert len({d["name"] for d in districts}) == len(districts)
        assert all(5.5 <= d["lat"] <= 20.5 and 97.3 <= d["lng"] <= 105.7 for d in districts)


@pytest.mark.parametrize("depth", ["ankle", "shin", "chest"])
def test_depth_and_area_published_round_trip(reports, depth):
    result = reports.create(payload(depth=depth))
    assert result["status"] == "published"
    item, = reports.recent()["items"]
    assert item["province"] == "กรุงเทพมหานคร"
    assert item["district"] == "พระนคร"
    assert item["depth"] == depth
    assert (item["lat"], item["lng"]) == (13.7563, 100.5018)


def test_2000_characters_preserved_and_moderated(reports, monkeypatch):
    note = "น้ำท่วมถนน\n" + "ก" * (2000 - len("น้ำท่วมถนน\n"))
    result = reports.create(payload(note=note))
    assert result["status"] == "pending"
    assert reports.recent()["items"] == []
    with reports._db() as conn:
        assert conn.execute("SELECT note FROM user_flood_reports").fetchone()[0] == note
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: True)
    monkeypatch.setattr(ur.local_llm.default, "chat", lambda *a, **k: '{"fit":true,"flood":true,"level":"severe"}')
    assert reports._check(result["id"]) == "published"
    item, = reports.recent()["items"]
    assert item["note"] == note
    assert item["depth_th"] == "อก"


@pytest.mark.parametrize("changes", [
    {"note": "ก" * 2001}, {"province": ""}, {"district": ""},
    {"district": "เมืองเชียงใหม่"}, {"province": "จังหวัดไม่มีจริง"},
    {"depth": "invalid"}, {"lat": None}, {"lat": float("nan")}, {"lng": 1},
    {"photo": "data:image/png;base64,bm90LWFuLWltYWdl"},
])
def test_invalid_reports_leave_no_rows(reports, changes):
    with pytest.raises(ValueError):
        reports.create(payload(**changes))
    with reports._db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM user_flood_reports").fetchone()[0] == 0


def test_photo_saved_as_jpeg_and_hidden_until_published(reports, monkeypatch):
    monkeypatch.setattr(ur, "AI_PHOTOS", True)
    image = Image.new("RGB", (1600, 800), "blue")
    exif = Image.Exif()
    exif[270] = "private test metadata"
    raw = io.BytesIO()
    image.save(raw, "JPEG", exif=exif)
    result = reports.create(payload(photo="data:image/jpeg;base64," + base64.b64encode(raw.getvalue()).decode()))
    assert result["status"] == "pending"
    assert reports.published_photo(result["id"]) is None
    with Image.open(reports.photo_path(result["id"])) as saved:
        assert saved.format == "JPEG"
        assert saved.size == (1280, 640)
        assert not saved.getexif()
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: True)
    monkeypatch.setattr(ur.local_llm.default, "chat", lambda *a, **k: '{"fit":true,"flood":true,"level":"severe"}')
    assert reports._check(result["id"]) == "published"
    assert reports.published_photo(result["id"]) == reports.photo_path(result["id"])


def test_legacy_schema_is_migrated_without_losing_reports(tmp_path, monkeypatch):
    db = tmp_path / "legacy.db"
    monkeypatch.setattr(ur, "DB_PATH", str(db))
    monkeypatch.setattr(ur, "PHOTO_DIR", str(tmp_path / "photos"))
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE user_flood_reports
            (id TEXT PRIMARY KEY, ts INTEGER, lat REAL, lng REAL, depth TEXT, note TEXT,
             has_photo INTEGER, status TEXT, ai_level TEXT, ai_note TEXT)""")
        conn.execute("INSERT INTO user_flood_reports VALUES (?,?,?,?,?,?,?,?,?,?)",
                     ("abcdef123456", int(time.time()), 13.75, 100.5, "knee", "", 0, "published", None, None))
    ur.UserReports()
    reports = ur.UserReports()  # repeat startup is safe
    old, = reports.recent()["items"]
    assert old["id"] == "abcdef123456" and old["depth"] == "knee"
    assert old["province"] == old["district"] == ""
    reports.create(payload())
    assert reports.recent()["total"] == 2


def test_unreadable_reply_does_not_block_the_reports_behind_it(reports, monkeypatch):
    for i in range(3):
        reports.create(payload(note=f"น้ำท่วม {i}"))
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: True)
    replies = iter(["no json", "no json", '{"fit":true,"flood":true,"level":"severe"}'])
    monkeypatch.setattr(ur.local_llm.default, "chat", lambda *a, **k: next(replies))
    reports._retry_pending()
    with reports._db() as conn:
        statuses = sorted(r[0] for r in conn.execute("SELECT status FROM user_flood_reports"))
    assert statuses == ["pending", "pending", "published"]


def test_retry_asks_once_and_stops_when_the_model_is_down(reports, monkeypatch):
    for i in range(3):
        reports.create(payload(note=f"น้ำท่วม {i}"))
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: True)
    calls = []

    def down(*a, **k):
        calls.append(1)
        raise ConnectionError("model down")

    monkeypatch.setattr(ur.local_llm.default, "chat", down)
    reports._retry_pending()
    assert len(calls) == 1


def test_unreadable_reply_creates_a_pending_report_with_the_pending_message(reports, monkeypatch):
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: True)
    monkeypatch.setattr(ur.local_llm.default, "chat", lambda *a, **k: "no json")
    result = reports.create(payload(note="น้ำท่วม"))
    assert result["status"] == "pending"
    assert result["message"] == "ได้รับแล้ว กำลังรอ AI ตรวจ จะขึ้นแผนที่เมื่อผ่าน"


def test_unreadable_reply_text_is_not_written_to_the_log(reports, monkeypatch):
    lines = []

    class Log:
        def warning(self, message):
            lines.append(message)

    monkeypatch.setattr(ur, "log", Log())
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: False)
    rid = reports.create(payload(note="น้ำท่วม"))["id"]
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: True)
    monkeypatch.setattr(ur.local_llm.default, "chat", lambda *a, **k: "ติดต่อ 0812345678 ค่ะ")
    assert reports._check(rid) == "unreadable"
    output = "\n".join(lines)
    assert "0812345678" not in output
    assert "unreadable" in output


def photo_payload(**changes):
    raw = io.BytesIO()
    Image.new("RGB", (64, 64), "blue").save(raw, "JPEG")
    return payload(photo="data:image/jpeg;base64," + base64.b64encode(raw.getvalue()).decode(), **changes)


def test_photo_report_goes_on_the_map_unchecked_without_ai_photos(reports, monkeypatch):
    monkeypatch.setattr(ur, "AI_PHOTOS", False)
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: True)
    calls = []
    monkeypatch.setattr(ur.local_llm.default, "chat", lambda *a, **k: calls.append(a) or '{"fit":true,"flood":true,"level":"severe"}')
    result = reports.create(photo_payload())
    assert result["status"] == "published"
    assert [i["id"] for i in reports.recent()["items"]] == [result["id"]]
    assert calls == []


def test_photo_report_is_sent_to_the_model_when_ai_photos_is_on(reports, monkeypatch):
    monkeypatch.setattr(ur, "AI_PHOTOS", True)
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: True)
    monkeypatch.setattr(ur.local_llm.default, "chat", lambda *a, **k: '{"fit":true,"flood":true,"level":"severe"}')
    assert reports.create(photo_payload())["status"] == "published"


def test_retry_publishes_an_old_pending_photo_without_the_model(reports, monkeypatch):
    monkeypatch.setattr(ur, "AI_PHOTOS", True)
    reports.create(photo_payload())            # model off: pending, as photo reports were before this rule
    reports.create(payload(note="น้ำท่วม"))
    monkeypatch.setattr(ur, "AI_PHOTOS", False)
    monkeypatch.setattr(ur.local_llm.default, "enabled", lambda: True)

    def chat(messages, **k):
        if any(part.get("type") == "image_url" for part in messages[1]["content"]):
            raise ConnectionError("model cannot take photos")   # so a photo check would stop the loop
        return '{"fit":true,"flood":true,"level":"puddle"}'

    monkeypatch.setattr(ur.local_llm.default, "chat", chat)
    reports._retry_pending()
    with reports._db() as conn:
        statuses = sorted(r[0] for r in conn.execute("SELECT status FROM user_flood_reports"))
    assert statuses == ["published", "published"]


def test_operator_can_publish_a_pending_report(reports):
    result = reports.create(payload(note="น้ำท่วม"))     # no model: pending
    assert reports.recent()["items"] == []
    assert reports.publish(result["id"]) is True
    item, = reports.recent()["items"]
    assert item["id"] == result["id"]


def test_publish_rejects_bad_and_unknown_ids(reports):
    assert reports.publish("../../etc") is False
    assert reports.publish("0" * 12) is False


def test_publish_does_not_revive_a_deleted_or_rejected_report(reports):
    for status in ("deleted", "rejected", "published"):
        rid = reports.create(payload(note="น้ำท่วม"))["id"]     # no model: pending
        reports._set(rid, status=status)
        assert reports.publish(rid) is False

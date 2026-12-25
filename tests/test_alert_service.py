"""Alert rules: thresholds, alert once per condition, re-alert on escalation or after it cleared."""
from datetime import datetime, timedelta, timezone

from backend.core import alert_service
from backend.core.alert_service import CLEAR_SECONDS, AlertService


def _svc(tmp_path, monkeypatch, **sources):
    pushed = []
    svc = AlertService(str(tmp_path), sources)
    monkeypatch.setattr(svc, "_deliver", lambda topic, items: pushed.append((topic, *svc._group(topic, items))))
    return svc, pushed


def _wet(cm, sid="s1"):
    return lambda: {"wet": [{"id": sid, "name": "หน้าวัด", "road": "ถนนสุขุมวิท", "district": "บางนา", "level_cm": cm}]}


def test_flood_threshold_and_level(tmp_path, monkeypatch):
    for cm, expect in ((20, None), (25, 1), (61, 2)):
        svc, _ = _svc(tmp_path / str(cm), monkeypatch, flood=_wet(cm))
        found = svc.candidates()
        assert (found[0]["level"] if found else None) == expect


def test_alerts_once_while_condition_stays(tmp_path, monkeypatch):
    svc, pushed = _svc(tmp_path, monkeypatch, flood=_wet(30))
    assert len(svc.check(now=1000)) == 1
    assert svc.check(now=1060) == []
    assert len(pushed) == 1


def test_realerts_on_escalation(tmp_path, monkeypatch):
    depth = {"cm": 30}
    svc, pushed = _svc(tmp_path, monkeypatch, flood=lambda: _wet(depth["cm"])())
    svc.check(now=1000)
    depth["cm"] = 70
    assert [a["level"] for a in svc.check(now=1060)] == [2]
    assert pushed[-1][1].startswith("ห้ามขับผ่าน")


def test_realerts_after_condition_cleared(tmp_path, monkeypatch):
    depth = {"cm": 30}
    svc, _ = _svc(tmp_path, monkeypatch, flood=lambda: _wet(depth["cm"])())
    svc.check(now=1000)
    depth["cm"] = 0
    svc.check(now=1000 + CLEAR_SECONDS + 1)
    depth["cm"] = 30
    assert len(svc.check(now=1000 + CLEAR_SECONDS + 60)) == 1


def test_incident_missing_from_feed_for_an_hour_does_not_realert(tmp_path, monkeypatch):
    on = {"v": True}
    feed = lambda: {"longdo": [{"id": "l1", "kind": "accident", "title": "อุบัติเหตุ ถนนสุขุมวิท"}] if on["v"] else []}
    svc, _ = _svc(tmp_path, monkeypatch, incidents=feed)
    assert len(svc.check(now=1000)) == 1
    on["v"] = False
    svc.check(now=1000 + 3600)     # flickers out of the feed for an hour
    on["v"] = True
    assert svc.check(now=1000 + 3600 + 60) == []


def test_event_key_ignores_followup_word_and_spaces():
    assert alert_service._event_key("คืบหน้า อุบัติเหตุ ถนนสุขุมวิท ") == alert_service._event_key("อุบัติเหตุ ถนนสุขุมวิท")


def test_state_survives_restart(tmp_path, monkeypatch):
    svc, _ = _svc(tmp_path, monkeypatch, flood=_wet(30))
    svc.check(now=1000)
    again, pushed = _svc(tmp_path, monkeypatch, flood=_wet(30))
    assert again.check(now=1060) == [] and pushed == []


def test_many_alerts_of_one_topic_go_out_as_one_push(tmp_path, monkeypatch):
    stations = {"wet": [{"id": f"s{i}", "name": f"จุด {i}", "level_cm": 30} for i in range(6)]}
    svc, pushed = _svc(tmp_path, monkeypatch, flood=lambda: stations)
    assert len(svc.check(now=1000)) == 6
    assert len(pushed) == 1
    assert pushed[0][1] == "น้ำท่วมถนน 6 รายการ" and "และอีก 2 รายการ" in pushed[0][2]


def test_sources_and_rules(tmp_path, monkeypatch):
    svc, _ = _svc(
        tmp_path, monkeypatch,
        water=lambda: {"weather": [{"id": "z", "name": "กทม. ใต้", "watch": "red", "areas": "บางนา", "rain_24h": 90, "gust_max": 60},
                                   {"id": "y", "name": "นนทบุรี", "watch": "orange"}],
                       "river": [{"id": "r1", "name": "คลอง", "level": "overflow", "storage_pct": 120}], "canals": []},
        incidents=lambda: {"camera": [{"id": "c1", "kind": "accident", "title": "แยกอโศก"}, {"id": "c2", "kind": "stopped"}],
                           "longdo": [{"id": "l1", "kind": "breakdown", "title": "x"}]},
        bma_events=lambda: {"items": [{"id": 1, "kind": "fire", "title": "ไฟไหม้"}, {"id": 2, "kind": "roadwork", "title": "ปิดการจราจร ถนน A"},
                                      {"id": 3, "kind": "roadwork", "title": "ซ่อมท่อ"}, {"id": 4, "kind": "flood", "title": "น้ำขัง"}]},
        air=lambda: {"items": [{"id": "a1", "level": "very_unhealthy", "pm25": 103}, {"id": "a2", "level": "unhealthy", "pm25": 60}]},
        health=lambda: {"scan": {"ok": False, "age_s": 2000}, "helmet": {"agent_error": None}, "data_disk": {"free_gb": 3, "total_gb": 200}},
    )
    keys = {c["key"] for c in svc.candidates()}
    assert keys == {"zone:z", "bank:r1", "cam:c1", "inc:ไฟไหม้", "inc:ปิดการจราจรถนนA", "air:a1", "sys:scan", "sys:disk"}


def test_same_event_from_longdo_and_bma_alerts_once(tmp_path, monkeypatch):
    svc, pushed = _svc(
        tmp_path, monkeypatch,
        incidents=lambda: {"longdo": [{"id": "l9", "kind": "accident", "title": "คืบหน้าอุบัติเหตุ ปากซอยลาดพร้าว 43"}]},
        bma_events=lambda: {"items": [{"id": 7, "kind": "accident", "title": "อุบัติเหตุ ปากซอยลาดพร้าว 43"},
                                      {"id": 8, "kind": "accident", "title": "รถเสีย ถนนรางน้ำ"}]})
    assert len(svc.check(now=1000)) == 1 and len(pushed) == 1


def test_system_alerts_only_after_debounce(tmp_path, monkeypatch):
    err = {"v": "rate limit"}
    svc, _ = _svc(tmp_path, monkeypatch, health=lambda: {"helmet": {"agent_error": err["v"]}})
    assert svc.check(now=1000) == []
    assert svc.check(now=1000 + 599) == []
    assert [a["key"] for a in svc.check(now=1000 + 600)] == ["sys:agent"]
    err["v"] = None                      # a short blip that clears restarts the wait
    svc2, _ = _svc(tmp_path / "b", monkeypatch, health=lambda: {"helmet": {"agent_error": err["v"]}})
    err["v"] = "x"; svc2.check(now=0); err["v"] = None; svc2.check(now=300); err["v"] = "x"
    assert svc2.check(now=700) == []


def test_broken_source_does_not_stop_others(tmp_path, monkeypatch):
    def boom():
        raise RuntimeError("down")
    svc, _ = _svc(tmp_path, monkeypatch, water=boom, flood=_wet(30))
    assert [c["key"] for c in svc.candidates()] == ["flood:s1"]


def test_subscribe_validates_and_filters_topics(tmp_path, monkeypatch):
    svc, _ = _svc(tmp_path, monkeypatch)
    assert not svc.subscribe({"endpoint": "https://push/x"})["ok"]
    r = svc.subscribe({"endpoint": "https://push/x", "keys": {"p256dh": "k", "auth": "a"}}, ["flood", "bogus"])
    assert r == {"ok": True, "topics": ["flood"], "provinces": []}
    svc.subscribe({"endpoint": "https://push/x", "keys": {"p256dh": "k", "auth": "a"}}, ["air"])
    st = svc.status("https://push/x")
    assert st["subscribers"] == 1 and st["my_topics"] == ["air"]
    assert svc.unsubscribe("https://push/x")["removed"] == 1


def test_push_only_to_subscribers_of_topic(tmp_path, monkeypatch):
    svc = AlertService(str(tmp_path), {})
    sent = []
    monkeypatch.setattr(alert_service, "webpush", lambda info, data, **kw: sent.append(info["endpoint"]))
    keys = {"p256dh": "k", "auth": "a"}
    svc.subscribe({"endpoint": "e-flood", "keys": keys}, ["flood"])
    svc.subscribe({"endpoint": "e-all", "keys": keys})
    assert svc.push("air", "t", "b") == 1 and sent == ["e-all"]


def test_push_follows_the_provinces_picked(tmp_path, monkeypatch):
    svc = AlertService(str(tmp_path), {})
    sent = []
    monkeypatch.setattr(alert_service, "webpush", lambda info, data, **kw: sent.append((info["endpoint"], data)))
    keys = {"p256dh": "k", "auth": "a"}
    svc.subscribe({"endpoint": "e-bkk", "keys": keys}, ["incident"], provinces=["กรุงเทพมหานคร", "ไม่มีจังหวัดนี้"])
    svc.subscribe({"endpoint": "e-all", "keys": keys}, ["incident"])
    assert svc.status("e-bkk")["my_provinces"] == ["กรุงเทพมหานคร"]
    items = [{"topic": "incident", "key": "a", "title": "ชนที่เชียงใหม่", "body": "", "province": "เชียงใหม่"},
             {"topic": "incident", "key": "b", "title": "ชนที่บางนา", "body": "", "province": "กรุงเทพมหานคร"},
             {"topic": "incident", "key": "c", "title": "เตือนทั้งประเทศ", "body": "", "province": ""}]
    svc._deliver("incident", items)
    got = {e: d for e, d in sent}
    assert "เชียงใหม่" not in got["e-bkk"] and "บางนา" in got["e-bkk"] and "ทั้งประเทศ" in got["e-bkk"]
    assert "เชียงใหม่" in got["e-all"] and len(sent) == 2


def test_vapid_public_key_is_stable(tmp_path):
    a = AlertService(str(tmp_path), {}).public_key
    assert a and a == AlertService(str(tmp_path), {}).public_key


def _traffy(n, district="บางนา", age=600, now=10_000):
    return lambda: {"items": [{"id": f"t{i}", "ts": now - age, "district": district, "depth": "ข้อเท้า",
                               "text": "น้ำท่วมขังหน้าซอย"} for i in range(n)]}


def test_traffy_needs_a_burst_in_one_district(tmp_path, monkeypatch):
    for n, expect in ((2, None), (3, 1), (8, 2)):
        svc, _ = _svc(tmp_path / str(n), monkeypatch, traffy=_traffy(n))
        found = svc.candidates(now=10_000)
        assert (found[0]["level"] if found else None) == expect
    svc, _ = _svc(tmp_path / "old", monkeypatch, traffy=_traffy(5, age=alert_service.TRAFFY_WINDOW + 60))
    assert svc.candidates(now=10_000) == []


def test_tmd_alerts_once_per_event_in_every_province(tmp_path, monkeypatch):
    issue = {"n": 1}
    active = [
        {"title": "คลื่นลมแรง ฉบับที่ 1", "series": "คลื่นลมแรง", "summary": "ภาคใต้", "bkk": False}]
    warn = lambda: {"active": [
        {"title": f"ฝนตกหนักบริเวณประเทศไทย ฉบับที่ {issue['n']}", "series": "ฝนตกหนักบริเวณประเทศไทย",
         "summary": "ภาคกลาง รวมทั้งกรุงเทพมหานครและปริมณฑล", "bkk": True}] + active}
    svc, pushed = _svc(tmp_path, monkeypatch, tmd=warn)
    assert svc.check(now=1000) == []          # warnings already out when the service starts: recorded quietly
    issue["n"] = 2
    assert svc.check(now=1060) == []          # a new issue of the same event is not a new alert
    active.append({"title": "พายุ ฉบับที่ 1", "series": "พายุ", "summary": "ภาคเหนือ", "bkk": False})
    fresh = svc.check(now=1120)
    assert [a["key"] for a in fresh] == ["tmd:พายุ"] and "(ต่างจังหวัด)" in fresh[0]["title"]
    assert len(pushed) == 1


def test_province_floods_and_closed_roads(tmp_path, monkeypatch):
    provinces = [{"province": "ปราจีนบุรี", "level": "critical", "summary": "น้ำล้นตลิ่ง 6 จุด"}]
    closures = [{"id": "longdo-1", "kind": "closed", "reason": "flood", "title": "น้ำท่วมทางหลวง 3076 (ผ่านไม่ได้)",
                 "province": "ปราจีนบุรี", "amphoe": "บ้านสร้าง", "description": ""},
                {"id": "longdo-2", "kind": "diversion", "reason": "", "title": "เบี่ยงจราจร ถนนมหาไชย"}]
    svc, pushed = _svc(tmp_path, monkeypatch, provinces=lambda: {"provinces": provinces},
                       road_events=lambda: {"incidents": [], "closures": closures})
    assert svc.check(now=1000) == []          # open at start: quiet
    provinces.append({"province": "ระยอง", "level": "flood", "summary": "ทางหลวงน้ำท่วม 3 จุด"})
    closures.append({"id": "longdo-3", "kind": "closed", "reason": "", "title": "ถนนปิด สะพานข้ามแยก",
                     "province": "กรุงเทพมหานคร", "amphoe": "ราชเทวี", "description": "ซ่อมสะพาน"})
    fresh = {a["key"]: a for a in svc.check(now=1060)}
    assert set(fresh) == {"prov:ระยอง", "close:longdo-3"}   # diversions never alert
    assert fresh["prov:ระยอง"]["level"] == 1 and "อ.ราชเทวี จ.กรุงเทพมหานคร" in fresh["close:longdo-3"]["body"]


BKK_TZ = timezone(timedelta(hours=7))


def _bkk(day, hour):
    """Epoch seconds for a Bangkok local time, so the test does not depend on the machine timezone."""
    return datetime(2026, 10, day, hour, 0, tzinfo=BKK_TZ).timestamp()


def _outlook(level, label_th="มีผลต่อสุขภาพ"):
    return lambda: {"days": [
        {"date": "2026-10-18", "label": "วันนี้", "mean": 20, "max": 30, "level": "good", "label_th": "ดี"},
        {"date": "2026-10-19", "label": "พรุ่งนี้", "mean": 80.4, "max": 104.6, "level": level, "label_th": label_th},
    ]}


def test_dust_alert_tomorrow_after_17(tmp_path, monkeypatch):
    svc, _ = _svc(tmp_path, monkeypatch, air_forecast=_outlook("unhealthy", "เริ่มมีผลต่อสุขภาพ"))
    found = svc.candidates(now=_bkk(18, 18))
    dust = [c for c in found if c["topic"] == "air"]
    assert [(c["key"], c["level"]) for c in dust] == [("airfc:2026-10-19", 1)]
    assert dust[0]["title"] == "พรุ่งนี้ฝุ่น PM2.5 เริ่มมีผลต่อสุขภาพ"
    assert dust[0]["body"] == "ค่าเฉลี่ยประมาณ 80 สูงสุดประมาณ 105 · ควรเตรียมหน้ากาก N95"
    assert dust[0]["province"] == "กรุงเทพมหานคร"
    assert alert_service.TOPIC_URL["air"] == "/#air"


def test_dust_alert_not_before_17(tmp_path, monkeypatch):
    svc, _ = _svc(tmp_path, monkeypatch, air_forecast=_outlook("unhealthy"))
    assert [c for c in svc.candidates(now=_bkk(18, 16) + 59 * 60) if c["topic"] == "air"] == []


def test_dust_alert_not_after_21(tmp_path, monkeypatch):
    svc, _ = _svc(tmp_path, monkeypatch, air_forecast=_outlook("unhealthy"))
    assert [c for c in svc.candidates(now=_bkk(18, 22)) if c["key"].startswith("airfc:")] == []


def test_dust_alert_level_raise(tmp_path, monkeypatch):
    level = {"v": "unhealthy"}
    svc, pushed = _svc(tmp_path, monkeypatch, air_forecast=lambda: _outlook(level["v"])())
    assert [c["level"] for c in svc.check(now=_bkk(18, 18))] == [1]
    level["v"] = "very_unhealthy"
    assert [c["level"] for c in svc.check(now=_bkk(18, 18) + 60)] == [2]
    assert len(pushed) == 2


def test_dust_alert_no_outlook(tmp_path, monkeypatch):
    svc, _ = _svc(tmp_path, monkeypatch, air_forecast=lambda: None)
    assert [c for c in svc.candidates(now=_bkk(18, 18)) if c["topic"] == "air"] == []


def test_dust_alert_once_per_date(tmp_path, monkeypatch):
    on = {"v": True}
    svc, pushed = _svc(tmp_path, monkeypatch, air_forecast=lambda: _outlook("unhealthy")() if on["v"] else None)
    assert [c["key"] for c in svc.check(now=_bkk(18, 18))] == ["airfc:2026-10-19"]
    on["v"] = False    # absent for 45 minutes
    svc.check(now=_bkk(18, 18) + 45 * 60)
    assert "airfc:2026-10-19" in svc.sent
    on["v"] = True     # back at the same level
    assert svc.check(now=_bkk(18, 19)) == []
    assert len(pushed) == 1


def test_dust_alert_key_clears_after_its_date(tmp_path, monkeypatch):
    svc, _ = _svc(tmp_path, monkeypatch, air_forecast=_outlook("unhealthy"))
    svc.check(now=_bkk(18, 18))
    svc.sources["air_forecast"] = lambda: None
    svc.check(now=_bkk(20, 1))    # the day after 2026-10-19, well past CLEAR_SECONDS
    assert "airfc:2026-10-19" not in svc.sent


def test_malformed_dust_key_clears_after_normal_window(tmp_path, monkeypatch):
    svc, _ = _svc(tmp_path, monkeypatch)
    svc.sent["airfc:None"] = {"level": 1, "first": 0, "seen": _bkk(18, 18) - CLEAR_SECONDS - 1}
    svc.check(now=_bkk(18, 18))    # absent, and older than CLEAR_SECONDS: not kept by the date rule
    assert "airfc:None" not in svc.sent


def test_dust_candidate_needs_tomorrow_date(tmp_path, monkeypatch):
    fc = {"days": [{"label": "พรุ่งนี้", "mean": 80, "max": 100, "level": "unhealthy", "label_th": "x"}]}
    svc, _ = _svc(tmp_path, monkeypatch, air_forecast=lambda: fc)
    assert [c for c in svc.candidates(now=_bkk(18, 18)) if c["topic"] == "air"] == []


def test_alert_save_keeps_subscribers_when_write_fails(tmp_path, monkeypatch):
    import pytest
    from backend.core import atomic_file

    keys = {"p256dh": "k", "auth": "a"}
    svc, _ = _svc(tmp_path, monkeypatch)
    svc.subscribe({"endpoint": "https://push/keep", "keys": keys}, ["flood"])
    svc._save()

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(atomic_file.json, "dumps", boom)
    with pytest.raises(OSError):
        svc._save()
    fresh, _ = _svc(tmp_path, monkeypatch)
    assert [s["endpoint"] for s in fresh.subs] == ["https://push/keep"]


EXPECTED_ALL = [{'body': 'น้ำบนถนน 70 ซม. · ถนนA เขตบางนา',
  'key': 'flood:w1',
  'level': 2,
  'province': 'กรุงเทพมหานคร',
  'title': 'ห้ามขับผ่าน: หน้าวัด',
  'topic': 'flood'},
 {'body': 'น้ำบนถนน 30 ซม. · - เขต-',
  'key': 'flood:ซอยB',
  'level': 1,
  'province': 'กรุงเทพมหานคร',
  'title': 'ควรเลี่ยง: ซอยB',
  'topic': 'flood'},
 {'body': 'Traffy Fondue ในชั่วโมงที่ผ่านมา · ระดับเข่า · น้ำท่วมหน้าบ้าน',
  'key': 'traffy:ดินแดง',
  'level': 1,
  'province': 'กรุงเทพมหานคร',
  'title': 'คนแจ้งน้ำท่วม 3 เรื่อง: เขตดินแดง',
  'topic': 'flood'},
 {'body': 'บางนา · ฝน 24 ชม. 90 มม. ลมแรงสุด 60 กม./ชม. · พายุเริ่ม 17:30 น.',
  'key': 'zone:z',
  'level': 1,
  'province': 'กรุงเทพมหานคร',
  'title': 'เตือนภัยสีแดง: กทม. ใต้',
  'topic': 'zone'},
 {'body': 'สรุป', 'key': 'tmd:s1', 'level': 1, 'title': 'กรมอุตุฯ เตือน: ฝนหนัก', 'topic': 'zone'},
 {'body': '', 'key': 'tmd:s2', 'level': 1, 'title': 'กรมอุตุฯ เตือน (ต่างจังหวัด): ลมแรง', 'topic': 'zone'},
 {'body': 'ท่วมหนัก',
  'key': 'prov:ระยอง',
  'level': 2,
  'province': 'ระยอง',
  'title': 'น้ำท่วมวิกฤต: จ.ระยอง',
  'topic': 'zone'},
 {'body': 'บางพลัด กรุงเทพมหานคร 120% ของตลิ่ง',
  'key': 'bank:r1',
  'level': 1,
  'province': 'กรุงเทพมหานคร',
  'title': 'ล้นตลิ่ง: แม่น้ำ',
  'topic': 'zone'},
 {'body': '- นนทบุรี',
  'key': 'bank:คลองB',
  'level': 1,
  'province': 'นนทบุรี',
  'title': 'ล้นตลิ่ง: คลองB',
  'topic': 'zone'},
 {'body': 'หัวข้อ · เขต บางนา, ดินแดง',
  'key': 'agent:overall',
  'level': 2,
  'province': 'กรุงเทพมหานคร',
  'title': 'AI วิเคราะห์น้ำท่วม: วิกฤต',
  'topic': 'zone'},
 {'body': 'รถเสีย', 'key': 'cam:c1', 'level': 1, 'title': 'รถเสียขวางทาง (กล้อง AI): แยกอโศก', 'topic': 'incident'},
 {'body': 'ชน 2 คัน',
  'key': 'inc:ชนที่สีลม',
  'level': 1,
  'title': 'อุบัติเหตุ (ข่าวจราจร): ชนที่สีลม',
  'topic': 'incident'},
 {'body': 'จ.สมุทรปราการ',
  'key': 'inc:ชนที่บางนา',
  'level': 1,
  'province': 'สมุทรปราการ',
  'title': 'อุบัติเหตุ: ชนที่บางนา',
  'topic': 'incident'},
 {'body': 'อ.เมือง จ.ระยอง',
  'key': 'close:x1',
  'level': 1,
  'province': 'ระยอง',
  'title': 'ถนนปิด (น้ำท่วม): ถนนปิด',
  'topic': 'incident'},
 {'body': 'ตลาด',
  'key': 'inc:ไฟไหม้',
  'level': 1,
  'province': 'กรุงเทพมหานคร',
  'title': 'ศูนย์จราจร กทม.: ไฟไหม้',
  'topic': 'incident'},
 {'body': 'แย่ ·  กรุงเทพมหานคร',
  'key': 'air:a1',
  'level': 1,
  'province': 'กรุงเทพมหานคร',
  'title': 'ฝุ่น PM2.5 103: ดินแดง',
  'topic': 'air'},
 {'body': 'ค่าเฉลี่ยประมาณ 80 สูงสุดประมาณ 105 · ควรเตรียมหน้ากาก N95',
  'key': 'airfc:2026-10-19',
  'level': 2,
  'province': 'กรุงเทพมหานคร',
  'title': 'พรุ่งนี้ฝุ่น PM2.5 มีผลต่อสุขภาพ',
  'topic': 'air'},
 {'body': 'สแกนล่าสุด 2000 วินาทีก่อน (รอบที่ 5) watchdog จะ restart ถ้ายังไม่ฟื้น',
  'key': 'sys:scan',
  'level': 1,
  'title': 'สแกนกล้อง กทม. หยุดทำงาน',
  'topic': 'system'},
 {'body': 'bma.example ไม่ส่งภาพใหม่ ตั้งแต่ 05:13 น. ข้อมูลรถติดจากกล้อง กทม. ไม่อัปเดต',
  'key': 'sys:bma_site',
  'level': 1,
  'title': 'เว็บกล้อง กทม. ล่ม',
  'topic': 'system'},
 {'body': 'quota', 'key': 'sys:agent', 'level': 1, 'title': 'AI ตรวจภาพใช้งานไม่ได้', 'topic': 'system'},
 {'body': 'เหลือ 3 GB จาก 200 GB',
  'key': 'sys:disk',
  'level': 1,
  'title': 'พื้นที่ดิสก์ข้อมูลใกล้เต็ม',
  'topic': 'system'}]


def _all_sources(now):
    """Every source filled, so each branch of candidates() fires once."""
    return dict(
        flood=lambda: {"wet": [{"id": "w1", "name": "หน้าวัด", "road": "ถนนA", "district": "บางนา", "level_cm": 70},
                               {"name": "ซอยB", "level_cm": 30}]},
        traffy=lambda: {"items": [{"district": "ดินแดง", "ts": now - 60, "depth": "เข่า", "text": "น้ำท่วมหน้าบ้าน"}] * 3},
        water=lambda: {"weather": [{"id": "z", "name": "กทม. ใต้", "watch": "red", "areas": "บางนา", "rain_24h": 90,
                                    "gust_max": 60, "storm_at": "17:30"}],
                       "river": [{"id": "r1", "name": "แม่น้ำ", "level": "overflow", "storage_pct": 120, "district": "บางพลัด",
                                  "province": "กรุงเทพมหานคร"}],
                       "canals": [{"name": "คลองB", "level": "overflow", "province": "นนทบุรี"}]},
        tmd=lambda: {"active": [{"series": "s1", "title": "ฝนหนัก", "bkk": True, "summary": "สรุป"},
                                {"series": "s1", "title": "ซ้ำ"}, {"series": "s2", "title": "ลมแรง", "bkk": False}]},
        provinces=lambda: {"provinces": [{"province": "ระยอง", "level": "critical", "summary": "ท่วมหนัก"},
                                         {"province": "ตราด", "level": "ok"}]},
        agent=lambda: {"overall_level": "critical", "generated_at": now - 60, "level_th": "วิกฤต", "headline": "หัวข้อ",
                       "districts": [{"name": "บางนา"}, {"name": "ดินแดง"}]},
        incidents=lambda: {"camera": [{"id": "c1", "kind": "breakdown", "title": "แยกอโศก", "description": "รถเสีย"}],
                           "longdo": [{"kind": "accident", "title": "ชนที่สีลม", "description": "ชน 2 คัน"}]},
        road_events=lambda: {"incidents": [{"kind": "accident", "title": "ชนที่บางนา", "province": "สมุทรปราการ"}],
                             "closures": [{"id": "x1", "kind": "closed", "reason": "flood", "title": "ถนนปิด", "amphoe": "เมือง",
                                           "province": "ระยอง"}]},
        bma_events=lambda: {"items": [{"kind": "fire", "title": "ไฟไหม้", "desc": "ตลาด"}, {"kind": "accident", "title": "รถเสียกลางถนน"}]},
        air=lambda: {"items": [{"id": "a1", "level": "very_unhealthy", "pm25": 103, "name": "ดินแดง", "label": "แย่",
                                "province": "กรุงเทพมหานคร"}]},
        air_forecast=_outlook("very_unhealthy"),
        health=lambda: {"scan": {"ok": False, "age_s": 2000, "cycle": 5},
                        "bma_source": {"state": "down", "site": "bma.example", "last_frame_at": 1_700_000_000},
                        "helmet": {"agent_error": "quota"}, "data_disk": {"free_gb": 3, "total_gb": 200, "path": "D:/"}},
    )


def test_candidates_with_every_source_filled(tmp_path, monkeypatch):
    now = _bkk(18, 18)
    svc, _ = _svc(tmp_path, monkeypatch, **_all_sources(now))
    found = svc.candidates(now=now)
    assert found == EXPECTED_ALL


def test_status_answers_while_a_source_is_blocked(tmp_path, monkeypatch):
    """A slow source runs outside the lock: the status and recent routes do not wait for it."""
    import threading

    entered, release = threading.Event(), threading.Event()

    def slow_source():
        entered.set()
        release.wait(5)
        return None

    svc, _ = _svc(tmp_path, monkeypatch, flood=slow_source)
    checker = threading.Thread(target=svc.check, kwargs={"now": 1000})
    checker.start()
    try:
        assert entered.wait(5)
        answered = []
        reader = threading.Thread(target=lambda: answered.append(svc.status()))
        reader.start()
        reader.join(2)
        assert answered, "status() waited for the blocked source"
    finally:
        release.set()
        checker.join(5)


def _full_disk(*a, **k):
    raise OSError(28, "No space left on device")


def test_a_full_disk_does_not_hold_back_the_alert(tmp_path, monkeypatch):
    svc, pushed = _svc(tmp_path, monkeypatch, flood=_wet(30))
    monkeypatch.setattr(alert_service, "write_json_atomic", _full_disk)
    assert len(svc.check(now=1000)) == 1
    assert len(pushed) == 1


def test_a_full_disk_does_not_end_the_alert_thread_at_start(tmp_path, monkeypatch):
    svc, _ = _svc(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(svc, "push", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(alert_service, "write_json_atomic", _full_disk)
    svc.announce_start()
    assert len(sent) == 1

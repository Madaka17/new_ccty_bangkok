"""The four AI water reports (ai_report.py): what each one sends the model, what it keeps and its signature.
The characterisation tests below pin the behaviour of the four classes before and after they share a base class."""
import json
import logging
import os
import threading
import time

from backend.core import local_llm
from backend.water import bkk_districts as bkk
from backend.water import north_route as nr
from backend.water import national_forecast as nf
from backend.water import province_flood as pf
from backend.water.ai_report import AiReporter


class FakeLLM:
    """Stands in for local_llm.default: replies in order, records every call."""
    model = "fake-model"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def enabled(self):
        return True

    def chat(self, messages, max_tokens=1200, temperature=0.4, json_schema=None, timeout=None, caller=None):
        self.calls.append({"messages": messages, "max_tokens": max_tokens})
        return json.dumps(self.replies.pop(0), ensure_ascii=False)


def user_text(messages):
    """The user message with its clock line taken out (the clock changes every run)."""
    return "\n".join(x for x in messages[1]["content"].split("\n") if not x.startswith("เวลาปัจจุบัน"))


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def without_clock(ai):
    return {k: v for k, v in ai.items() if k not in ("generated_at", "took_s")}


def test_province_flood_characterisation(tmp_path, monkeypatch):
    fake = FakeLLM([{"overview": "ภาพรวม", "provinces": [
        {"province": "อยุธยา", "summary": "ส", "analysis": "ว", "advice": "ค"},
        {"province": "ไม่มีในข้อมูล", "summary": "x", "analysis": "x", "advice": "x"}]}])
    monkeypatch.setattr(local_llm, "default", fake)
    obj = pf.ProvinceFlood(str(tmp_path))
    obj.provinces = [{"province": "อยุธยา", "region": "กลาง", "level": "flood", "label": "น้ำล้นตลิ่ง/ท่วม",
                      "counts": {"gauges": 1, "overflow": 1, "high": 0, "rising": 0, "highways": 0, "heavy_rain": 0, "reports": 0},
                      "rain": {"max_mm": 0, "place": "", "heavy": 0, "extreme": 0},
                      "gauges": [{"name": "ท่าเรือ", "amphoe": "เมือง", "river": "แม่น้ำ", "pct": 110.0, "trend": 1}],
                      "highways": [], "reports": []}]
    obj.analyse()
    facts = [{"province": "อยุธยา", "region": "กลาง", "level": "flood", "overflow": 1, "high": 0, "rising": 0,
              "gauges": [{"place": "ท่าเรือ อ.เมือง", "river": "แม่น้ำ", "pct": 110.0, "trend": "ขึ้น"}],
              "rain_mm": 0, "rain_place": "", "heavy_rain": 0, "highways": [], "reports": 0, "report_places": []}]
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["messages"][0]["content"] == pf.SYSTEM_PROMPT
    assert user_text(call["messages"]) == f"ข้อมูลน้ำรายจังหวัด (JSON):\n{dumps(facts)}\n\nส่งเป็น JSON ตาม schema เท่านั้น"
    assert call["max_tokens"] == 6000
    assert without_clock(obj.ai) == {"overview": "ภาพรวม", "provinces": {"อยุธยา": {"summary": "ส", "analysis": "ว", "advice": "ค"}},
                                     "model": "fake-model"}
    assert obj.ai_sig == '[["อยุธยา", "flood", 1, 0, 0, 0, 0]]'


def test_national_forecast_characterisation(tmp_path, monkeypatch):
    fake = FakeLLM([
        {"outlook": "โอ", "dams": [{"name": "เขื่อนX", "note": "โน้ต"}]},
        {"overview": "ภาพรวม", "provinces": [{"province": "ชัยนาท", "risk": "flood", "outlook": "o", "advice": "a"}]},
        {"overview": "ถนน", "roads": []},
        {"headline": "หัว", "summary": "ส", "actions": ["ก"]},
    ])
    monkeypatch.setattr(local_llm, "default", fake)
    obj = nf.NationalForecast(str(tmp_path), None)
    obj.data = {"dams": [], "medium": {"count": 0, "full": 0, "over80": 0, "provinces": [], "top": []},
                "provinces": [{"province": "ชัยนาท", "region": "กลาง", "level": "flood", "now": "flood", "now_label": "น้ำล้นตลิ่ง/ท่วม",
                               "score": 55, "days": [{"index": 55}], "why": ["เขื่อนใหญ่"],
                               "counts": {"overflow": 1, "high": 0, "rising": 0, "reports": 0}, "dams": [], "medium_full": 0,
                               "rain7": [0.0] * 7, "highways": []}],
                "roads": {"flooded": [], "risk": []}, "counts": {"flood": 1}, "now_counts": {"flood": 1}}
    obj.analyse()
    assert [c["max_tokens"] for c in fake.calls] == [3000, 8000, 5000, 2000]
    assert [c["messages"][0]["content"] for c in fake.calls] == [nf.WATER_PROMPT, nf.PROVINCE_PROMPT, nf.ROAD_PROMPT, nf.SUMMARY_PROMPT]
    assert user_text(fake.calls[0]["messages"]) == "ข้อมูล (JSON):\n" + dumps({
        "large_dams": [], "large_counts": {"total": 0, "full_now": 0, "full_in_7d": 0, "over80_now": 0},
        "medium": {"count": 0, "full": 0, "over80": 0}, "medium_provinces": [],
        "rain7_top": [{"province": "ชัยนาท", "mm": 0}]}) + "\n\nส่งเป็น JSON ตาม schema เท่านั้น"
    assert user_text(fake.calls[3]["messages"]) == "ข้อมูล (JSON):\n" + dumps({
        "dams": "โอ", "provinces": "ภาพรวม", "roads": "ถนน",
        "counts": {"provinces_7d": {"flood": 1}, "provinces_now": {"flood": 1}, "large_dams_full_now": 0,
                   "large_dams_full_in_7d": 0, "medium_full": 0, "roads_flooded": 0, "roads_at_risk": 0}}) + "\n\nส่งเป็น JSON ตาม schema เท่านั้น"
    assert without_clock(obj.ai) == {
        "water": {"outlook": "โอ", "dams": {"เขื่อนX": "โน้ต"}},
        "provinces": {"overview": "ภาพรวม", "items": {"ชัยนาท": {"risk": "flood", "outlook": "o", "advice": "a"}}},
        "roads": {"overview": "ถนน", "items": {}},
        "summary": {"headline": "หัว", "summary": "ส", "actions": ["ก"]},
        "model": "fake-model"}
    assert obj.ai_sig == '[[], [["ชัยนาท", "flood", 55]], 0, 0]'


def test_north_route_characterisation(tmp_path, monkeypatch):
    fake = FakeLLM([{"headline": "หัว", "now": "ตอนนี้", "next7": "7วัน",
                     "provinces": [{"province": "ชัยนาท", "outlook": "o", "advice": "a"}], "actions": ["ก", "ข"]}])
    monkeypatch.setattr(local_llm, "default", fake)
    obj = nr.NorthRoute(str(tmp_path), None)
    obj.data = {"dates": ["2026-12-16", "2026-12-17"],
                "provinces": [{"province": "ชัยนาท", "areas": ["แม่น้ำน่าน"], "days": [{"below_cm": 40}, {"below_cm": -10}],
                               "label": "ใกล้ล้นตลิ่ง", "level": "flood", "peak_day": 1, "trend_from": None, "now_level": "watch"}],
                "dams": [{"name": "เขื่อนX", "storage": 100.5, "normal": 200.0, "storage_7d": 120, "released_m3s": 5.0, "full_day": None}]}
    obj.analyse()
    facts = {"dates": ["2026-12-16", "2026-12-17"],
             "provinces": [{"province": "ชัยนาท", "areas": ["แม่น้ำน่าน"], "below_bank_cm": [40, -10], "level": "ใกล้ล้นตลิ่ง",
                            "peak_day": 1, "trend_from": None, "rain7": 0}],
             "dams": [{"name": "เขื่อนX", "storage_mcm": 100.5, "normal_mcm": 200.0, "storage_7d_mcm": 120, "released_m3s": 5.0,
                       "full_in_days": None}]}
    assert len(fake.calls) == 1
    assert fake.calls[0]["messages"][0]["content"] == nr.PROMPT
    assert user_text(fake.calls[0]["messages"]) == f"ข้อมูล (JSON):\n{dumps(facts)}\n\nส่งเป็น JSON ตาม schema เท่านั้น"
    assert fake.calls[0]["max_tokens"] == 4000
    assert without_clock(obj.ai) == {"headline": "หัว", "now": "ตอนนี้", "next7": "7วัน",
                                     "provinces": {"ชัยนาท": {"outlook": "o", "advice": "a"}}, "actions": ["ก", "ข"],
                                     "model": "fake-model"}
    assert obj.ai_sig == '[["ชัยนาท", "flood", 1, "watch"]]'


def test_bkk_districts_characterisation(tmp_path, monkeypatch):
    zone = bkk.ZONE_OF["บางรัก"]
    fake = FakeLLM([{"overview": "o", "districts": [{"district": "บางรัก", "summary": "s", "advice": "a"}]}])
    monkeypatch.setattr(local_llm, "default", fake)
    obj = bkk.BkkDistricts(str(tmp_path), {})
    obj.data = {"districts": [{"district": "บางรัก", "zone": zone, "level": "medium", "score": 40, "label": "ปานกลาง",
                               "why": ["คลองล้นตลิ่ง 1 จุด"],
                               "canals": {"count": 3, "overflow": 1, "high": 0, "rising": 0,
                                          "fullest": {"name": "คลองX", "pct": 110.0}, "top": []},
                               "river": {"gauges": [], "below_bank": 0.5, "closest": "เจ้าพระยา", "outlook_over": False},
                               "road_cm": 0, "roads": [], "rain24": 0, "rain_next24": 0, "rain_3d": 0, "reports": 0}]}
    obj.analyse()
    facts = [{"district": "บางรัก", "zone": zone, "score": 40, "why": ["คลองล้นตลิ่ง 1 จุด"],
              "canals": {"count": 3, "overflow": 1, "high": 0, "rising": 0, "fullest": "คลองX 110%"},
              "main": "เจ้าพระยา +0.50 ม.", "chao_phraya_over_in_7d": None, "road_cm": None, "rain24": None,
              "rain_next24": None, "rain_3d": None, "reports": None}]
    assert len(fake.calls) == 1
    assert fake.calls[0]["messages"][0]["content"] == bkk.PROMPT
    assert user_text(fake.calls[0]["messages"]) == f"ข้อมูลน้ำรายเขต (JSON):\n{dumps(facts)}\n\nส่งเป็น JSON ตาม schema เท่านั้น"
    assert fake.calls[0]["max_tokens"] == 9000
    assert without_clock(obj.ai) == {"overview": "o", "districts": {"บางรัก": {"summary": "s", "advice": "a"}}, "model": "fake-model"}
    assert obj.ai_sig == '[["บางรัก", "medium"]]'


class Reporter(AiReporter):
    """The smallest subclass: a snapshot in self.data, saved as-is."""
    first_wait, interval, ai_max_age = 0, 1800, 3600
    log = logging.getLogger("test-ai-report")

    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "reporter.json")
        self.lock = threading.Lock()
        self.data = {"n": 1}
        self.ai, self.ai_sig, self.ai_error, self.ai_running = None, None, None, False

    def _state(self):
        return {"data": self.data, "ai": self.ai, "ai_sig": self.ai_sig}


def test_same_sig_inside_max_age_does_not_build(tmp_path, monkeypatch):
    monkeypatch.setattr(local_llm, "default", FakeLLM([]))
    r = Reporter(str(tmp_path))
    r.ai, r.ai_sig = {"overview": "old", "generated_at": int(time.time())}, "S"
    built = []
    r._write_ai("S", lambda: built.append(1) or {"overview": "new"})
    assert built == []
    assert r.ai["overview"] == "old"


def test_model_off_sets_error_and_does_not_build(tmp_path, monkeypatch):
    class Off(FakeLLM):
        def enabled(self):
            return False
    monkeypatch.setattr(local_llm, "default", Off([]))
    r = Reporter(str(tmp_path))
    built = []
    r._write_ai("S", lambda: built.append(1) or {})
    assert built == []
    assert r.ai_error == "ยังไม่ได้ตั้งค่าโมเดล AI (LOCAL_LLM_MODEL)"
    assert r.ai_running is False


def test_failing_build_keeps_old_report_and_clears_running(tmp_path, monkeypatch):
    monkeypatch.setattr(local_llm, "default", FakeLLM([]))
    r = Reporter(str(tmp_path))
    r.ai, r.ai_sig = {"overview": "old", "generated_at": 1}, "OLD"

    def odd_reply():
        raise ValueError("odd reply")
    r._write_ai("NEW", odd_reply)
    assert r.ai == {"overview": "old", "generated_at": 1}
    assert r.ai_sig == "OLD"
    assert r.ai_error == "fake-model: odd reply"
    assert r.ai_running is False


def test_success_stores_report_and_saves(tmp_path, monkeypatch):
    monkeypatch.setattr(local_llm, "default", FakeLLM([]))
    r = Reporter(str(tmp_path))
    assert r.ai is None
    r.ai_error = "old error"
    r._write_ai("NEW", lambda: {"overview": "fresh"})
    assert r.ai["overview"] == "fresh"
    assert r.ai["model"] == "fake-model"
    assert isinstance(r.ai["generated_at"], int) and r.ai["took_s"] >= 0
    assert r.ai_sig == "NEW" and r.ai_error is None and r.ai_running is False
    with open(r.path, encoding="utf-8") as f:
        saved = json.load(f)
    assert saved["ai_sig"] == "NEW" and saved["ai"]["overview"] == "fresh"


def test_ask_passes_caller_module(tmp_path, monkeypatch):
    seen = {}

    class Capture(FakeLLM):
        def chat(self, messages, max_tokens=1200, temperature=0.4, json_schema=None, timeout=None, caller=None):
            seen["caller"] = caller
            return '{"ok": 1}'
    monkeypatch.setattr(local_llm, "default", Capture([]))
    assert Reporter(str(tmp_path))._ask("sys", {"a": 1}, {"type": "object"}, 100) == {"ok": 1}
    assert seen["caller"] == __name__

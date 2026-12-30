"""Chat context builders: never crash on missing data, and put the place the user asked about first."""
from backend.agents import chat_context as ctx
from backend.agents import chat_offline as offline
from backend.agents import chat_route as route
from backend.agents import chat_topics as topics
from backend.agents import chat_service as cs


def test_asked_matches_with_or_without_prefix():
    assert ctx._asked("ฝุ่นบางนาเป็นไง", "เขตบางนา")
    assert ctx._asked("ฝุ่นเขตบางนาเป็นไง", "บางนา")
    assert not ctx._asked("ฝุ่นบางนาเป็นไง", "เขตดินแดง", None, "")


def test_asked_ignores_very_short_names():
    assert not ctx._asked("ถนนสายไหน", "สา")


def test_road_flood_context_puts_named_road_before_district():
    items = [{"road": f"ซอย {i}", "district": "บางนา", "province": "กรุงเทพมหานคร", "level_th": "เฝ้าระวัง", "class": 1}
             for i in range(10)]
    items.append({"road": "ถนนสุขุมวิท", "district": "สวนหลวง", "province": "กรุงเทพมหานคร", "level_th": "ปกติ", "class": 0})
    rr = {"items": items, "counts": {"watch": 10, "none": 1}, "level_th": {"watch": "เฝ้าระวัง", "none": "ปกติ"}, "total": 11}
    lines = ctx.road_flood_context(rr, None, "ถนนสุขุมวิทแถวบางนาน้ำท่วมไหม")
    assert "ถนนสุขุมวิท" in lines[1]


def test_a_road_on_watch_is_not_given_to_the_model_as_flooded():
    watch = {"road": "ถนนนางลิ้นจี่", "district": "สาทร", "level_th": "เฝ้าระวัง", "class": 1, "flood_cm": 0,
             "gauge_at": "ปตร.วัดบางกระเจ้านอก", "gauge_pct": 109.7}
    rr = {"items": [watch], "counts": {"watch": 1}, "level_th": {"watch": "เฝ้าระวัง"}, "total": 1}
    text = "\n".join(ctx.road_flood_context(rr, None, "น้ำท่วมตรงไหนบ้าง"))
    assert "ไม่พบน้ำท่วมบนถนนสายใด" in text and "ถนนนางลิ้นจี่" in text and "ยังไม่พบน้ำบนถนน" in text
    rr["items"] = [dict(watch, **{"class": 2, "level_th": "น้ำท่วม รถผ่านได้", "flood_cm": 12})]
    text = "\n".join(ctx.road_flood_context(rr, None, "น้ำท่วมตรงไหนบ้าง"))
    assert "น้ำบนถนน 12 ซม." in text and "ไม่พบน้ำท่วม" not in text


def test_air_context_lists_asked_station():
    air = {"avg_pm25": 20, "total": 7, "counts": {"good": 7}, "updated_at": 0,
           "items": [{"name": f"สถานี {i}", "area": f"เขตที่ {i}", "province": "กทม.", "pm25": 50 - i, "label": "ดี"} for i in range(6)]
           + [{"name": "ริมถนนบางนา", "area": "เขตบางนา", "province": "กทม.", "pm25": 10, "label": "ดีมาก"}]}
    text = "\n".join(ctx.air_context(air, "ฝุ่นบางนา"))
    assert "ริมถนนบางนา" in text


class _Traffic:
    def get_summary(self, top=8):
        road = {"name": "ถนนพระราม 4", "flow": 30, "level": "ติดขัด", "green_pct": 10, "yellow_pct": 20, "red_pct": 70,
                "red_km": 3, "length_km": 5}
        return {"ready": True, "updated_at": 0, "online": True, "flow_index": 55, "green_pct": 50, "yellow_pct": 30,
                "red_pct": 20, "road_count": 100, "total_km": 900, "history": [], "congested": [road] * 8, "free_flow": []}

    def find_roads_in_text(self, q):
        return []


WATER = {"updated_at": 0, "flood_roads": {"flooding": 2, "slight": 1, "normal": 200, "items": []},
         "river": [], "canals": [], "river_counts": {}, "canal_counts": {}}
AIR = {"avg_pm25": 20, "total": 1, "counts": {}, "updated_at": 0,
       "items": [{"name": "ดินแดง", "area": "เขตดินแดง", "province": "กทม.", "pm25": 20, "label": "ดี"}]}


def test_place_names_do_not_pick_a_topic():
    assert topics.question_topics("ใช้เวลานานไหม จากพระราม 2 ไป สีลม") == ["traffic"]     # สี"ลม" is not wind
    assert topics.question_topics("ปั๊มน้ำมันแถวสีลม") == []
    assert topics.question_topics("สีลมน้ำท่วมไหม") == ["flood"]


def test_offline_route_question_gets_traffic_not_flood():
    reply = offline.rule_based_reply(_Traffic(), "ใช้เวลานานไหม จากพระราม 2 ไป สีลม", WATER, {})
    assert "น้ำท่วมถนน" not in reply and "ถนนพระราม 4" in reply and "flow" not in reply


def test_offline_reply_says_a_jam_may_be_one_way_when_a_camera_sees_a_free_road():
    road = {"name": "ถนนพระราม 4", "flow": 30, "jam_km": 3, "camera": {"state": "clear"}}
    traffic = _Traffic()
    traffic.get_summary = lambda top=8: {"ready": True, "flow_index": 55, "red_pct": 20, "congested": [road]}
    ask = lambda: offline.rule_based_reply(traffic, "รถติดไหม", WATER, {})
    assert "อาจติดฝั่งเดียว" in ask()                          # the list of roads to avoid
    traffic.find_roads_in_text = lambda q: [road]
    assert "อาจติดฝั่งเดียว" in ask()                          # a road named in the question
    road["camera"] = {"state": "confirmed"}
    assert "อาจติดฝั่งเดียว" not in ask()


def test_pick_topics():
    assert cs.pick_topics("น้ำท่วมตรงไหนบ้าง", {})[0] == "flood"
    assert cs.pick_topics("ฝุ่น PM2.5 วันนี้", {})[0] == "air"
    assert cs.pick_topics("สรุปภาพรวมเมือง", {}) == ["traffic", "flood", "weather", "accident", "air"]
    assert cs.pick_topics("พรุ่งนี้ฝนจะตกไหม", {})[0] == "weather"
    assert "predict" in cs.pick_topics("คาดการณ์น้ำท่วมพรุ่งนี้", {})
    assert cs.pick_topics("ไปสีลม", {"route": ["เส้นทาง"]})[:1] == ["route"]
    assert cs.pick_topics("แปลคำว่า hello", {}) == []


def test_build_context_only_asked_topic_within_budget():
    full = cs.build_context(_Traffic(), "ฝุ่นเป็นยังไง", water=WATER, extra={"air": AIR})
    assert "ถนนพระราม 4" in full and "ดินแดง" in full
    cut = cs.build_context(_Traffic(), "ฝุ่นเป็นยังไง", water=WATER, extra={"air": AIR}, max_chars=600)
    assert "ดินแดง" in cut and "ถนนพระราม 4" not in cut
    assert len(cut) <= 600


def test_chat_uses_local_model_and_falls_back(monkeypatch):
    sent = []
    monkeypatch.setattr(cs.llm, "model", "qwen")
    monkeypatch.setattr(cs.llm, "chat", lambda messages, **kw: sent.append(messages) or "ตอบแล้ว")
    out = cs.chat(_Traffic(), [{"role": "user", "content": "น้ำท่วมไหม"}], water=WATER)
    assert out == {"reply": "ตอบแล้ว", "mode": "local", "model": "qwen"}
    assert sent[0][0]["role"] == "system" and "ท่วม 2 จุด" in sent[0][-1]["content"]

    def too_long(messages, **kw):
        raise cs.local_llm.ContextTooLong("n_ctx")
    monkeypatch.setattr(cs.llm, "chat", too_long)
    assert cs.chat(_Traffic(), [{"role": "user", "content": "น้ำท่วมไหม"}], water=WATER)["mode"] == "offline"


def test_patrol_context_formats_counts():
    helmet = {"status": {"today": {"captures": 10, "no_helmet": 2, "helmet": 7, "unclear": 1, "pending": 0}, "total_no_helmet": 5},
              "recent": []}
    lines = ctx.patrol_context(helmet, None, {"counts": {"wrong_way": 3}})
    assert "ไม่สวม 2" in lines[0]
    assert "ย้อนศร 3" in lines[-1]


def test_route_questions():
    assert topics.wants_route("จากบางนาไปสีลม เลี่ยงน้ำท่วม")
    assert topics.wants_route("ไปลาดกระบังทางไหนดี")
    assert not topics.wants_route("ถนนไหนติดที่สุดตอนนี้")
    assert not topics.wants_route("พรุ่งนี้ฝนจะตกไหม")
    assert route._trip_by_pattern("จากบางนาไปสีลมยังไงดี") == ("บางนา", "สีลม")
    assert route._trip_by_pattern("ไปที่เซ็นทรัลเวิลด์ทางไหนดี") == ("", "เซ็นทรัลเวิลด์")


def test_answer_style_matches_question():
    assert "เส้นทาง" in topics.answer_style("จากบางนาไปสีลม", ["traffic"], route=True)
    q = "ตอนนี้ควรเลี่ยงถนนไหน"
    assert "ถนนที่ควรเลี่ยง" in topics.answer_style(q, topics.question_topics(q))
    q = "พรุ่งนี้ฝนจะตกไหม"
    assert "อากาศ" in topics.answer_style(q, topics.question_topics(q))
    assert topics.answer_style("แปลคำว่า hello", []) == ""


ROUTE = {"origin": {"name": "บางนา", "label": "บางนา"}, "destination": {"name": "สีลม", "label": "สีลม"},
         "flood_checked": True, "km": 14.0, "minutes": [32, 42], "roads": [{"name": "ถนนพระราม 4", "km": 8.0}],
         "flood_on_route": [], "wet_on_route": [], "flood_at_ends": [], "jams": [],
         "avoided": [{"name": "ถนนสุขุมวิท 101", "source": "เซ็นเซอร์ กทม.", "depth_cm": 25, "at_km": 3.0}],
         "fastest": {"km": 12.0, "minutes": 28, "roads": ["ถนนสุขุมวิท"], "floods": []},
         "line": [[13.66, 100.6], [13.72, 100.53]], "google_maps": "https://www.google.com/maps/dir/?api=1"}


class _Router:
    def geocode(self, text):
        return {"name": text, "label": text, "lat": 13.7, "lng": 100.5}

    @staticmethod
    def is_here(text):
        return not text

    def plan(self, a, b):
        return ROUTE


def test_route_context_names_the_avoided_flood():
    text = "\n".join(ctx.route_context(ROUTE))
    assert "ถนนพระราม 4" in text and "ถนนสุขุมวิท 101 25 ซม." in text and "32-42 นาที" in text


def test_chat_route_reaches_model_and_browser(monkeypatch):
    sent = []
    monkeypatch.setattr(cs.llm, "model", "qwen")

    def fake(messages, **kw):
        if kw.get("json_schema"):
            return '{"origin": "บางนา", "destination": "สีลม"}'
        sent.append(messages)
        return "ไปทางพระราม 4"
    monkeypatch.setattr(cs.llm, "chat", fake)
    out = cs.chat(_Traffic(), [{"role": "user", "content": "จากบางนาไปสีลม เลี่ยงน้ำท่วม"}], water=WATER, router=_Router())
    assert out["route"] is ROUTE and out["reply"] == "ไปทางพระราม 4"
    assert "เส้นทางที่ระบบคำนวณ" in sent[0][-1]["content"] and "วิธีตอบคำถามนี้" in sent[0][-1]["content"]


def test_chat_route_without_origin_asks_for_it(monkeypatch):
    monkeypatch.setattr(cs.llm, "model", "")
    out = cs.chat(_Traffic(), [{"role": "user", "content": "ไปสีลมทางไหนดี"}], water=WATER, router=_Router())
    assert out["need_location"] and "ใช้ตำแหน่งของฉัน" in out["reply"]
    out = cs.chat(_Traffic(), [{"role": "user", "content": "ไปสีลมทางไหนดี"}], water=WATER, router=_Router(),
                  location={"lat": 13.7, "lng": 100.6})
    assert out["route"] is ROUTE and out["mode"] == "offline" and "ถนนพระราม 4" in out["reply"]


def test_weather_context_lists_days():
    outlook = {"days": [{"day": "พรุ่งนี้", "date": "2026-10-05", "text": "ฝนตก", "rain_mm": 5.0,
                         "rain_hours": "14:00-18:00", "tmin": 25, "tmax": 32}]}
    tmd = {"active": [{"date": "2026-10-04", "title": "ฝนตกหนัก", "summary": "", "bkk": True}]}
    lines = ctx.weather_context(outlook, None, tmd)
    assert "พรุ่งนี้" in lines[1] and "14:00-18:00" in lines[1] and "25-32" in lines[1]
    assert "ฝนตกหนัก" in lines[-1]


AREAS = {"ready": True, "updated_at": 0, "national": {"flow": 90, "total_km": 1000, "red_km": 40},
         "provinces": [
             {"province": "นครราชสีมา", "region": "ภาคอีสาน", "flow": 40, "total_km": 300, "red_km": 25,
              "amphoes": [{"name": "ปากช่อง", "flow": 30, "red_km": 9}, {"name": "สีคิ้ว", "flow": 95, "red_km": 0}]},
             {"province": "เชียงใหม่", "region": "ภาคเหนือ", "flow": 92, "total_km": 200, "red_km": 2, "amphoes": []}]}
PROVINCES = {"updated_at": 0, "counts": {"critical": 1, "flood": 0, "watch": 0, "normal": 1},
             "provinces": [
                 {"province": "พระนครศรีอยุธยา", "region": "ภาคกลาง", "level": "critical", "label": "วิกฤต",
                  "counts": {"overflow": 12, "high": 9, "highways": 3}, "rain": {"max_mm": 42, "place": "นครหลวง"},
                  "gauges": [{"name": "สะพานหัวเวียง", "amphoe": "เสนา", "pct": 129.2, "lat": 14.3, "lng": 100.4}]},
                 {"province": "เชียงใหม่", "region": "ภาคเหนือ", "level": "normal", "label": "ปกติ", "counts": {}, "gauges": []}],
             "ai": {"overview": "ภาคกลางหนักสุด", "provinces": {"พระนครศรีอยุธยา": {"summary": "วิกฤต ล้นตลิ่ง 12 จุด"}}}}


def test_named_places_by_name_alias_and_district():
    assert [p for p, _ in ctx.named_places("อยุธยาน้ำท่วมไหม")] == ["พระนครศรีอยุธยา"]
    assert [p for p, _ in ctx.named_places("จังหวัดเชียงใหม่ฝนตกไหม")] == ["เชียงใหม่"]
    assert ctx.named_places("ปากช่องรถติดไหม", AREAS) == [("นครราชสีมา", ["ปากช่อง"])]
    assert ctx.named_places("รถติดไหม", AREAS) == []


def test_province_traffic_context_puts_asked_district_first():
    lines = ctx.province_traffic_context(AREAS, [("นครราชสีมา", ["ปากช่อง"])])
    text = "\n".join(lines)
    assert "จังหวัดนครราชสีมา" in text and "อ.ปากช่อง: ติดขัด" in text
    assert lines[-1].startswith("จังหวัดที่รถติดที่สุดตอนนี้: นครราชสีมา")


def test_province_flood_context_reads_asked_province_and_worst():
    asked = "\n".join(ctx.province_flood_context(PROVINCES, [("พระนครศรีอยุธยา", [])]))
    assert "วิกฤต ล้นตลิ่ง 12 จุด" in asked and "สะพานหัวเวียง" in asked and "129% ของความสูงตลิ่ง" in asked
    other = "\n".join(ctx.province_flood_context(PROVINCES, []))
    assert "จังหวัดที่น้ำท่วมหนัก" in other and "พระนครศรีอยุธยา" in other


def test_province_question_puts_country_data_first():
    sec = cs.context_sections(_Traffic(), "อยุธยาน้ำท่วมไหม", extra={"areas": AREAS, "provinces": PROVINCES})
    assert sec["named"] == ["พระนครศรีอยุธยา"]
    assert sec["flood"][0].startswith("น้ำท่วมรายจังหวัดทั่วประเทศ")
    assert cs.pick_topics("เชียงใหม่เป็นยังไงบ้าง", {"named": ["เชียงใหม่"]}) == ["traffic", "flood", "weather"]


def test_the_model_is_not_asked_about_data_that_is_still_loading(monkeypatch):
    monkeypatch.setattr(cs.llm, "model", "qwen")
    monkeypatch.setattr(cs.llm, "chat", lambda messages, **kw: "คำตอบจากโมเดล")
    loading = _Traffic()
    loading.get_summary = lambda top=8: {"ready": False}

    def ask(q, traffic=loading, water=None, extra=None):
        return cs.chat(traffic, [{"role": "user", "content": q}], water=water, extra=extra)["reply"]

    assert "กำลังโหลดข้อมูลจราจร" in ask("ตอนนี้ถนนไหนรถติดที่สุด")
    assert "กำลังโหลดข้อมูลน้ำท่วม" in ask("น้ำท่วมกรุงเทพตรงไหนบ้าง")
    no_reading = {"flood_report": {"severity": None, "headline": "ยังไม่มีข้อมูลเครื่องวัดน้ำบนถนน"}}
    assert "กำลังโหลดข้อมูลน้ำท่วม" in ask("น้ำท่วมกรุงเทพตรงไหนบ้าง", extra=no_reading)
    assert ask("เชียงใหม่รถติดไหม") == "คำตอบจากโมเดล"            # other provinces have their own source
    assert ask("แปลคำว่า hello") == "คำตอบจากโมเดล"
    assert ask("ตอนนี้ถนนไหนรถติดที่สุด", traffic=_Traffic()) == "คำตอบจากโมเดล"
    assert ask("น้ำท่วมกรุงเทพตรงไหนบ้าง", water=WATER) == "คำตอบจากโมเดล"


def test_long_question_reaches_model_whole_and_only_old_messages_are_cut(monkeypatch):
    sent = []
    monkeypatch.setattr(cs.llm, "model", "qwen")
    monkeypatch.setattr(cs.llm, "chat", lambda messages, **kw: sent.append(messages) or "ตอบแล้ว")
    old, question = "ฝน" * 750, "แปล" * 375    # 1,500 characters each
    cs.chat(_Traffic(), [{"role": "user", "content": old}, {"role": "assistant", "content": "ตอบ"},
                         {"role": "user", "content": question}], water=WATER)
    prompt = sent[0]
    assert prompt[1]["content"] == old[:800]
    assert question in prompt[-1]["content"]


def test_long_pasted_text_is_not_planned_as_a_trip(monkeypatch):
    monkeypatch.setattr(cs.llm, "model", "qwen")
    monkeypatch.setattr(cs.llm, "chat", lambda messages, **kw: "คำแปล")
    monkeypatch.setattr(cs, "plan_route", lambda *a: {"ask": "หาไม่เจอ"})
    text = "แปลข้อความนี้: เขาเดินทางจากบ้านไปทะเล " + "แล้วก็เล่าเรื่อง" * 60
    assert cs.chat(_Traffic(), [{"role": "user", "content": text}], water=WATER, router=object())["reply"] == "คำแปล"
    assert cs.chat(_Traffic(), [{"role": "user", "content": "จากบ้านไปทะเล"}], water=WATER, router=object())["reply"] == "หาไม่เจอ"


def test_no_room_left_means_no_topic_data_not_all_of_it():
    none = cs.build_context(_Traffic(), "ฝุ่นเป็นยังไง", water=WATER, extra={"air": AIR}, max_chars=0)
    assert "PM2.5" not in none
    assert "PM2.5" in cs.build_context(_Traffic(), "ฝุ่นเป็นยังไง", water=WATER, extra={"air": AIR})

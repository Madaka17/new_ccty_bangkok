"""Chat: the flood report line has no "(None)" when the report has no severity (no data)."""
from backend.agents import chat_context as cc


def test_report_without_severity_prints_no_none():
    lines = cc.road_flood_context(None, {"severity": None, "headline": "ยังไม่มีข้อมูลเครื่องวัดน้ำบนถนน",
                                         "detail": "ยังบอกไม่ได้ว่าถนนไหนน้ำขัง"}, "น้ำท่วมไหม")
    text = "\n".join(lines)
    assert "(None)" not in text and "ยังไม่มีข้อมูลเครื่องวัดน้ำบนถนน" in text

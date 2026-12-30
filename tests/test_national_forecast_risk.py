from backend.water.national_forecast import build_provinces, checked_risk, filling, wet


def dam(name, pct, net, normal=265.0, basin="ping", province="เชียงใหม่"):
    """A projected large dam: `pct` on every day, `net` mcm/day inflow - release."""
    return {"name": name, "province": province, "basin": basin, "pct": pct, "normal": normal, "max": normal * 1.2,
            "storage": pct / 100 * normal, "net": net, "days": [pct] * 7, "pct_7d": pct,
            "full_day": 0 if pct >= 100 else None}


def chiang_mai_today(rising=0):
    """A watch-level province with one gauge on the Ping river at level 4 (over the basin threshold)."""
    return [{"province": "เชียงใหม่", "level": "watch", "label": "เฝ้าระวัง", "summary": "",
             "counts": {"rising": rising} if rising else {}, "center": None,
             "gauges": [{"basin": "ping", "level": 4}], "highways": [], "reports": []}]


def chiang_mai(dams, rain=None, rising=0):
    medium = [{"province": "เชียงใหม่", "pct": 100.0}] * 3
    rain = rain if rain is not None else {"เชียงใหม่": [0.0] * 7}
    out = build_provinces(chiang_mai_today(rising), dams, medium, rain)
    return next(p for p in out if p["province"] == "เชียงใหม่")


def test_full_dam_in_dry_weather_does_not_raise_risk():
    p = chiang_mai([dam("แม่งัด", 102.6, net=0.08)])
    assert p["score"] < 50
    assert "เขื่อนใหญ่เต็มแล้ว" not in p["why"]
    assert "เขื่อนต้นน้ำในลุ่มน้ำเดียวกันจะเต็ม" not in p["why"]


def test_filling_full_dam_still_raises_risk():
    # 5 mcm/day on 265 mcm is 1.9% a day: the dam is still filling
    p = chiang_mai([dam("แม่งัด", 102.6, net=5.0)])
    assert filling(p["dams"][0])
    assert p["score"] >= 50
    assert "เขื่อนใหญ่เต็มแล้ว" in p["why"]


def test_full_dam_with_heavy_rain_counts():
    # the 3 days up to day 2 bring 80 mm, past half of RAIN_FULL_3D, so the full dam counts from day 2 on
    dry = chiang_mai([dam("แม่งัด", 102.6, net=0.08)])
    rain = {"เชียงใหม่": [40.0, 40.0, 0.0, 0.0, 0.0, 0.0, 0.0]}
    wet_p = chiang_mai([dam("แม่งัด", 102.6, net=0.08)], rain=rain)
    assert not wet(wet_p, 1)
    assert wet(wet_p, 2)
    assert wet_p["days"][0]["index"] < 50
    assert wet_p["days"][1]["index"] >= 70
    assert dry["days"][1]["index"] < 50


def test_model_risk_more_than_one_step_away_is_replaced():
    assert checked_risk("normal", "critical") == "critical"
    assert checked_risk("critical", "normal") == "normal"


def test_model_risk_one_step_away_is_kept():
    assert checked_risk("flood", "critical") == "flood"


def test_missing_or_unknown_model_risk_is_the_computed_level():
    assert checked_risk("", "watch") == "watch"
    assert checked_risk(None, "watch") == "watch"
    assert checked_risk("severe", "flood") == "flood"

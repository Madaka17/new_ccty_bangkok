"""A national answer with no water levels or no large dams is a failed refresh: the last good picture stays."""
import pytest

from backend.water import national_forecast as nf
from backend.water import province_flood as pf


def test_province_answer_without_water_levels_keeps_the_last_picture(monkeypatch, tmp_path):
    o = pf.ProvinceFlood(str(tmp_path))
    last = [{"province": "สุพรรณบุรี", "level": "critical"}]
    o.provinces, o.updated_at = last, 1_790_000_000
    monkeypatch.setattr(pf, "_ntw_get", lambda *a, **k: {"result": "error"})
    monkeypatch.setattr(pf.hdms_floods, "national", lambda: [])
    with pytest.raises(RuntimeError):
        o.refresh()
    assert o.provinces == last and o.updated_at == 1_790_000_000 and o.status()["error"]


def test_national_answer_without_large_dams_keeps_the_last_picture(monkeypatch, tmp_path):
    o = nf.NationalForecast(str(tmp_path), pf.ProvinceFlood(str(tmp_path)))
    last = {"updated_at": 1_790_000_000, "dams": [{"name": "ภูมิพล"}]}
    o.data = last
    monkeypatch.setattr(nf, "_ntw_get", lambda *a, **k: {"result": "error"})
    with pytest.raises(RuntimeError):
        o.refresh()
    assert o.data == last and o.status()["error"]

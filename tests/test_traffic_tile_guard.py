"""A bad answer for a traffic tile never replaces a good cached one, and a refresh that reads no roads keeps the last summary."""
import gzip
import os

import mapbox_vector_tile
import pytest

from backend.traffic import traffic_service
from backend.traffic.traffic_service import TrafficService, decode_tile, get_traffic_tile


@pytest.fixture
def tile_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(traffic_service, "TRAFFIC_TILE_DIR", str(tmp_path))
    return tmp_path


def good_tile():
    return gzip.compress(mapbox_vector_tile.encode([{"name": "traffic", "features": [{"geometry": "POINT(0 0)", "properties": {}}]}]))


def test_html_answer_keeps_the_cached_tile(tile_dir, monkeypatch):
    path = tile_dir / "12_1_1.pbf"
    path.write_bytes(good_tile())
    monkeypatch.setattr(traffic_service, "http_get", lambda url, **kw: b"<html>Forbidden</html>")

    data, stale = get_traffic_tile(12, 1, 1, max_age=0)

    assert stale is True
    assert data == good_tile()
    assert path.read_bytes() == good_tile()


def test_empty_tile_is_valid_and_is_cached(tile_dir, monkeypatch):
    path = tile_dir / "12_1_1.pbf"
    path.write_bytes(good_tile())
    monkeypatch.setattr(traffic_service, "http_get", lambda url, **kw: b"")

    data, stale = get_traffic_tile(12, 1, 1, max_age=0)

    assert stale is False
    assert data == b""
    assert decode_tile(data, 12, 1, 1) == {}


def test_refresh_with_no_roads_keeps_the_last_summary(monkeypatch):
    monkeypatch.setattr(traffic_service, "get_traffic_tile", lambda z, x, y, **kw: (b"", False))
    service = TrafficService()
    earlier = {"ready": True, "online": True, "updated_at": 1000, "total_km": 50.0, "roads": [{"name": "Road A"}]}
    service.summary = dict(earlier)

    service.refresh()

    assert service.summary["roads"] == [{"name": "Road A"}]
    assert service.summary["updated_at"] == 1000
    assert service.summary["online"] is False
    assert service.online is False

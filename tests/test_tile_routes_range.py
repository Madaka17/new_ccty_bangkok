"""Tile routes answer 204 without a fetch for tiles no map asks for."""
import gzip
import importlib
import sys
import types
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.traffic.traffic_service import lonlat_to_tile


@pytest.fixture
def traffic_api(monkeypatch):
    before = set(sys.modules)
    stub = types.ModuleType("backend.services")
    stub.__getattr__ = lambda attr: MagicMock(name=attr)
    monkeypatch.setitem(sys.modules, "backend.services", stub)
    module = importlib.import_module("backend.api.traffic")
    calls = []
    monkeypatch.setattr(module, "get_traffic_tile", lambda z, x, y, **kw: (calls.append(("traffic", z, x, y)) or (gzip.compress(b"tile"), False)))
    monkeypatch.setattr(module, "get_osm_tile", lambda z, x, y: (calls.append(("base", z, x, y)) or b"png"))
    app = FastAPI()
    app.include_router(module.router)
    yield TestClient(app), calls
    for name in set(sys.modules) - before:
        if name.startswith("backend.api."):
            sys.modules.pop(name, None)


def bangkok(z):
    return lonlat_to_tile(100.5, 13.75, z)


def far_away(z):   # Berlin
    return lonlat_to_tile(13.4, 52.5, z)


@pytest.mark.parametrize("route, z, x, y", [
    ("/api/traffic/tile/{z}/{x}/{y}.pbf", 4, 8, 5),          # zoom below the traffic layer
    ("/api/traffic/tile/{z}/{x}/{y}.pbf", 13, 0, 0),         # zoom above it
    ("/api/tiles/base/{z}/{x}/{y}.png", 20, 0, 0),           # zoom above the base map
    ("/api/tiles/base/{z}/{x}/{y}.png", 3, 8, 1),            # x past 2^z - 1
    ("/api/tiles/base/{z}/{x}/{y}.png", 3, 1, -1),           # negative y
])
def test_out_of_range_tile_is_204_without_fetch(traffic_api, route, z, x, y):
    client, calls = traffic_api

    r = client.get(route.format(z=z, x=x, y=y))

    assert r.status_code == 204
    assert calls == []


@pytest.mark.parametrize("prefix", ["/api/traffic/tile", "/api/tiles/base"])
def test_tile_away_from_thailand_is_204_above_zoom_six(traffic_api, prefix):
    client, calls = traffic_api
    z = 10
    x, y = far_away(z)
    suffix = ".pbf" if prefix.endswith("tile") else ".png"

    assert client.get(f"{prefix}/{z}/{x}/{y}{suffix}").status_code == 204
    assert calls == []


@pytest.mark.parametrize("prefix", ["/api/traffic/tile", "/api/tiles/base"])
def test_tile_in_thailand_is_fetched(traffic_api, prefix):
    client, calls = traffic_api
    z = 10
    x, y = bangkok(z)
    suffix = ".pbf" if prefix.endswith("tile") else ".png"

    assert client.get(f"{prefix}/{z}/{x}/{y}{suffix}").status_code == 200
    assert len(calls) == 1


@pytest.mark.parametrize("prefix", ["/api/traffic/tile", "/api/tiles/base"])
def test_zoom_six_or_less_stays_open_for_the_whole_view(traffic_api, prefix):
    client, calls = traffic_api
    z = 6
    x, y = far_away(z)
    suffix = ".pbf" if prefix.endswith("tile") else ".png"

    client.get(f"{prefix}/{z}/{x}/{y}{suffix}")

    assert len(calls) == 1

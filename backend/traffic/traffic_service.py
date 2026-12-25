"""
Traffic data service for the Bangkok metropolitan area.

- Pulls Longdo Traffic vector tiles (green / yellow / red road segments),
  decodes them and aggregates congestion per named road.
- Names come from the Longdo base-map vector tiles (road layer), cached on disk
  once so the join works offline.
- Also acts as a tile proxy + disk cache so the web map keeps working when the
  internet drops (last good tiles are served).
"""
import gzip
import json
from backend.core.atomic_file import write_bytes_atomic, write_json_atomic
import math
import os
import threading
import time
import urllib.request

import mapbox_vector_tile

from backend.core.geo import flat_km
from backend.core.instance import DATA_DIR   # cache / db root: instances/production, or instances/test for the test server
from backend.core.instance import PRODUCTION_DIR
from backend.core.log import get_logger

log = get_logger("Traffic")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
# Map tiles are shared by every instance (test server included), kept in the production cache: they
# are big (the offline OSM set is thousands of files), keyed by z/x/y so two writers never clash, and identical for both.
TILE_CACHE_DIR = os.path.join(PRODUCTION_DIR, "cache")
TRAFFIC_TILE_DIR = os.path.join(TILE_CACHE_DIR, "traffic_tiles")
BASE_TILE_DIR = os.path.join(TILE_CACHE_DIR, "longdo_base")
OSM_TILE_DIR = os.path.join(TILE_CACHE_DIR, "osm")
HISTORY_FILE = os.path.join(CACHE_DIR, "traffic_history.json")

TRAFFIC_TILE_URL = "https://msv.longdo.com/maps/traffic/{z}/{x}/{y}.pbf"
BASE_TILE_URL = "https://msv.longdo.com/maps/longdo/{z}/{x}/{y}.pbf"
OSM_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
USER_AGENT = "BKK-Traffic-CCTV/2.0 (personal dashboard)"

# Bangkok + inner metropolitan area (lon_min, lat_min, lon_max, lat_max)
BBOX = (100.30, 13.50, 100.95, 14.05)
ANALYSIS_ZOOM = 12
REFRESH_SECONDS = 60
TRAFFIC_TILE_TTL = 60

COLOR_CLASS = {
    "54C00C": "green",
    "FEDE04": "yellow",
    "FF2020": "red",
}
ROAD_TYPES = {
    "nu:motorway", "nu:trunk", "nu:primary", "nu:secondary", "nu:tertiary",
    "nu:motorway_link", "nu:trunk_link", "nu:primary_link", "nu:expressway",
}
MAX_HISTORY = 864  # 864 x 1 min = 14.4 h
JAM_JOIN_M = 40          # red pieces whose ends are this close (same direction) form one stretch
JAM_MIN_RUN_KM = 0.5     # a red stretch shorter than this is a light / stop, not a jam
CAM_NEAR_KM = 0.6        # a BMA camera this close to a red stretch can confirm or clear it
CAM_ROAD_KM = 0.06       # and it must stand this close to that road, or it counts another road
CAM_FRESH_S = 45 * 60    # BMA camera counts older than this are ignored (scan cycle is up to ~25 min)

for d in (TRAFFIC_TILE_DIR, BASE_TILE_DIR, OSM_TILE_DIR):
    os.makedirs(d, exist_ok=True)


# ---------------------------------------------------------------- tile math
def lonlat_to_tile(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(lat)
    y = int((1.0 - math.log(math.tan(lat_r) + 1 / math.cos(lat_r)) / math.pi) / 2.0 * n)
    return x, y


def tile_to_lonlat(x, y, z):
    n = 2 ** z
    lon = x / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lon, lat


def bbox_tiles(z):
    x0, y0 = lonlat_to_tile(BBOX[0], BBOX[3], z)
    x1, y1 = lonlat_to_tile(BBOX[2], BBOX[1], z)
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def classify_color(hex_color):
    if not hex_color:
        return None
    hex_color = hex_color.upper()
    if hex_color in COLOR_CLASS:
        return COLOR_CLASS[hex_color]
    try:
        r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
    except ValueError:
        return None
    if g > r and g > b:
        return "green"
    if r > 200 and g > 150:
        return "yellow"
    if r > g and r > b:
        return "red"
    return None


def seg_length_km(points):
    total = 0.0
    for (lon1, lat1), (lon2, lat2) in zip(points, points[1:]):
        dx = (lon2 - lon1) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
        dy = (lat2 - lat1) * 110.57
        total += math.hypot(dx, dy)
    return total


def _end_dist_m(p, q):
    """Equirectangular distance in metres between two lon/lat points (fine for Bangkok)."""
    return math.hypot((p[0] - q[0]) * 108000, (p[1] - q[1]) * 111000)


def red_runs(pieces, join_m=JAM_JOIN_M):
    """pieces: list of (direction, line) for the RED pieces of one road; direction is "f" or "r",
    line is a list of (lon, lat). Pieces of the same direction whose end points lie within join_m metres
    are joined (union-find, transitively). Returns a list of runs, longest first, each
    {"km": float, "lat": float, "lon": float} where lat/lon is the km-weighted centre of the run's piece mid-points."""
    n = len(pieces)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    info = []
    for direction, line in pieces:
        info.append((direction, line[0], line[-1], seg_length_km(line), line[len(line) // 2]))
    # Bucket piece ends on a grid of join_m cells, so only ends in neighbouring cells are compared
    # (a long expressway can have hundreds of red pieces; pairwise would hold the GIL on the Pi)
    cell_lon, cell_lat = join_m / 108000, join_m / 111000
    grid = {}
    for i, (direction, s, e, _, _) in enumerate(info):
        for p in (s, e):
            key = (direction, int(p[0] // cell_lon), int(p[1] // cell_lat))
            grid.setdefault(key, []).append((i, p))
    for (direction, cx, cy), ends in grid.items():
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j, q in grid.get((direction, cx + dx, cy + dy), ()):
                    for i, p in ends:
                        if i < j and _end_dist_m(p, q) <= join_m:
                            parent[find(i)] = find(j)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(info[i])
    runs = []
    for members in groups.values():
        km = sum(m[3] for m in members)
        if km <= 0:
            continue
        lat = sum(m[4][1] * m[3] for m in members) / km
        lon = sum(m[4][0] * m[3] for m in members) / km
        runs.append({"km": km, "lat": lat, "lon": lon})
    runs.sort(key=lambda r: -r["km"])
    return runs


def camera_verdict(jam_spots, cams, now, on_road, near_km=CAM_NEAR_KM, fresh_s=CAM_FRESH_S):
    """Fresh online BMA cameras within near_km of any jam spot and on the jammed road (on_road(lon, lat) is true).
    Returns {"state": "clear"|"partial"|"confirmed"|"none", "cameras": [{"camid","title","total","level"}...]} :
    "none" when no such camera; "confirmed" when any such camera is not free; "partial" when the cameras
    are all free but some jam spot has no camera near it (that jam still counts); "clear" when every jam
    spot has a camera near it and all of them are free."""
    near = []
    covered = set()
    for c in cams or []:
        try:
            lat, lon = float(c["latitude"]), float(c["longitude"])
            ts = float(c["ts"])
        except (KeyError, TypeError, ValueError):
            continue
        if c.get("status") != "online" or ts < now - fresh_s:
            continue
        dists = [flat_km(s["lat"], s["lon"], lat, lon) for s in jam_spots or []]
        close = {k for k, d in enumerate(dists) if d <= near_km}
        if not close or not on_road(lon, lat):   # a free side street says nothing about this road
            continue
        covered |= close
        near.append((min(dists), c))
    if not near:
        return {"state": "none", "cameras": []}
    near.sort(key=lambda x: x[0])
    cameras = [{"camid": c.get("camid"), "title": c.get("title"), "total": c.get("total"), "level": c.get("level")}
               for _, c in near[:3]]
    if not all(c.get("level") == "free" for _, c in near):
        state = "confirmed"
    else:
        state = "clear" if len(covered) == len(jam_spots) else "partial"
    return {"state": state, "cameras": cameras}


# ---------------------------------------------------------------- fetching
def http_get(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def get_traffic_tile(z, x, y, max_age=TRAFFIC_TILE_TTL):
    """Return (bytes, is_stale). Bytes are gzip-compressed pbf. Cached for max_age seconds, stale on failure."""
    path = os.path.join(TRAFFIC_TILE_DIR, f"{z}_{x}_{y}.pbf")
    fresh = os.path.exists(path) and (time.time() - os.path.getmtime(path)) < max_age
    if fresh:
        with open(path, "rb") as f:
            return f.read(), False
    try:
        # Longdo's tile cache (tegola) serves the same bytes for hours; a changing query string forces a fresh render
        data = http_get(TRAFFIC_TILE_URL.format(z=z, x=x, y=y) + f"?_={int(time.time())}")
        if data and data[:2] != b"\x1f\x8b":
            data = gzip.compress(data)
        decode_tile(data, z, x, y)   # an answer that is not a tile (an HTML error page) must not replace the cache
        write_bytes_atomic(path, data)
        return data, False
    except Exception:
        if os.path.exists(path):
            with open(path, "rb") as f:
                return f.read(), True
        return b"", True


def get_base_tile(z, x, y):
    path = os.path.join(BASE_TILE_DIR, f"{z}_{x}_{y}.pbf")
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read()
    data = http_get(BASE_TILE_URL.format(z=z, x=x, y=y), timeout=20)
    write_bytes_atomic(path, data)
    return data


def get_osm_tile(z, x, y):
    """Raster base map tile, cached forever (offline after first view)."""
    path = os.path.join(OSM_TILE_DIR, str(z), str(x), f"{y}.png")
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read()
    data = http_get(OSM_TILE_URL.format(z=z, x=x, y=y))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_bytes_atomic(path, data)
    return data


def decode_tile(raw, z, x, y):
    if not raw:
        return {}
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return mapbox_vector_tile.decode(raw, default_options={"y_coord_down": True})


def feature_lonlat(geom, z, x, y, extent=4096):
    """Convert MVT geometry (tile px, y down) to list of lon/lat linestrings."""
    n = 2 ** z
    lines = []
    if geom["type"] == "LineString":
        parts = [geom["coordinates"]]
    elif geom["type"] == "MultiLineString":
        parts = geom["coordinates"]
    else:
        return lines
    for part in parts:
        pts = []
        for px, py in part:
            lon = (x + px / extent) / n * 360.0 - 180.0
            lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + py / extent) / n))))
            pts.append((lon, lat))
        if len(pts) >= 2:
            lines.append(pts)
    return lines


# ---------------------------------------------------------------- road index
class RoadIndex:
    """Grid index of named road segments for nearest-road lookup."""

    CELL = 0.004  # ~ 440 m

    def __init__(self):
        self.grid = {}
        self.count = 0

    def _key(self, lon, lat):
        return (int(lon / self.CELL), int(lat / self.CELL))

    def add(self, name, points):
        for a, b in zip(points, points[1:]):
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            self.grid.setdefault(self._key(*mid), []).append((name, a, b))
            self.count += 1

    @staticmethod
    def _dist(p, a, b):
        # point-to-segment distance in km (equirectangular)
        cosl = math.cos(math.radians(p[1]))
        px, py = p[0] * cosl, p[1]
        ax, ay = a[0] * cosl, a[1]
        bx, by = b[0] * cosl, b[1]
        dx, dy = bx - ax, by - ay
        if dx == 0 and dy == 0:
            t = 0
        else:
            t = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
        cx, cy = ax + t * dx, ay + t * dy
        return math.hypot((px - cx) * 111.32, (py - cy) * 110.57)

    def distance_to_road(self, name, lon, lat, max_km=0.25):
        """Distance (km) from a point to the nearest segment of the named road within max_km, else None."""
        kx, ky = self._key(lon, lat)
        r = int(max_km / (self.CELL * 100)) + 1  # cells to scan (CELL ~ 0.44 km)
        best = None
        for i in range(-r, r + 1):
            for j in range(-r, r + 1):
                for n, a, b in self.grid.get((kx + i, ky + j), ()):
                    if n != name:
                        continue
                    d = self._dist((lon, lat), a, b)
                    if d <= max_km and (best is None or d < best):
                        best = d
        return best

    def nearest(self, lon, lat, max_km=0.06):
        kx, ky = self._key(lon, lat)
        best, best_d = None, max_km
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for name, a, b in self.grid.get((kx + i, ky + j), ()):
                    d = self._dist((lon, lat), a, b)
                    if d < best_d:
                        best, best_d = name, d
        return best


# ---------------------------------------------------------------- service
class TrafficService:
    def __init__(self):
        self.lock = threading.Lock()
        self.road_index = None
        self.summary = {"ready": False, "updated_at": None, "roads": [], "history": []}
        self.history = self._load_history()
        # Optional callable -> list of BMA camera count dicts (see camera_verdict); wired in services.py
        self.camera_counts = None
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.online = True

    def start(self):
        self.thread.start()

    # ---- persistence
    def _load_history(self):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)[-MAX_HISTORY:]
        except Exception:
            return []

    def _save_history(self):
        try:
            write_json_atomic(HISTORY_FILE, self.history[-MAX_HISTORY:])
        except Exception:
            pass

    # ---- road names
    def _build_road_index(self):
        idx = RoadIndex()
        z = ANALYSIS_ZOOM
        for x, y in bbox_tiles(z):
            try:
                tile = decode_tile(get_base_tile(z, x, y), z, x, y)
            except Exception as e:
                log.warning(f"base tile {z}/{x}/{y} failed: {e}")
                continue
            layer = tile.get("road")
            if not layer:
                continue
            for feat in layer["features"]:
                props = feat["properties"]
                name = props.get("name_l") or props.get("name_e")
                if not name or props.get("type") not in ROAD_TYPES:
                    continue
                for line in feature_lonlat(feat["geometry"], z, x, y, layer.get("extent", 4096)):
                    idx.add(name, line)
        log.info(f"Road index ready: {idx.count} segments")
        return idx

    # ---- traffic aggregation
    def refresh(self):
        z = ANALYSIS_ZOOM
        roads = {}
        totals = {"green": 0.0, "yellow": 0.0, "red": 0.0}
        stale_tiles = 0
        for x, y in bbox_tiles(z):
            raw, stale = get_traffic_tile(z, x, y)
            stale_tiles += 1 if stale else 0
            try:
                tile = decode_tile(raw, z, x, y)
            except Exception:
                continue
            layer = tile.get("traffic")
            if not layer:
                continue
            for feat in layer["features"]:
                props = feat["properties"]
                for line in feature_lonlat(feat["geometry"], z, x, y, layer.get("extent", 4096)):
                    km = seg_length_km(line)
                    if km <= 0:
                        continue
                    mid = line[len(line) // 2]
                    name = self.road_index.nearest(*mid) if self.road_index else None
                    for direction, color in (("f", props.get("fillcolor")), ("r", props.get("fillcolor_r"))):
                        cls = classify_color(color)
                        if not cls:
                            continue
                        totals[cls] += km
                        if name:
                            r = roads.setdefault(name, {"name": name, "green": 0.0, "yellow": 0.0, "red": 0.0,
                                                       "spots": {}, "clat": 0.0, "clon": 0.0, "ckm": 0.0,
                                                       "red_pieces": []})
                            r[cls] += km
                            if cls == "red":
                                r["red_pieces"].append((direction, line))
                            # km-weighted centre of the whole road, so every road has a position
                            # (hotspots below exist only where it is red)
                            r["clat"] += mid[1] * km
                            r["clon"] += mid[0] * km
                            r["ckm"] += km
                            if cls == "red":
                                # ~1 km grid cell so nearby red pieces merge into one hotspot
                                cell = (round(mid[1] * 100), round(mid[0] * 100))
                                sp = r["spots"].setdefault(cell, {"lat": 0.0, "lon": 0.0, "km": 0.0})
                                sp["km"] += km
                                sp["lat"] += mid[1] * km
                                sp["lon"] += mid[0] * km

        total_km = sum(totals.values())
        now = time.time()
        try:
            cams = self.camera_counts() if self.camera_counts else []
        except Exception as e:
            log.warning(f"camera counts failed: {e}")
            cams = []
        road_list = []
        for r in roads.values():
            length = r["green"] + r["yellow"] + r["red"]
            if length < 0.3:
                continue
            score = (r["green"] * 1.0 + r["yellow"] * 0.5) / length
            hotspots = sorted(r["spots"].values(), key=lambda sp: -sp["km"])[:3]
            runs = red_runs(r["red_pieces"])
            jam_runs = [run for run in runs if run["km"] >= JAM_MIN_RUN_KM]
            all_spots = [{"lat": round(run["lat"], 5), "lon": round(run["lon"], 5), "km": round(run["km"], 1)}
                         for run in jam_runs]
            jam_spots = all_spots[:3]
            jam_km = round(sum(run["km"] for run in jam_runs), 1)
            # every jam stretch is checked, not only the three kept for the page
            camera = camera_verdict(
                all_spots, cams, now,
                lambda lon, lat, name=r["name"]: self.road_index.distance_to_road(name, lon, lat, CAM_ROAD_KM) is not None,
            ) if jam_km > 0 else {"state": "none", "cameras": []}
            road_list.append({
                "jam_km": jam_km,
                "longest_red_km": round(runs[0]["km"], 1) if runs else 0,
                "jam_spots": jam_spots,
                "camera": camera,
                "name": r["name"],
                "lat": round(r["clat"] / r["ckm"], 5) if r["ckm"] else None,
                "lng": round(r["clon"] / r["ckm"], 5) if r["ckm"] else None,
                "length_km": round(length, 1),
                "red_km": round(r["red"], 1),
                "green_pct": round(100 * r["green"] / length),
                "yellow_pct": round(100 * r["yellow"] / length),
                "red_pct": round(100 * r["red"] / length),
                "flow": round(100 * score),
                "level": "โล่ง" if score >= 0.75 else ("ปานกลาง" if score >= 0.45 else "ติดขัด"),
                # Where the red is, km-weighted centre of each ~1 km cell (used by guidance_service)
                "hotspots": [{"lat": round(sp["lat"] / sp["km"], 5), "lon": round(sp["lon"] / sp["km"], 5),
                              "km": round(sp["km"], 1)} for sp in hotspots if sp["km"] >= 0.2],
            })
        road_list.sort(key=lambda r: (-r["red_km"], r["flow"]))

        flow_index = round(100 * (totals["green"] + 0.5 * totals["yellow"]) / total_km) if total_km else None
        with self.lock:
            self.online = stale_tiles < len(bbox_tiles(z)) / 2
            if not total_km and self.summary.get("roads"):
                # a refresh that read no roads keeps the last good summary, marked offline
                self.online = False
                self.summary = {**self.summary, "online": False}
            else:
                if flow_index is not None and not stale_tiles:
                    self.history.append({"t": int(now), "flow": flow_index,
                                         "red_pct": round(100 * totals["red"] / total_km)})
                    self.history = self.history[-MAX_HISTORY:]
                    self._save_history()
                self.summary = {
                    "ready": True,
                    "online": self.online,
                    "updated_at": int(now),
                    "total_km": round(total_km, 1),
                    "green_pct": round(100 * totals["green"] / total_km) if total_km else 0,
                    "yellow_pct": round(100 * totals["yellow"] / total_km) if total_km else 0,
                    "red_pct": round(100 * totals["red"] / total_km) if total_km else 0,
                    "flow_index": flow_index,
                    "roads": road_list,
                    "road_count": len(road_list),
                }
        log.info(f"refreshed: {len(road_list)} roads, flow index {flow_index}, stale tiles {stale_tiles}")

    def _loop(self):
        try:
            self.road_index = self._build_road_index()
        except Exception as e:
            log.warning(f"road index failed: {e}")
        while True:
            try:
                self.refresh()
            except Exception as e:
                log.warning(f"refresh error: {e}")
            time.sleep(REFRESH_SECONDS)

    # ---- queries
    def get_summary(self, top=8):
        with self.lock:
            s = dict(self.summary)
            roads = s.get("roads", [])
            # Only roads that are actually slow; a long free-flowing road can still have the most red km
            # Only continuous red stretches count as a jam. A free camera does not drop the road: it may face the free
            # side of a road jammed one way, so readers get r["camera"]["state"] and say so instead
            congested = [r for r in roads if r["level"] != "โล่ง" and r.get("jam_km", 0) >= JAM_MIN_RUN_KM]
            s["congested"] = sorted(congested, key=lambda r: (-r["jam_km"], r["flow"]))[:top]
            s["free_flow"] = sorted([r for r in roads if r["flow"] >= 85], key=lambda r: -r["length_km"])[:top]
            s["history"] = list(self.history)
            s.pop("roads", None)
            return s

    def cameras_on_road(self, name, cameras, max_km=0.25):
        """Cameras within max_km of the named road, nearest first."""
        if not self.road_index:
            return []
        out = []
        for c in cameras:
            try:
                lon, lat = float(c['longitude']), float(c['latitude'])
            except (KeyError, TypeError, ValueError):
                continue
            d = self.road_index.distance_to_road(name, lon, lat, max_km)
            if d is not None:
                out.append((d, c))
        out.sort(key=lambda x: x[0])
        return [dict(c, distance_km=round(d, 2)) for d, c in out]

    def get_roads(self, query=None, limit=50):
        with self.lock:
            roads = list(self.summary.get("roads", []))
        if query:
            q = query.strip().lower()
            roads = [r for r in roads if q in r["name"].lower()]
        return roads[:limit]

    def find_roads_in_text(self, text, limit=6):
        """Match road names mentioned in a free-text question."""
        with self.lock:
            roads = list(self.summary.get("roads", []))
        t = text.lower()
        hits = []
        for r in roads:
            name = r["name"].lower()
            key = name.replace("ถนน", "").replace("ถ.", "").strip()
            if key and len(key) >= 3 and key in t:
                hits.append(r)
        return hits[:limit]


traffic = TrafficService()

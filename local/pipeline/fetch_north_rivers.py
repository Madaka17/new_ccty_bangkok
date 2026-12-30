"""
Rebuild config/north_rivers.json, the river centre lines the เส้นทางน้ำเหนือ map draws the water along, from
OpenStreetMap (Overpass API): the Ping, Wang, Yom, Nan, Khwae Noi, Chao Phraya, Sakae Krang and Pa Sak, from the north
down to Bangkok, as lists of [lat, lng] simplified to ~60 m. Some stretches (the Ping below Bhumibol) are
mapped as waterway=canal, so canals with those names are taken too. north_route.py joins them into one network and
finds the stretch of river between each pair of gauges.

Run once, or when the rivers change:  .venv\\Scripts\\python local\\pipeline\\fetch_north_rivers.py
Data © OpenStreetMap contributors, ODbL 1.0.
"""
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOSTS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter")
LICENSE = "© OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright)"

NAMES = ["แม่น้ำปิง", "แม่น้ำวัง", "แม่น้ำยม", "แม่น้ำน่าน", "แม่น้ำเจ้าพระยา", "แม่น้ำสะแกกรัง", "แม่น้ำป่าสัก", "แม่น้ำแควน้อย"]
QUERY = ('[out:json][timeout:280];way["waterway"~"^(river|canal)$"]["name"~"^(' + "|".join(NAMES) + ')$"]'
         '(13.75,98.40,19.95,101.60);out tags geom;')
TOLERANCE = 0.0006    # degrees, ~60 m


def overpass(query, tries=4):
    body = urllib.parse.urlencode({"data": query}).encode()
    for i in range(tries):
        for host in HOSTS:
            try:
                req = urllib.request.Request(host, data=body, headers={"User-Agent": "BKK-StreetSmart/2.0 (map data)"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    return json.loads(r.read().decode("utf-8"))
            except Exception as e:  # noqa: BLE001 - busy server: try the other one, then again
                print(f"  {host}: {str(e)[:80]}")
        time.sleep(15 * (i + 1))
    sys.exit("Overpass unreachable")


def simplify(pts, tol):
    """Douglas-Peucker on [lat, lng] points."""
    if len(pts) < 3:
        return pts
    a, b = pts[0], pts[-1]
    dx, dy = b[1] - a[1], b[0] - a[0]
    norm = math.hypot(dx, dy) or 1e-12
    far, idx = 0.0, 0
    for i, p in enumerate(pts[1:-1], 1):
        d = abs(dy * (p[1] - a[1]) - dx * (p[0] - a[0])) / norm if norm > 1e-12 else math.hypot(p[0] - a[0], p[1] - a[1])
        if d > far:
            far, idx = d, i
    if far <= tol:
        return [a, b]
    return simplify(pts[:idx + 1], tol)[:-1] + simplify(pts[idx:], tol)


def main():
    print("Overpass: rivers ...")
    ways = overpass(QUERY).get("elements") or []
    lines = []
    for w in ways:
        pts = [[round(p["lat"], 5), round(p["lon"], 5)] for p in w.get("geometry") or []]
        if len(pts) >= 2:
            lines.append({"name": (w.get("tags") or {}).get("name", ""), "line": simplify(pts, TOLERANCE)})
    out = {"source": "OpenStreetMap waterway=river centre lines via Overpass API", "license": LICENSE,
           "names": NAMES, "lines": lines}
    path = os.path.join(ROOT, "config", "north_rivers.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    by = {}
    for x in lines:
        by[x["name"]] = by.get(x["name"], 0) + 1
    print(f"{len(lines)} ways, {sum(len(x['line']) for x in lines)} points -> {path} ({os.path.getsize(path) // 1024} KB)", by)


if __name__ == "__main__":
    main()

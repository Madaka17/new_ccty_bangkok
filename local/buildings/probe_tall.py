"""Prototype: tall buildings of greater Bangkok from OpenFreeMap z14 tiles -> GeoJSON; prints counts and size."""
import json, math, sys, time, urllib.request, gzip
from concurrent.futures import ThreadPoolExecutor
import mapbox_vector_tile
Z = 14
W, S, E, N = 100.30, 13.55, 100.95, 14.05
MIN_H = float(sys.argv[1]) if len(sys.argv) > 1 else 30
tj = json.load(urllib.request.urlopen(urllib.request.Request("https://tiles.openfreemap.org/planet", headers={"User-Agent": "BKKStreetSmart/1.0"}), timeout=30))
TPL = tj["tiles"][0]
def tx(lon): return int((lon + 180) / 360 * 2**Z)
def ty(lat): r = math.radians(lat); return int((1 - math.asinh(math.tan(r)) / math.pi) / 2 * 2**Z)
tiles = [(x, y) for x in range(tx(W), tx(E) + 1) for y in range(ty(N), ty(S) + 1)]
def lonlat(x, y, px, py, ext):
    n = 2**Z; lon = (x + px / ext) / n * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1 - py / ext) / n))))
    return [round(lon, 6), round(lat, 6)]
def get(t):
    x, y = t
    req = urllib.request.Request(TPL.format(z=Z, x=x, y=y), headers={"User-Agent": "BKKStreetSmart/1.0", "Accept-Encoding": "gzip"})
    for i in range(3):
        try:
            raw = urllib.request.urlopen(req, timeout=30).read()
            if raw[:2] == b"\x1f\x8b": raw = gzip.decompress(raw)
            return t, raw
        except Exception as e:
            time.sleep(2 * (i + 1)); err = e
    return t, None
feats, all_b, with_h, miss = [], 0, 0, 0
t0 = time.time()
with ThreadPoolExecutor(4) as ex:
    for (x, y), raw in ex.map(get, tiles):
        if raw is None: miss += 1; continue
        d = mapbox_vector_tile.decode(raw, default_options={"y_coord_down": False})
        lay = d.get("building")
        if not lay: continue
        ext = lay.get("extent", 4096)
        for f in lay["features"]:
            all_b += 1
            h = f["properties"].get("render_height") or 0
            if h >= 10: with_h += 1
            if h < MIN_H: continue
            g = f["geometry"]
            polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"] if g["type"] == "MultiPolygon" else []
            for p in polys:
                rings = [[lonlat(x, y, px, py, ext) for px, py in ring] for ring in p]
                feats.append({"type": "Feature", "properties": {"h": round(h, 1), "b": round(f["properties"].get("render_min_height") or 0, 1)},
                              "geometry": {"type": "Polygon", "coordinates": rings}})
out = json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":"))
open(f"tall_{int(MIN_H)}.geojson", "w").write(out)
print(f"tiles {len(tiles)} missing {miss} in {time.time()-t0:.0f}s; buildings {all_b}, >=10m {with_h}, >= {MIN_H}m pieces {len(feats)}; geojson {len(out)/1e6:.1f} MB, gzip {len(gzip.compress(out.encode()))/1e6:.2f} MB")

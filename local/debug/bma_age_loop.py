"""Debug loop: how many BMA cameras the scanner calls stale (no new frame > 20 min), and why."""
import collections, json, sys, time, urllib.request
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
get = lambda p: json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}{p}", timeout=60).read())
st = get("/api/bma/scan/status")
print("scan:", json.dumps({k: v for k, v in st.items() if k != "source"}, ensure_ascii=True)[:600])
print("source:", json.dumps(st.get("source"), ensure_ascii=True)[:400])
items = get("/api/bma/cameras").get("items") or []
now = time.time()
ages = [(now - float(c.get("ts") or 0), c) for c in items]
stale = [(a, c) for a, c in ages if c.get("status") == "online" and a > 1200]
print("cameras", len(items), "status", dict(collections.Counter(c.get("status") for c in items)))
print("STALE >20min:", len(stale))
buckets = collections.Counter(min(int(a // 300) * 5, 60) for a, c in ages if c.get("status") == "online")
print("age buckets (min):", sorted(buckets.items()))
print("sample stale:", [(c.get("camid"), int(a // 60), {k: c.get(k) for k in c if k not in ("name", "lat", "lng", "camid", "ts", "status")}) for a, c in stale[:3]])

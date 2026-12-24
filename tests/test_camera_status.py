"""launch/camera_status.py: a website down on every camera last round gets only a few cameras pulled."""
import importlib.util
import os
import random
import time

_spec = importlib.util.spec_from_file_location(
    "camera_status", os.path.join(os.path.dirname(__file__), "..", "launch", "camera_status.py"))
cs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cs)


def _round(monkeypatch, working, previous):
    cams = [{"camid": f"flood-{i}", "source": "floodbkk", "imgurl": f"https://flood/{i}.jpg"} for i in range(30)]
    cams += [{"camid": "doh-1", "source": "doh", "imgurl": "https://doh/1.jpg"}]
    pulled = []

    def probe(url):
        pulled.append(url)
        if url not in working:
            raise cs.Down("HTTP 500")

    monkeypatch.setattr(cs, "check_sites", lambda port: {})
    monkeypatch.setattr(cs, "bma_states", lambda port: {})
    monkeypatch.setattr(cs, "server", lambda port, path, timeout=60: {"items": cams})
    monkeypatch.setattr(cs, "plan", lambda c, base: (probe, c["imgurl"]))
    return cs.check_round(8000, previous), pulled


def _all_down():
    prev = {f"flood-{i}": {"source": "floodbkk", "state": "down", "reason": "HTTP 500", "url": "x"} for i in range(30)}
    prev["doh-1"] = {"source": "doh", "state": "ok", "reason": "", "url": "x"}
    return prev


def test_dead_website_gets_a_sample_only(monkeypatch):
    data, pulled = _round(monkeypatch, {"https://doh/1.jpg"}, _all_down())
    assert len(pulled) == cs.DEAD_SAMPLE + 1 and data["probed"] == cs.DEAD_SAMPLE + 1
    flood = [r for c, r in data["cameras"].items() if c.startswith("flood-")]
    assert len(flood) == 30 and all(r["state"] == "down" for r in flood)
    assert sum("not pulled" in r["reason"] for r in flood) == 30 - cs.DEAD_SAMPLE


def _first_sample(monkeypatch):
    """Make the random sample of a dead website its first DEAD_SAMPLE cameras (flood-0..2), so a test can say which ones."""
    monkeypatch.setattr(cs.random, "sample", lambda pop, k: list(pop)[:k])


def test_website_back_gets_every_camera_pulled(monkeypatch):
    _first_sample(monkeypatch)
    working = {"https://flood/0.jpg", "https://flood/17.jpg", "https://doh/1.jpg"}
    data, pulled = _round(monkeypatch, working, _all_down())
    assert len(pulled) == 31
    assert data["cameras"]["flood-17"]["state"] == "ok" and data["cameras"]["flood-5"]["reason"] == "HTTP 500"


def test_sample_all_broken_pulls_only_the_sample(monkeypatch):
    _first_sample(monkeypatch)
    working = {f"https://flood/{i}.jpg" for i in range(3, 30)} | {"https://doh/1.jpg"}
    data, pulled = _round(monkeypatch, working, _all_down())
    flood_pulled = [u for u in pulled if u.startswith("https://flood/")]
    assert len(flood_pulled) == cs.DEAD_SAMPLE
    assert data["cameras"]["flood-20"]["state"] == "down" and "not pulled" in data["cameras"]["flood-20"]["reason"]


def test_dead_website_is_not_stuck_on_the_same_cameras(monkeypatch):
    # flood-0..2 are broken for good; the rest work. The sample is random, so over a few rounds
    # some sample must hit a working camera and the whole website gets pulled and marked ok.
    random.seed(0)
    working = {f"https://flood/{i}.jpg" for i in range(3, 30)} | {"https://doh/1.jpg"}
    prev, recovered = _all_down(), None
    for _ in range(20):
        data, pulled = _round(monkeypatch, working, prev)
        if len(pulled) == 31:
            recovered = data
            break
        prev = data["cameras"]
    assert recovered is not None, "website stayed all-down on the same first cameras every round"
    flood_ok = [r for c, r in recovered["cameras"].items() if c.startswith("flood-") and r["state"] == "ok"]
    assert len(flood_ok) == 27


def test_first_round_pulls_everything(monkeypatch):
    _, pulled = _round(monkeypatch, set(), None)
    assert len(pulled) == 31


def _bma_server(monkeypatch, scan, ts_age_min):
    """Fake server: the scanner status is `scan` (a dict, or an exception to raise), one BMA camera seen ts_age_min ago."""
    items = [{"camid": "403", "status": "online", "ts": time.time() - ts_age_min * 60}]

    def fake(port, path, timeout=60):
        if path == "/api/bma/scan/status":
            if isinstance(scan, Exception):
                raise scan
            return scan
        if path == "/api/bma/cameras":
            return {"items": items}
        raise AssertionError(path)

    monkeypatch.setattr(cs, "server", fake)


def test_bma_slow_cycle_is_not_down(monkeypatch):
    _bma_server(monkeypatch, {"last_scan_duration": 1472.6}, 22)
    assert cs.bma_states(8000)["BMA-403"] == (True, "")


def test_bma_older_than_cycle_is_down(monkeypatch):
    _bma_server(monkeypatch, {"last_scan_duration": 1472.6}, 40)
    ok, reason = cs.bma_states(8000)["BMA-403"]
    assert ok is False and reason.startswith("no new frame for 40")


def test_bma_fast_cycle_keeps_20_min_floor(monkeypatch):
    _bma_server(monkeypatch, {"last_scan_duration": 60}, 22)
    assert cs.bma_states(8000)["BMA-403"][0] is False


def test_bma_scan_status_missing_uses_floor(monkeypatch):
    _bma_server(monkeypatch, OSError("scanner not answering"), 22)
    assert cs.bma_states(8000)["BMA-403"][0] is False
    _bma_server(monkeypatch, OSError("scanner not answering"), 5)
    assert cs.bma_states(8000)["BMA-403"][0] is True


def test_fetch_verifies_with_the_bundled_intermediate_certs(monkeypatch):
    """udoncity.go.th omits an intermediate cert: fetch must use extra_ca_context, not the bare default."""
    from backend.core.tls import extra_ca_context

    seen = {}

    class _Resp:
        headers = type("H", (), {"get_content_type": lambda self: "text/html"})()

        def read(self, limit=None):
            return b"ok"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout=None, **kwargs):
        seen.update(kwargs)
        return _Resp()

    monkeypatch.setattr(cs.urllib.request, "urlopen", fake_urlopen)
    cs.fetch("https://example.test/x")
    assert seen.get("context") is extra_ca_context()

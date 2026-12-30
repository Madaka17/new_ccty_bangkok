"""Camera incidents nobody watches any more are cleared by _drop_stale, which the feed loop calls every round."""
import threading
import time

from backend.vision import incident_service as inc

NOW = 1_700_000_000
OLD = NOW - inc.IncidentManager.MAX_ACTIVE - 60


class _Log:
    def __init__(self):
        self.cleared = []

    def clear_incident(self, incident_id):
        self.cleared.append(incident_id)


def _manager(incidents):
    m = object.__new__(inc.IncidentManager)
    m.lock = threading.Lock()
    m.vehicle_log = _Log()
    m.camera_incidents = {camid: dict(v, id=f"{camid}-x", title="Cam", camid=camid) for camid, v in incidents.items()}
    m.longdo, m.longdo_updated, m.provider = [], 0, None
    return m


def test_unseen_old_incident_is_cleared(monkeypatch):
    m = _manager({"c1": {"ts": OLD, "last_seen": OLD}})
    m._drop_stale(now=NOW)
    assert m.status()["camera"] == []
    assert m.vehicle_log.cleared == ["c1-x"]


def test_old_start_with_fresh_last_seen_stays(monkeypatch):
    m = _manager({"c1": {"ts": OLD, "last_seen": NOW - 5}})
    m._drop_stale(now=NOW)
    assert [i["camid"] for i in m.status()["camera"]] == ["c1"]
    assert m.vehicle_log.cleared == []


def test_missing_last_seen_falls_back_to_ts(monkeypatch):
    m = _manager({"c1": {"ts": OLD}, "c2": {"ts": NOW - 5}})
    m._drop_stale(now=NOW)
    assert [i["camid"] for i in m.status()["camera"]] == ["c2"]
    assert m.vehicle_log.cleared == ["c1-x"]


def test_feed_round_clears_stale_even_when_longdo_is_down(monkeypatch):
    m = _manager({"c1": {"ts": OLD, "last_seen": OLD}})
    m._refresh_feed = lambda: (_ for _ in ()).throw(OSError("longdo down"))
    monkeypatch.setattr(inc.IncidentManager, "FEED_INTERVAL", 0)
    monkeypatch.setattr(inc.time, "sleep", lambda s: (_ for _ in ()).throw(SystemExit))
    try:
        m._feed_loop()
    except SystemExit:
        pass
    assert m.status()["camera"] == []
    assert m.vehicle_log.cleared == ["c1-x"]

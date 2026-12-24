"""Longdo incident history: the 24 h list keeps events that the 20-item feed page no longer shows, and survives a restart."""
import json
import threading
import time

from backend.vision import incident_service as inc

ACC = 3
NEAR = (13.8000, 100.5600)     # inside Bangkok (Watthana / Khlong Toei side)
NOW = 1_800_000_000.0


def _item(eid, cleared_ago, title='อุบัติเหตุ ถนนรัชดา'):
    return {'id': f'longdo-{eid}', 'title': title, 'latitude': NEAR[0], 'longitude': NEAR[1],
            'ts': NOW - cleared_ago - 600, 'cleared_ts': NOW - cleared_ago}


def test_merge_keeps_events_gone_from_feed():
    old = [_item(1, 3600)]
    new = [_item(2, 600)]
    merged = inc.merge_recent(old, new, set(), NOW)
    assert [i['id'] for i in merged] == ['longdo-2', 'longdo-1']


def test_merge_drops_older_than_24h():
    old = [_item(1, 25 * 3600), _item(2, 23 * 3600)]
    merged = inc.merge_recent(old, [_item(3, 25 * 3600)], set(), NOW)
    assert [i['id'] for i in merged] == ['longdo-2']


def test_merge_new_copy_wins():
    old = [_item(1, 3600, title='old')]
    new = [_item(1, 1800, title='new')]
    merged = inc.merge_recent(old, new, set(), NOW)
    assert len(merged) == 1
    assert merged[0]['title'] == 'new' and merged[0]['cleared_ts'] == NOW - 1800


def test_merge_drops_events_active_again():
    old = [_item(1, 3600)]
    assert inc.merge_recent(old, [], {'longdo-1'}, NOW) == []


def _feed(monkeypatch, feed):
    body = json.dumps(feed).encode('utf-8')
    monkeypatch.setattr(inc.urllib.request, 'urlopen', lambda req, timeout=None: _Resp(body))


class _Resp:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def _ev(eid, title, desc='', start=None):
    return {'eid': eid, 'type': ACC, 'title': title, 'description': desc, 'icon': '', 'contributor': '',
            'latitude': str(NEAR[0]), 'longitude': str(NEAR[1]),
            'start': start or time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - 600)), 'stop': None}


def _manager(monkeypatch, snapshot_dir):
    monkeypatch.setattr(inc.IncidentManager, '_feed_loop', lambda self: None)    # no background feed thread
    monkeypatch.setattr(inc.IncidentManager, '_client', staticmethod(lambda: (None, None)))

    class _Vehicles:
        def active_incidents(self):
            return []

    return inc.IncidentManager(_Vehicles(), lambda: {}, str(snapshot_dir))


def test_history_survives_restart(monkeypatch, tmp_path):
    cleared = [_ev(1, 'อุบัติเหตุ ถนนรัชดา', desc='การจราจรกลับมาปกติ')]
    m1 = _manager(monkeypatch, tmp_path)
    _feed(monkeypatch, cleared)
    m1._refresh_feed()
    assert [i['id'] for i in m1.recent_longdo()] == ['longdo-1']

    _feed(monkeypatch, [])                 # the feed page no longer shows the event
    m1._refresh_feed()
    assert [i['id'] for i in m1.recent_longdo()] == ['longdo-1']

    m2 = _manager(monkeypatch, tmp_path)   # a restart on the same snapshot folder
    assert [i['id'] for i in m2.recent_longdo()] == ['longdo-1']


def test_bad_shape_file_does_not_stop_start(monkeypatch, tmp_path):
    valid = _item(1, 3600)
    cases = [({}, []),
             ([1], []),
             ([valid, {'id': 'longdo-2', 'title': 'no cleared_ts'}], [valid])]
    for saved, expected in cases:
        (tmp_path / 'longdo_recent.json').write_text(json.dumps(saved), encoding='utf-8')
        m = _manager(monkeypatch, tmp_path)
        assert m.longdo_recent == expected

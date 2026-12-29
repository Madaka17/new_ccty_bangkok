"""A 429 with a retry-after of hours (quota used up): local_llm.Client.chat stops the requests on that key, and
user_reports does not keep the sender of a flood report waiting for a second try."""
import itertools
import time

import pytest
import requests

from backend.core import local_llm
from backend.water import user_reports as ur

OK = b'{"choices":[{"message":{"content":"ok"}}]}'
QUOTA = b'{"error":{"message":"Workspace or model quota limit is reached","code":"dollar_budget_exhausted"}}'
ASK = [{"role": "user", "content": "hi"}]


@pytest.fixture
def gateway(monkeypatch, request):
    """A gateway where each key in .out answers 429 with that retry-after, any other key 200."""
    class Gateway:
        out = {}
        sent = []
        sleeps = []
        ahead = 0.0   # seconds the clock is moved on

    gw = Gateway()
    gw.out, gw.sent, gw.sleeps = {}, [], []

    def post(url, json=None, headers=None, timeout=None):
        key = headers["Authorization"].removeprefix("Bearer ")
        gw.sent.append(key)
        resp = requests.Response()
        resp.status_code = 429 if key in gw.out else 200
        resp._content = QUOTA if key in gw.out else OK
        if key in gw.out:
            resp.headers["retry-after"] = gw.out[key]
        return resp

    real = time.time
    monkeypatch.setattr(local_llm.requests, "post", post)
    monkeypatch.setattr(local_llm.time, "sleep", gw.sleeps.append)
    monkeypatch.setattr(local_llm.time, "time", lambda: real() + gw.ahead)
    monkeypatch.setattr(local_llm, "_usage", local_llm.deque())
    monkeypatch.setattr(local_llm, "_turn", itertools.count())
    # an endpoint of its own per test: what one test learns about a key does not reach the next
    monkeypatch.setenv("LOCAL_LLM_URL", f"http://{request.node.name}.test/v1")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "qwen-test")
    monkeypatch.setenv("LOCAL_LLM_API_KEY", "k1")
    monkeypatch.delenv("LOCAL_LLM_API_KEY_2", raising=False)
    return gw


def _refused(client):
    with pytest.raises(requests.HTTPError) as e:
        client.chat(ASK)
    # user_reports and the patrols read the 429 from the text or the response
    assert "429" in str(e.value) and e.value.response.status_code == 429


def test_used_up_quota_is_asked_once_not_on_every_call(gateway):
    gateway.out = {"k1": "76112"}
    client = local_llm.Client()
    for _ in range(3):
        _refused(client)
    assert gateway.sent == ["k1"]
    assert gateway.sleeps == []
    mine = next(c for c in local_llm.usage(5)["callers"] if c["caller"] == __name__)
    assert mine["calls"] == 3 and mine["errors"] == 3   # launch/ai_status.py still sees the calls failing


def test_model_is_asked_again_within_minutes_after_a_top_up(gateway):
    gateway.out = {"k1": "76112"}
    client = local_llm.Client()
    _refused(client)
    _refused(client)
    assert gateway.sent == ["k1"]
    gateway.out = {}
    gateway.ahead = 700.0
    assert client.chat(ASK) == "ok"
    assert gateway.sent == ["k1", "k1"]


def test_only_the_key_without_quota_is_skipped(gateway, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_API_KEY_2", "k2")
    gateway.out = {"k1": "76112"}
    client = local_llm.Client()
    for _ in range(4):
        assert client.chat(ASK) == "ok"
    assert gateway.sent == ["k1", "k2", "k2", "k2", "k2"]
    assert gateway.sleeps == []


def test_short_rate_limit_is_still_retried(gateway):
    gateway.out = {"k1": "1"}
    client = local_llm.Client()
    _refused(client)
    _refused(client)
    assert gateway.sent == ["k1"] * 6
    assert gateway.sleeps == [*local_llm.RETRY_429] * 2


@pytest.fixture
def reports(gateway, tmp_path, monkeypatch):
    monkeypatch.setattr(ur, "DB_PATH", str(tmp_path / "reports.db"))
    monkeypatch.setattr(ur, "PHOTO_DIR", str(tmp_path / "photos"))
    monkeypatch.setattr(local_llm, "default", local_llm.Client())
    return ur.UserReports()


def _send(reports):
    return reports.create({"lat": 13.7563, "lng": 100.5018, "province": "กรุงเทพมหานคร", "district": "พระนคร",
                           "depth": "shin", "note": "น้ำท่วมถนน"})["status"]


def _report_checks():
    mine = next(c for c in local_llm.usage(5)["callers"] if c["caller"] == ur.__name__)
    return mine["calls"], mine["errors"]


def test_flood_report_does_not_wait_when_the_quota_is_used_up(gateway, reports):
    gateway.out = {"k1": "76112"}
    assert _send(reports) == "pending"      # the call that finds the quota used up
    assert gateway.sleeps == []
    assert _report_checks() == (1, 1)
    assert _send(reports) == "pending"      # the key is paused by now
    reports._retry_pending()                # and so it is for the worker
    assert gateway.sleeps == []
    assert gateway.sent == ["k1"]
    assert _report_checks() == (3, 3)       # one failed call per check, not two


def test_flood_report_is_still_asked_again_when_the_gateway_is_only_busy(gateway, reports):
    gateway.out = {"k1": "1"}
    assert _send(reports) == "pending"
    assert gateway.sleeps == [*local_llm.RETRY_429, 4, *local_llm.RETRY_429]
    assert _report_checks() == (2, 2)

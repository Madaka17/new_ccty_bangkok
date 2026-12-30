"""local_llm.Client: retries, key rotation and 429 logging."""
import itertools

import pytest
import requests

from backend.core import local_llm

ENV = ("LOCAL_LLM_API_KEY", "LOCAL_LLM_API_KEY_2", "VISION_LLM_API_KEY", "VISION_LLM_API_KEY_2", "LOCAL_LLM_URL")
OK = b'{"choices":[{"message":{"content":"ok"}}]}'


def _env(monkeypatch, **values):
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCAL_LLM_URL", "http://gateway.test/v1")
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def _answers(monkeypatch, *codes, body=OK):
    """Each request gets the next status in codes (the last one repeats). Returns the Authorization headers sent."""
    sent = []
    replies = iter(codes)

    def post(url, json=None, headers=None, timeout=None):
        sent.append((headers or {}).get("Authorization"))
        resp = requests.Response()
        resp.status_code = next(replies, codes[-1])
        resp._content = body
        resp.headers["content-type"] = "application/json"
        return resp
    monkeypatch.setattr(local_llm.requests, "post", post)
    return sent


@pytest.fixture
def llm(monkeypatch):
    monkeypatch.setattr(local_llm, "_usage", local_llm.deque())
    monkeypatch.setattr(local_llm, "_turn", itertools.count())
    sleeps = []
    monkeypatch.setattr(local_llm.time, "sleep", sleeps.append)
    return sleeps


def test_429_logs_which_limit_without_the_key(monkeypatch, capsys):
    import pytest
    import requests
    monkeypatch.setattr(local_llm, "_usage", local_llm.deque())
    monkeypatch.setattr(local_llm, "RETRY_429", (0, 0))
    monkeypatch.setenv("LOCAL_LLM_URL", "http://gateway.test/v1")
    resp = requests.Response()
    resp.status_code = 429
    resp._content = (b'{"error":{"message":"Max parallel request limit reached. Hit limit for api_key: '
                     b'3f2a9c1e5b7d4a6f8e0c2b4d6f8a0c1e2b3d4f5a. max_parallel_requests: 3 sk-abc123"}}')
    resp.headers.update({"retry-after": "1", "x-ratelimit-remaining-requests": "0", "content-type": "text/json"})
    calls = []
    monkeypatch.setattr(local_llm.requests, "post", lambda *a, **k: calls.append(1) or resp)
    with pytest.raises(requests.HTTPError):
        local_llm.Client().chat([{"role": "user", "content": "hi"}], caller="tests.x")
    out = capsys.readouterr().out
    assert len(calls) == 3
    assert "[LocalLLM] 429 for tests.x" in out and "max_parallel_requests: 3" in out
    assert "retry-after" in out and "x-ratelimit-remaining-requests" in out
    assert "3f2a9c1e" not in out and "sk-abc123" not in out


def test_two_keys_alternate_between_calls(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1", LOCAL_LLM_API_KEY_2="k2")
    sent = _answers(monkeypatch, 200)
    client = local_llm.Client()
    client.chat([{"role": "user", "content": "hi"}])
    client.chat([{"role": "user", "content": "hi"}])
    assert sent == ["Bearer k1", "Bearer k2"]


def test_429_on_first_key_goes_to_the_other_without_waiting(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1", LOCAL_LLM_API_KEY_2="k2")
    sent = _answers(monkeypatch, 429, 200)
    assert local_llm.Client().chat([{"role": "user", "content": "hi"}]) == "ok"
    assert sent == ["Bearer k1", "Bearer k2"]
    assert llm == []


def test_403_on_first_key_goes_to_the_other(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1", LOCAL_LLM_API_KEY_2="k2")
    sent = _answers(monkeypatch, 403, 200)
    assert local_llm.Client().chat([{"role": "user", "content": "hi"}]) == "ok"
    assert sent == ["Bearer k1", "Bearer k2"]


def test_one_key_403_is_not_retried(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1")
    sent = _answers(monkeypatch, 403)
    with pytest.raises(requests.HTTPError):
        local_llm.Client().chat([{"role": "user", "content": "hi"}])
    assert len(sent) == 1


def test_vision_with_own_key_does_not_inherit_local_second_key(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="l1", LOCAL_LLM_API_KEY_2="l2", VISION_LLM_API_KEY="v1")
    assert local_llm.Client("VISION_LLM").api_keys == ["v1"]


def test_vision_with_own_keys_uses_both(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="l1", LOCAL_LLM_API_KEY_2="l2",
         VISION_LLM_API_KEY="v1", VISION_LLM_API_KEY_2="v2")
    assert local_llm.Client("VISION_LLM").api_keys == ["v1", "v2"]


def test_vision_without_own_key_inherits_both_local_keys(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="l1", LOCAL_LLM_API_KEY_2="l2")
    assert local_llm.Client("VISION_LLM").api_keys == ["l1", "l2"]


def test_nvapi_key_in_429_body_is_not_logged(monkeypatch, llm, capsys):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1")
    monkeypatch.setattr(local_llm, "RETRY_429", (0, 0))
    _answers(monkeypatch, 429, body=b'{"error":{"message":"bad key nvapi-SECRET123abc and tm_live_XYZ789"}}')
    with pytest.raises(requests.HTTPError):
        local_llm.Client().chat([{"role": "user", "content": "hi"}])
    out = capsys.readouterr().out
    assert "SECRET123abc" not in out and "XYZ789" not in out and "<key>" in out


def test_the_wait_after_a_429_does_not_hold_the_slot(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k-slot")
    _answers(monkeypatch, 429, 200)
    client = local_llm.Client()
    free = []
    monkeypatch.setattr(local_llm.time, "sleep", lambda s: free.append(local_llm._slot(client.url, "k-slot")._value))
    assert client.chat([{"role": "user", "content": "hi"}]) == "ok"
    assert free == [local_llm.MAX_PARALLEL]


def _failed_calls():
    """(calls, errors) counted for the test caller."""
    rows = [c for c in local_llm.usage(minutes=30)["callers"] if c["caller"] == "tests.x"]
    return (rows[0]["calls"], rows[0]["errors"]) if rows else (0, 0)


def test_timeout_is_counted_as_one_failed_call(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1")

    def timed_out(*a, **k):
        raise requests.Timeout("read timed out")
    monkeypatch.setattr(local_llm.requests, "post", timed_out)
    with pytest.raises(requests.Timeout):
        local_llm.Client().chat([{"role": "user", "content": "hi"}], caller="tests.x")
    assert _failed_calls() == (1, 1)


def test_refused_connection_is_counted_as_one_failed_call(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1", LOCAL_LLM_API_KEY_2="k2")

    def refused(*a, **k):
        raise requests.ConnectionError("connection refused")
    monkeypatch.setattr(local_llm.requests, "post", refused)
    with pytest.raises(requests.ConnectionError):
        local_llm.Client().chat([{"role": "user", "content": "hi"}], caller="tests.x")
    assert _failed_calls() == (1, 1)


def test_no_free_slot_is_counted_as_one_failed_call(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1")
    monkeypatch.setattr(local_llm, "_slot", lambda url, key: local_llm.threading.Semaphore(0))
    client = local_llm.Client()
    client.timeout = 0.01
    with pytest.raises(RuntimeError, match="no free slot"):
        client.chat([{"role": "user", "content": "hi"}], caller="tests.x")
    assert _failed_calls() == (1, 1)


def test_http_error_reply_is_counted_once(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1")
    _answers(monkeypatch, 500)
    with pytest.raises(requests.HTTPError):
        local_llm.Client().chat([{"role": "user", "content": "hi"}], caller="tests.x")
    assert _failed_calls() == (1, 1)


def test_good_reply_is_counted_once_without_error(monkeypatch, llm):
    _env(monkeypatch, LOCAL_LLM_API_KEY="k1")
    _answers(monkeypatch, 200)
    assert local_llm.Client().chat([{"role": "user", "content": "hi"}], caller="tests.x") == "ok"
    assert _failed_calls() == (1, 0)

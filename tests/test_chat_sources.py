import threading
import time

from backend.agents import chat_sources


def _boom():
    raise RuntimeError("source down")


def test_a_slow_source_does_not_hold_the_answer_and_is_ready_next_time():
    release, calls = threading.Event(), []

    def slow():
        calls.append(1)
        release.wait(10)
        return "water"

    sources = (("t_slow", slow), ("t_fast", lambda: "roads"), ("t_bad", _boom))
    t0 = time.monotonic()
    assert chat_sources.gather(sources, seconds=0.2) == {"t_fast": "roads"}
    assert chat_sources.gather(sources, seconds=0.2) == {"t_fast": "roads"}
    assert time.monotonic() - t0 < 5
    assert len(calls) == 1                                     # the second question joined the running load
    release.set()
    assert chat_sources.gather(sources, seconds=5)["t_slow"] == "water"


def test_a_late_source_gives_its_last_answer_and_a_failed_one_none():
    assert chat_sources.gather((("t_again", lambda: 1),), seconds=5) == {"t_again": 1}
    release = threading.Event()
    assert chat_sources.gather((("t_again", lambda: release.wait(10)),), seconds=0.1) == {"t_again": 1}
    release.set()
    chat_sources.gather((("t_again", lambda: 1),), seconds=5)
    assert chat_sources.gather((("t_again", _boom),), seconds=5) == {}


def test_a_late_source_does_not_give_an_answer_older_than_the_limit(monkeypatch):
    chat_sources.gather((("t_old", lambda: "old"),), seconds=5)
    monkeypatch.setattr(chat_sources, "MAX_AGE_SECONDS", -1)
    release = threading.Event()
    assert chat_sources.gather((("t_old", lambda: release.wait(10)),), seconds=0.1) == {}
    release.set()

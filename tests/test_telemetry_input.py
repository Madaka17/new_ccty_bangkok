"""The telemetry POSTs are public: a body with the wrong types is refused, not a server error."""
import sqlite3

import pytest

from backend.core.telemetry_service import Telemetry


@pytest.mark.parametrize("view", [{}, [], 0, {"a": 1}])
def test_a_view_that_is_no_text_is_refused(tmp_path, view):
    t = Telemetry(str(tmp_path / "t.db"))
    assert t.heartbeat("session-1", view) is False
    assert t.view("session-1", view) is False
    assert t.heartbeat("session-1", None) is True     # an old page sends no view


def test_a_corrupt_db_is_moved_aside_and_a_new_one_works(tmp_path):
    path = tmp_path / "t.db"
    path.write_bytes(b"this is not a sqlite database" * 200)
    t = Telemetry(str(path))
    assert t.view("session-1", "dashboard") is True
    moved = list(tmp_path.glob("t.db.broken-*"))
    assert len(moved) == 1 and moved[0].read_bytes().startswith(b"this is not")


def test_a_locked_db_is_not_moved_aside(tmp_path, monkeypatch):
    def locked(self, path):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(Telemetry, "_open", locked)
    path = tmp_path / "t.db"
    path.write_bytes(b"x")
    with pytest.raises(sqlite3.OperationalError):
        Telemetry(str(path))
    assert path.exists() and not list(tmp_path.glob("*.broken-*"))


def test_a_lone_surrogate_is_refused(tmp_path):
    t = Telemetry(str(tmp_path / "t.db"))
    assert t.view("session-\udc80-abcdef", "dashboard") is False
    assert t.view("session-1", "dash\udc80board") is False

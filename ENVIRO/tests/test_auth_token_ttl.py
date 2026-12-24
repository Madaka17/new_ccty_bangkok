"""server/auth.py: a login token stops working 12 h after it was issued.

Uses the real module (no reload): reloading it would leave other tests bound to a second copy."""
import types

import pytest

from server import auth as auth_module

TTL = 12 * 3600
ROW = {"password_hash": "h", "username": "admin", "role": "admin", "display_name": "Admin"}


class _FakeConn:
    def execute(self, sql, params=()):
        return self

    def fetchone(self):
        return ROW

    def close(self):
        pass


@pytest.fixture
def auth(monkeypatch):
    module = auth_module
    clock = {"now": 1000.0}
    monkeypatch.setattr(module, "time", types.SimpleNamespace(monotonic=lambda: clock["now"]))
    monkeypatch.setattr(module.dbmod, "get_conn", lambda: _FakeConn())
    monkeypatch.setattr(module, "check_password_hash", lambda h, p: True)
    saved = dict(module._tokens)
    module._tokens.clear()
    yield module, clock
    module._tokens.clear()
    module._tokens.update(saved)


def test_token_works_until_ttl(auth):
    module, clock = auth
    token = module.login("admin", "pw")["token"]
    clock["now"] += TTL - 1
    assert module.user_for_token(token)["username"] == "admin"


def test_token_expires_after_ttl_and_is_dropped(auth):
    module, clock = auth
    token = module.login("admin", "pw")["token"]
    clock["now"] += TTL + 1
    assert module.user_for_token(token) is None
    assert token not in module._tokens


def test_logout_still_removes_a_token(auth):
    module, _ = auth
    token = module.login("admin", "pw")["token"]
    module.logout(token)
    assert module.user_for_token(token) is None

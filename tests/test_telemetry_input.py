"""The telemetry POSTs are public: a body with the wrong types is refused, not a server error."""
import pytest

from backend.core.telemetry_service import Telemetry


@pytest.mark.parametrize("view", [{}, [], 0, {"a": 1}])
def test_a_view_that_is_no_text_is_refused(tmp_path, view):
    t = Telemetry(str(tmp_path / "t.db"))
    assert t.heartbeat("session-1", view) is False
    assert t.view("session-1", view) is False
    assert t.heartbeat("session-1", None) is True     # an old page sends no view

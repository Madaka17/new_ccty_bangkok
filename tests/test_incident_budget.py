"""IncidentManager._confirm reserves its hourly slot when it asks: a full cap means no vision call, and 'checking' is cleared."""
from backend.core.hourly_budget import HourlyBudget
from backend.vision import incident_service as inc


def _manager(monkeypatch):
    m = object.__new__(inc.IncidentManager)
    m._budget = HourlyBudget(inc.IncidentManager.MAX_CHECKS_PER_HOUR)
    m.client = object()
    m.provider = "qwen"
    m.asked = []
    m._ask_vision = lambda jpeg, title, cand: m.asked.append(title) or {"kind": "none", "confidence": 0}
    for _ in range(inc.IncidentManager.MAX_CHECKS_PER_HOUR):
        assert m._budget.try_spend()
    return m


def test_confirm_with_full_cap_asks_nothing_and_clears_checking(monkeypatch):
    m = _manager(monkeypatch)
    monkeypatch.setattr(m, "_budget_ok", lambda now: True)   # the pre-check passed, then parallel checks filled the cap
    st = {"checking": True, "last_check": 0.0, "last_anomaly": 0.0}
    cand = {"kind": "stopped", "stopped_s": 60, "persons_near": 0, "moving_pct": 0, "total": 3, "box": (0, 0, 1, 1)}
    m._confirm("cam", "title", cand, b"jpeg", st)
    assert m.asked == []
    assert st["checking"] is False

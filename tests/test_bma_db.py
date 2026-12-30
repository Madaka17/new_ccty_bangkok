"""Opening the BMA database drops the week and month indexes of bma_history, which nothing reads."""
import sqlite3

from backend.bma.bma_db import BmaDatabase


def _indexes(path):
    conn = sqlite3.connect(path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'bma_history'")}
    conn.close()
    return names


def test_open_drops_week_and_month_indexes_only(tmp_path):
    path = str(tmp_path / "v.db")
    BmaDatabase(db_path=path)
    # An old database that still has the two indexes
    conn = sqlite3.connect(path)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_bma_hist_week ON bma_history (week)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_bma_hist_month ON bma_history (month)")
    conn.commit()
    conn.close()
    assert {"idx_bma_hist_week", "idx_bma_hist_month"} <= _indexes(path)

    BmaDatabase(db_path=path)

    names = _indexes(path)
    assert "idx_bma_hist_week" not in names
    assert "idx_bma_hist_month" not in names
    assert {"idx_bma_hist_hour", "idx_bma_hist_cam", "idx_bma_hist_date", "idx_bma_hist_best_time"} <= names

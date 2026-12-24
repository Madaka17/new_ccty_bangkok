"""launch/enviro/lock_accounts.py: a replaced node key is always written to accounts.txt, and the message says so."""
import importlib.util
import os
import sqlite3
import types

import pytest

LOCK_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "launch", "enviro", "lock_accounts.py"))


@pytest.fixture
def lock(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("lock_accounts_under_test", LOCK_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE users (username TEXT, password_hash TEXT)")
    conn.execute("CREATE TABLE real_nodes (node_id TEXT, api_key TEXT)")
    conn.execute("INSERT INTO real_nodes VALUES ('PROTO-01', 'enviro-proto-01-demo-key')")
    fake_db = types.SimpleNamespace(
        init_db=lambda: None,
        get_conn=lambda: conn,
        REAL_NODES=[("PROTO-01", "Prototype", "enviro-proto-01-demo-key", 0, 0, "region")],
    )
    monkeypatch.setattr(module, "dbmod", fake_db)
    monkeypatch.setattr(module, "ACCOUNTS_FILE", str(tmp_path / "accounts.txt"))
    return module


def test_replaced_node_key_is_in_accounts_txt_and_the_message_says_so(lock, capsys, tmp_path):
    lock.main()
    out = capsys.readouterr().out
    assert "Replaced 1 demo secrets" in out
    first_sentence = out.split(". ")[0]
    assert "accounts.txt" in first_sentence
    written = (tmp_path / "accounts.txt").read_text(encoding="utf-8")
    assert "PROTO-01" in written and "X-Node-Key" in written

"""Tests for kuma_setup.py pure logic (no network, no Kuma server)."""
import json
import os
import stat
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import kuma_setup as ks  # noqa: E402


class MonitorSpecTests(unittest.TestCase):
    def setUp(self):
        self.by_name = {m["name"]: m for m in ks.MONITORS}

    def test_expected_monitor_names(self):
        expected = {
            "Pi production", "Pi ENVIRO", "PC AI worker", "Public site",
            "HP Mint test", "DNS router", "Internet", "BMA site",
            "Pi backup → NAS", "PC pull Pi backup", "PC backup → HP Mint",
        }
        self.assertEqual(set(self.by_name), expected)
        self.assertEqual(len(ks.MONITORS), 11)

    def test_notifications_on_for_all_but_hp_mint_test(self):
        for m in ks.MONITORS:
            want = m["name"] != "HP Mint test"
            self.assertEqual(m["notify"], want, m["name"])

    def test_public_site_interval_and_keyword(self):
        m = self.by_name["Public site"]
        self.assertEqual(m["type"], "keyword")
        self.assertEqual(m["url"], "https://bkksmartstreet.com/healthz")
        self.assertEqual(m["keyword"], "ok")
        self.assertEqual(m["interval"], 300)

    def test_bma_site_is_one_request_per_check(self):
        m = self.by_name["BMA site"]
        self.assertEqual(m["url"], "http://www.bmatraffic.com/")
        self.assertEqual(m["interval"], 600)
        self.assertEqual(m["accepted_statuscodes"], ["200-399"])
        self.assertEqual(m["maxretries"], 0)

    def test_push_monitors_have_26h_heartbeat(self):
        for name in ("Pi backup → NAS", "PC pull Pi backup", "PC backup → HP Mint"):
            m = self.by_name[name]
            self.assertEqual(m["type"], "push")
            self.assertEqual(m["interval"], 93600)


class PlanTests(unittest.TestCase):
    def test_fresh_server_creates_everything(self):
        to_create, to_update = ks.plan(set(), ks.MONITORS)
        self.assertEqual(len(to_create), 11)
        self.assertEqual(to_update, [])

    def test_second_run_creates_nothing(self):
        names = {m["name"] for m in ks.MONITORS}
        to_create, to_update = ks.plan(names, ks.MONITORS)
        self.assertEqual(to_create, [])
        self.assertEqual(len(to_update), 11)

    def test_user_monitors_are_never_touched(self):
        names = {"my own monitor", "Pi production"}
        to_create, to_update = ks.plan(names, ks.MONITORS)
        self.assertNotIn("my own monitor", [m["name"] for m in to_create + to_update])
        self.assertEqual([m["name"] for m in to_update], ["Pi production"])


class PushEnvTests(unittest.TestCase):
    def test_write_env_file_mode_600(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "kuma-push.env")
            ks.write_env_file(path, {"PUSH_PI_BACKUP": "http://x/api/push/abc"})
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "PUSH_PI_BACKUP=http://x/api/push/abc\n")
            if os.name != "nt":
                mode = stat.S_IMODE(os.stat(path).st_mode)
                self.assertEqual(mode, 0o600)


class NtfyCheckTests(unittest.TestCase):
    def test_finds_monitor_name_in_poll_output(self):
        lines = "\n".join([
            json.dumps({"event": "message", "title": "[Down] PC AI worker"}),
            json.dumps({"event": "keepalive"}),
        ])
        self.assertTrue(ks.ntfy_has_title(lines, "PC AI worker"))
        self.assertFalse(ks.ntfy_has_title(lines, "Pi production"))


if __name__ == "__main__":
    unittest.main()

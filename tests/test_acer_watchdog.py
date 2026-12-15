"""Tests for the Linux watchdog (launch/pi/bkk-watchdog.sh) and the USB-SSD UAS quirk installer.

The scripts run under bash with fake curl, systemctl and py-spy commands, so the real services are never touched.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")

ROOT = Path(__file__).resolve().parent.parent
PI = ROOT / "launch" / "pi"
WATCHDOG = PI / "bkk-watchdog.sh"
INSTALLER = PI / "install_watchdog_uas.sh"
sys.path[:0] = [str(ROOT / "launch"), str(ROOT / "launch" / "monitor")]
import monitor_watchdog as mw  # noqa: E402

BASH = shutil.which("bash")
PROD_UNIT = "bkk-production"
ENVIRO_UNIT = "bkk-enviro"


def _write_exec(path, body):
    with open(path, "w", newline="\n") as f:
        f.write("#!/bin/bash\n" + body)
    os.chmod(path, 0o755)


@pytest.fixture
def rig(tmp_path):
    """Fake curl/systemctl/py-spy plus a state dir. Tests tweak the control files in `rec` before running."""
    rec = tmp_path / "rec"
    rec.mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    state = tmp_path / "state"
    uptime = tmp_path / "uptime"
    uptime.write_text("100000.00 1.00\n")

    _write_exec(bindir / "curl", (
        'url="${@: -1}"\n'
        'port="${url##*:}"; port="${port%%/*}"\n'
        'echo "$*" >> "$REC/curl.log"\n'
        'cat "$REC/code_$port" 2>/dev/null || echo 200\n'
    ))
    _write_exec(bindir / "systemctl", (
        'echo "$*" >> "$REC/systemctl.log"\n'
        'case "$1" in\n'
        '  is-active) unit="${@: -1}"; [ -e "$REC/inactive_$unit" ] && exit 3; exit 0 ;;\n'
        '  show)\n'
        '    unit="${@: -1}"\n'
        '    case "$*" in\n'
        '      *ActiveEnterTimestampMonotonic*) cat "$REC/mono_$unit" 2>/dev/null || echo 1000000 ;;\n'
        '      *MainPID*) cat "$REC/pid_$unit" 2>/dev/null || echo 1234 ;;\n'
        '    esac ;;\n'
        '  restart) exit 0 ;;\n'
        'esac\n'
        'exit 0\n'
    ))
    _write_exec(bindir / "py-spy", (
        'echo "$*" >> "$REC/pyspy.log"\n'
        'echo "fake stack dump"\n'
    ))

    env = dict(os.environ)
    env.update({
        "REC": str(rec),
        "STATE_DIR": str(state),
        "CURL": str(bindir / "curl"),
        "SYSTEMCTL": str(bindir / "systemctl"),
        "PYSPY": str(bindir / "py-spy"),
        "UPTIME_FILE": str(uptime),
        "GRACE_SECONDS": "300",
        "FAILS_TO_RESTART": "2",
    })

    class Rig:
        pass

    r = Rig()
    r.rec, r.state, r.env, r.uptime = rec, state, env, uptime

    def run():
        return subprocess.run([BASH, str(WATCHDOG)], env=env, capture_output=True, text=True, timeout=120)

    r.run = run
    return r


def _read(path):
    return path.read_text() if path.exists() else ""


def _log(r):
    return _read(r.state / "watchdog.log")


def test_server_up_writes_heartbeat_and_no_log(rig):
    (rig.state).mkdir()
    (rig.state / "fails_8000").write_text("1")
    res = rig.run()
    assert res.returncode == 0, res.stderr
    assert not (rig.state / "fails_8000").exists()
    assert _log(rig) == ""
    assert (rig.state / "heartbeat").read_text().strip() != ""


def test_first_failure_counts_and_logs_warning(rig):
    (rig.rec / "code_8000").write_text("000")
    res = rig.run()
    assert res.returncode == 0, res.stderr
    assert (rig.state / "fails_8000").read_text().strip() == "1"
    assert "production :8000 did not answer (check 1 of 2)" in _log(rig)
    assert "restart" not in _read(rig.rec / "systemctl.log")


def test_second_failure_dumps_stack_and_restarts(rig):
    (rig.rec / "code_8000").write_text("000")
    (rig.state).mkdir()
    (rig.state / "fails_8000").write_text("1")
    res = rig.run()
    assert res.returncode == 0, res.stderr
    assert f"restart {PROD_UNIT}" in _read(rig.rec / "systemctl.log")
    assert "dump --pid 1234" in _read(rig.rec / "pyspy.log")
    dumps = list((rig.state / "dumps").glob("production-*.txt"))
    assert len(dumps) == 1
    assert "fake stack dump" in dumps[0].read_text()
    assert not (rig.state / "fails_8000").exists()
    log = _log(rig)
    assert f"production :8000 down: running systemctl restart {PROD_UNIT}" in log
    assert "(stack dump: dumps/" in log


def test_inactive_unit_is_left_alone(rig):
    (rig.rec / "code_8000").write_text("000")
    (rig.rec / f"inactive_{PROD_UNIT}").write_text("")
    res = rig.run()
    assert res.returncode == 0, res.stderr
    assert "8000" not in _read(rig.rec / "curl.log")
    assert _log(rig) == ""
    assert "restart" not in _read(rig.rec / "systemctl.log")


def test_inside_grace_period_is_not_checked(rig):
    # active for 50 s out of a 100 s uptime: inside the 300 s grace
    rig.uptime.write_text("100.00 1.00\n")
    (rig.rec / "code_8000").write_text("000")
    (rig.rec / f"mono_{PROD_UNIT}").write_text(str(50 * 1000000))
    res = rig.run()
    assert res.returncode == 0, res.stderr
    assert "8000" not in _read(rig.rec / "curl.log")
    assert _log(rig) == ""


def test_log_lines_parse_as_warn_and_restart(rig):
    (rig.rec / "code_8000").write_text("000")
    rig.run()  # first failure -> warn line
    (rig.state / "fails_8000").write_text("1")
    rig.run()  # second failure -> restart line
    lines = [ln for ln in _log(rig).splitlines() if ln.strip()]
    assert len(lines) == 2
    parsed = [mw.parse(ln) for ln in lines]
    assert [p["new"] for p in parsed] == ["warn", "restart"]
    assert all(p["target"] == "production" for p in parsed)


TOKEN = "usb-storage.quirks=152d:0578:u"
DEFAULT_LINE = 'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"'


def _grub(tmp_path, content):
    """Runs add_grub_quirk on a copy of `content`; returns (process result, the edited file)."""
    grub = tmp_path / "grub"
    grub.write_text(content, newline="\n")
    env = dict(os.environ, GRUB_FILE=str(grub))
    script = f'set -euo pipefail; source "{INSTALLER.as_posix()}"; add_grub_quirk'
    res = subprocess.run([BASH, "-c", script], env=env, capture_output=True, text=True, timeout=60)
    return res, grub


def _cmdline_lines(text):
    return [ln for ln in text.splitlines() if ln.startswith("GRUB_CMDLINE_LINUX=")]


def test_grub_empty_cmdline_gets_token_once_and_is_idempotent(tmp_path):
    res, grub = _grub(tmp_path, f'GRUB_TIMEOUT=5\n{DEFAULT_LINE}\nGRUB_CMDLINE_LINUX=""\n')
    assert res.returncode == 0, res.stderr
    out = grub.read_text()
    assert _cmdline_lines(out) == [f'GRUB_CMDLINE_LINUX="{TOKEN}"']
    assert out.count(TOKEN) == 1
    assert DEFAULT_LINE in out.splitlines()
    res2, again = _grub(tmp_path, out)
    assert res2.returncode == 0, res2.stderr
    assert again.read_text() == out


def test_grub_existing_values_keep_them(tmp_path):
    res, grub = _grub(tmp_path, f'{DEFAULT_LINE}\nGRUB_CMDLINE_LINUX="foo"\n')
    assert res.returncode == 0, res.stderr
    out = grub.read_text()
    assert _cmdline_lines(out) == [f'GRUB_CMDLINE_LINUX="foo {TOKEN}"']
    assert DEFAULT_LINE in out.splitlines()


def test_grub_trailing_space_inside_quotes(tmp_path):
    res, grub = _grub(tmp_path, f'{DEFAULT_LINE}\nGRUB_CMDLINE_LINUX="foo "\n')
    assert res.returncode == 0, res.stderr
    out = grub.read_text()
    assert _cmdline_lines(out) == [f'GRUB_CMDLINE_LINUX="foo {TOKEN}"']
    assert out.count(TOKEN) == 1
    assert DEFAULT_LINE in out.splitlines()


def test_grub_token_in_comment_does_not_count_as_present(tmp_path):
    content = f'# old note: {TOKEN}\n{DEFAULT_LINE}\nGRUB_CMDLINE_LINUX=""\n'
    res, grub = _grub(tmp_path, content)
    assert res.returncode == 0, res.stderr
    out = grub.read_text()
    assert _cmdline_lines(out) == [f'GRUB_CMDLINE_LINUX="{TOKEN}"']
    assert f'# old note: {TOKEN}' in out.splitlines()
    assert DEFAULT_LINE in out.splitlines()


def test_grub_token_in_default_line_does_not_count_as_present(tmp_path):
    content = f'GRUB_CMDLINE_LINUX_DEFAULT="{TOKEN}"\nGRUB_CMDLINE_LINUX=""\n'
    res, grub = _grub(tmp_path, content)
    assert res.returncode == 0, res.stderr
    out = grub.read_text()
    assert _cmdline_lines(out) == [f'GRUB_CMDLINE_LINUX="{TOKEN}"']
    assert f'GRUB_CMDLINE_LINUX_DEFAULT="{TOKEN}"' in out.splitlines()


def test_grub_single_quoted_value_fails_and_leaves_file_unchanged(tmp_path):
    original = f"{DEFAULT_LINE}\nGRUB_CMDLINE_LINUX='foo'\n"
    res, grub = _grub(tmp_path, original)
    assert res.returncode != 0
    assert "restored" in res.stderr
    assert grub.read_text() == original


def test_grub_backup_has_timestamp_name(tmp_path):
    _grub(tmp_path, f'{DEFAULT_LINE}\nGRUB_CMDLINE_LINUX=""\n')
    backups = list(tmp_path.glob("grub.bak-*"))
    assert len(backups) == 1
    assert re.fullmatch(r"grub\.bak-\d{8}-\d{6}(-\d+)?", backups[0].name)


def test_installer_sourcing_does_not_run_main():
    # sourcing must not run main(): no install side effects, and the function is available
    script = f'source "{INSTALLER.as_posix()}"; declare -F add_grub_quirk >/dev/null && echo sourced'
    res = subprocess.run([BASH, "-c", script], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "sourced"


def test_installer_creates_monitor_links_as_bkk_only():
    lines = [ln.strip() for ln in INSTALLER.read_text().splitlines()]
    state_lines = [ln for ln in lines if "launch/watchdog/state" in ln]
    assert state_lines, "installer must create the monitor state links"
    assert all(ln.startswith("runuser -u bkk --") for ln in state_lines)
    assert "runuser -u bkk -- ln -sfn /var/lib/bkk-watchdog/watchdog.log launch/watchdog/state/watchdog.log" in lines
    assert "runuser -u bkk -- ln -sfn /var/lib/bkk-watchdog/heartbeat launch/watchdog/state/heartbeat" in lines


def test_default_state_dir_is_root_only_var_lib():
    # root writes the state files, so the default must not sit in a tree the bkk user can write (symlink attack)
    text = WATCHDOG.read_text()
    assert 'STATE_DIR="${STATE_DIR:-/var/lib/bkk-watchdog}"' in text
    assert "/mnt/ssd" not in text


def test_pyspy_is_bounded_with_kill_after():
    assert "timeout -k 5 60" in WATCHDOG.read_text()


def test_rig_never_writes_to_var_lib(rig):
    assert not str(rig.state).startswith("/var/lib")
    assert rig.env["STATE_DIR"] == str(rig.state)


def test_missing_curl_logs_and_never_restarts(rig):
    # a restart needs a working checker: without curl there are no checks and no restarts
    (rig.state).mkdir()
    (rig.state / "fails_8000").write_text("1")
    rig.env["CURL"] = str(rig.rec / "no-such-curl")
    res = rig.run()
    assert res.returncode == 0, res.stderr
    assert "watchdog: curl not found, no checks" in _log(rig)
    assert "restart" not in _read(rig.rec / "systemctl.log")

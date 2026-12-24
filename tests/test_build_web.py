"""launch/build_web.sh: a deploy ("force") must fail loudly without npm or on a failed build."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "launch" / "build_web.sh"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="bash script; the .bat twin is not tested here")


def _bin(tmp_path, name, body=None):
    """A PATH folder with only the tools the script needs, plus an optional fake npm."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for tool in ("bash", "dirname", "cat", "mkdir"):
        if not (bin_dir / tool).exists():
            (bin_dir / tool).symlink_to(shutil.which(tool))
    if body is not None:
        npm = bin_dir / "npm"
        npm.write_text("#!/bin/bash\n" + body)
        npm.chmod(0o755)
    return bin_dir


def _run(tmp_path, bin_dir, *args):
    env = {"PATH": str(bin_dir), "INSTANCE_DIR": str(tmp_path / "instance")}
    return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, cwd=ROOT)


def test_force_without_npm_fails(tmp_path):
    r = _run(tmp_path, _bin(tmp_path, "none"), "force")
    assert r.returncode == 1, r.stdout + r.stderr


def test_start_without_npm_still_exits_zero(tmp_path):
    r = _run(tmp_path, _bin(tmp_path, "none"))
    assert r.returncode == 0, r.stdout + r.stderr


def test_failed_build_fails(tmp_path):
    bin_dir = _bin(tmp_path, "npm", "exit 1\n")
    r = _run(tmp_path, bin_dir, "force")
    assert r.returncode != 0, r.stdout + r.stderr


def test_successful_build_writes_into_instance_dist(tmp_path):
    log = tmp_path / "npm.log"
    body = (f'echo "$@" >> {log}\n'
            'out="${@: -1}"\nmkdir -p "$out" && echo ok > "$out/index.html"\n')
    bin_dir = _bin(tmp_path, "npm", body)
    r = _run(tmp_path, bin_dir, "force")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "instance" / "dist" / "index.html").exists()
    assert "--outDir" in log.read_text()

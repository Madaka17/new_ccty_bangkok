"""launch/production/pull_tested.py: production only moves to a commit whose CI jobs all passed."""
import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = ROOT / "launch" / "production" / "pull_tested.py"


def _run(name, conclusion="success", status="completed", app="github-actions"):
    return {"name": name, "status": status, "conclusion": conclusion, "app": {"slug": app}}


PASSED = [_run("web"), _run("python"), _run("enviro")]


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def deploy(tmp_path, monkeypatch):
    """The module pointed at a production clone that is one commit behind its origin."""
    spec = importlib.util.spec_from_file_location("pull_tested_under_test", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    origin, prod = tmp_path / "origin", tmp_path / "prod"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "old")
    _git(tmp_path, "clone", "-q", str(origin), str(prod))
    _git(origin, "commit", "-q", "--allow-empty", "-m", "new")
    mod.old, mod.new = _git(prod, "rev-parse", "HEAD"), _git(origin, "rev-parse", "HEAD")
    monkeypatch.setattr(mod, "ROOT", prod)
    return mod


def test_moves_to_a_commit_that_passed(deploy, monkeypatch):
    asked = []
    monkeypatch.setattr(deploy, "fetch_checks", lambda sha: asked.append(sha) or PASSED)
    assert deploy.main() == 0
    assert asked == [deploy.new]
    assert _git(deploy.ROOT, "rev-parse", "HEAD") == deploy.new


@pytest.mark.parametrize("runs", [
    [],
    PASSED[:2],
    [*PASSED[:2], _run("enviro", "failure")],
    [*PASSED[:2], _run("enviro", None, "in_progress")],
    [*PASSED, _run("web", "failure")],
    [*PASSED[:2], _run("enviro", app="other-app")],
])
def test_stays_put_when_ci_did_not_pass(deploy, monkeypatch, runs):
    monkeypatch.setattr(deploy, "fetch_checks", lambda sha: runs)
    assert deploy.main() == 1
    assert _git(deploy.ROOT, "rev-parse", "HEAD") == deploy.old


def test_stays_put_when_github_is_unreachable(deploy, monkeypatch):
    def down(sha):
        raise OSError("no network")
    monkeypatch.setattr(deploy, "fetch_checks", down)
    assert deploy.main() == 1
    assert _git(deploy.ROOT, "rev-parse", "HEAD") == deploy.old


def test_refuses_another_branch(deploy, monkeypatch):
    monkeypatch.setattr(deploy, "fetch_checks", lambda sha: PASSED)
    _git(deploy.ROOT, "checkout", "-q", "-b", "feature")
    assert deploy.main() == 1
    assert _git(deploy.ROOT, "rev-parse", "HEAD") == deploy.old


def test_refuses_unpushed_local_commits(deploy, monkeypatch):
    monkeypatch.setattr(deploy, "fetch_checks", lambda sha: PASSED)
    _git(deploy.ROOT, "pull", "-q", "--ff-only")
    _git(deploy.ROOT, "commit", "-q", "--allow-empty", "-m", "local")
    assert deploy.main() == 1


def test_deploy_file_has_no_ungated_pull():
    commands = [line for line in (ROOT / ".deploy").read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#")]
    assert commands
    for line in commands:
        assert "pull_tested.py" in line and "git pull" not in line

"""Update a production checkout to origin/main, but only when GitHub Actions passed on that exact commit.

    python launch/production/pull_tested.py

Used by .deploy instead of a bare `git pull`. Never restarts anything. Exit 0 when the checkout is at the
tested commit, 1 when it was refused (the checkout is then left as it was).
"""
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPO = "Madaka17/new_ccty_bangkok"
REQUIRED = ("web", "python", "enviro")  # job names in .github/workflows/tests.yml


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def fetch_checks(sha):
    # the repo is public, so no token is needed
    url = f"https://api.github.com/repos/{REPO}/commits/{sha}/check-runs?per_page=100"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "deploy"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)["check_runs"]


def not_passed(runs):
    """The required jobs that did not succeed, as "name: state". One job can have several runs; all must succeed."""
    bad = []
    for name in REQUIRED:
        states = [r["conclusion"] or r["status"] for r in runs
                  if r["name"] == name and r["app"]["slug"] == "github-actions"]
        if not states:
            bad.append(f"{name}: no run")
        bad += [f"{name}: {s}" for s in states if s != "success"]
    return bad


def main():
    try:
        branch = git("rev-parse", "--abbrev-ref", "HEAD")
        if branch != "main":
            print(f"deploy refused: production must be on main, not {branch}", file=sys.stderr)
            return 1
        git("fetch", "origin", "main")
        sha = git("rev-parse", "FETCH_HEAD")
        bad = not_passed(fetch_checks(sha))
        if bad:
            print(f"deploy refused: {sha[:7]} has not passed CI ({', '.join(bad)})", file=sys.stderr)
            return 1
        git("merge", "--ff-only", sha)
        if git("rev-parse", "HEAD") != sha:
            print("deploy refused: this checkout has commits that are not on origin/main", file=sys.stderr)
            return 1
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError) as e:
        print(f"deploy refused: {e}", file=sys.stderr)
        return 1
    print(f"at {sha[:7]}, CI passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

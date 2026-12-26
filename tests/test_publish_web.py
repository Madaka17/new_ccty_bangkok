"""launch/publish_web.py: a new web UI build goes live without ever breaking the page being served."""
import importlib.util
import subprocess
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "launch" / "publish_web.py"


@pytest.fixture
def mod():
    spec = importlib.util.spec_from_file_location("publish_web_under_test", _SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def inst(tmp_path):
    (tmp_path / "dist" / "assets").mkdir(parents=True)
    (tmp_path / "dist" / "index.html").write_text("old")
    (tmp_path / "dist" / "assets" / "old.js").write_text("old")
    return tmp_path


def test_publishes_new_build_and_keeps_old_assets(mod, inst, monkeypatch):
    def npm(web, *args):
        if args[0] == "run":
            new = Path(args[args.index("--outDir") + 1])
            (new / "assets").mkdir(parents=True)
            (new / "index.html").write_text("new")
            (new / "assets" / "new.js").write_text("new")
    monkeypatch.setattr(mod, "npm", npm)
    assert mod.main(["x", str(inst), str(inst)]) == 0
    assert (inst / "dist" / "index.html").read_text() == "new"
    assert {p.name for p in (inst / "dist" / "assets").iterdir()} == {"old.js", "new.js"}
    assert not (inst / "dist_next").exists()


def test_failed_build_leaves_the_live_page(mod, inst, monkeypatch):
    def npm(web, *args):
        raise subprocess.CalledProcessError(1, "npm")
    monkeypatch.setattr(mod, "npm", npm)
    assert mod.main(["x", str(inst), str(inst)]) == 1
    assert (inst / "dist" / "index.html").read_text() == "old"

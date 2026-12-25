"""Text from feeds, the database and forms must reach the page as text, and the page must allow no inline script."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
EVIL = "<img src=x onerror=alert(1)>"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_rows_print_html_as_text():
    core = (FRONTEND / "js/core.js").read_text(encoding="utf-8")
    helpers = "".join(line + "\n" for line in core.splitlines() if re.match(r"function (escTip|escUrl)\(", line))
    esc = re.search(r"function escHtml\(s\)\{\n.*?\n\}\n", core, re.S).group(0)
    admin = re.search(r"function renderAuditRows.*?\n\}\n", (FRONTEND / "js/admin.js").read_text(encoding="utf-8"), re.S).group(0)
    script = esc + helpers + admin + f"""
const evil = {EVIL!r};
const out = renderAuditRows([{{ts: 0, username: evil, action: evil}}]);
if(out.includes('<img')) throw new Error(out);
if(escTip(evil).includes('&lt;img')) throw new Error('data-tip needs two rounds');
if(escUrl('javascript:alert(1)') !== '#' || escUrl('https://a.b/?x="') !== 'https://a.b/?x=&quot;') throw new Error('url');
"""
    subprocess.run(["node", "-e", script], check=True, timeout=30)


def test_page_has_no_inline_script():
    files = [FRONTEND / "index.html", *sorted((FRONTEND / "js").glob("*.js"))]
    for f in files:
        s = f.read_text(encoding="utf-8")
        assert not re.search(r"\son[a-z]+=[\"']", s), f.name
    assert not re.search(r"<script(?![^>]*\bsrc=)", files[0].read_text(encoding="utf-8"))


def test_csp_allows_no_inline_script(client):
    csp = client.get("/").headers["Content-Security-Policy"]
    script = next(d for d in csp.split("; ") if d.startswith("script-src"))
    assert "'self'" in script and "unsafe" not in script


def test_test_alert_takes_only_the_listed_regions(client, make_user):
    username, password = make_user(username="op", password="pw-12345", role="operator")
    token = client.post("/api/auth/login", json={"username": username, "password": password}).get_json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/admin/test-alert", json={"level": 1, "region": EVIL}, headers=headers).status_code == 400
    assert client.post("/api/admin/test-alert", json={"level": 1, "region": ["x"]}, headers=headers).status_code == 400
    page = (FRONTEND / "js/admin.js").read_text(encoding="utf-8")
    for region in re.search(r"const regionOptions = \[(.*?)\]", page).group(1).split(","):
        r = client.post("/api/admin/test-alert", json={"level": 1, "region": region.strip("' ")}, headers=headers)
        assert r.status_code == 200, region

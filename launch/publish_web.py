"""Build the web UI of a checkout and put it into an instance folder that may be serving visitors right now.

    python launch/publish_web.py <checkout> <instance-dir>

Builds into dist_next first, so a failed build leaves the live dist untouched. Then the new files are copied over
dist with index.html last: a visitor gets the old page or the new one, never a page whose files are missing.
"""
import shutil
import subprocess
import sys
from pathlib import Path


def npm(web, *args):
    exe = shutil.which("npm")  # npm.cmd on Windows, which subprocess does not find by the bare name
    if not exe:
        raise OSError("npm not found: install Node.js")
    subprocess.run([exe, *args], cwd=web, check=True)


def publish(checkout, instance):
    web, instance = Path(checkout).resolve() / "web", Path(instance).absolute()
    new, live = instance / "dist_next", instance / "dist"
    npm(web, "ci")
    npm(web, "run", "build", "--", "--outDir", str(new), "--emptyOutDir")
    shutil.copytree(new, live, dirs_exist_ok=True,
                    ignore=lambda folder, names: ["index.html"] if Path(folder) == new else [])
    shutil.copy2(new / "index.html", live / "index.html")
    shutil.rmtree(new)


def main(argv):
    if len(argv) != 3:
        print("usage: publish_web.py <checkout> <instance-dir>", file=sys.stderr)
        return 2
    try:
        publish(argv[1], argv[2])
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"web UI not published: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

#!/usr/bin/env bash
# Put code on the TEST server (:8001) of the Linux PC. Production is not touched. Run it as your own account.
#   bash launch/test/deploy.sh            what is in the test folder now, uncommitted edits included
#   bash launch/test/deploy.sh <branch>   switch the test folder to the newest version of that branch first
set -euo pipefail
TEST="${BKK_TEST_DIR:-/srv/bkk/new_ccty_bangkok-test}"

# One function, so bash has read the whole script before git replaces this file
main() {
    cd "$TEST"
    if [ $# -gt 0 ]; then
        if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
            echo "not deployed: $TEST has uncommitted edits. Commit them before switching branch." >&2
            exit 1
        fi
        git fetch origin
        git switch "$1"
        git merge --ff-only "origin/$1"
    fi
    python3 launch/publish_web.py . instances/test
    sudo systemctl restart bkk-test
    # /healthz may say 503 while a feed is still loading; any answer from the page means the server is up
    if ! curl -fsS -o /dev/null --retry 45 --retry-delay 2 --retry-connrefused http://127.0.0.1:8001/; then
        echo "the test server does not answer. Log: sudo journalctl -u bkk-test -n 50" >&2
        exit 1
    fi
    echo "TEST is up: http://localhost:8001  ($(git rev-parse --abbrev-ref HEAD) $(git rev-parse --short HEAD))"
}
main "$@"; exit

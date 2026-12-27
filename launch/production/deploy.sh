#!/usr/bin/env bash
# Put origin/main on PRODUCTION (:8000) and ENVIRO (:5050) of the Linux PC. Needs sudo.
# Stops before any restart when CI did not pass on that commit or the web UI does not build.
# The code and the served web UI (instances/production/dist) can belong to different accounts: each step runs as the
# owner of what it writes, so no permission of the live site has to be widened.
set -euo pipefail
cd /   # find fails when its account cannot enter the folder this was started from, such as a private home
PROD="${BKK_PROD_DIR:-/srv/bkk/new_ccty_bangkok}"
LIVE="$PROD/instances/production/dist"
UNITS="bkk-production bkk-enviro bkk-monitor-web bkk-monitor-collector bkk-camera-status"

# One function, so bash has read the whole script before git replaces this file
main() {
    local code web locked
    code="$(sudo stat -c %U "$PROD/.git")"
    web="$(sudo stat -c %U "$LIVE")"
    as_code() { sudo -u "$code" env npm_config_cache=/var/tmp/bkk-npm-cache "$@"; }
    as_web() { sudo -u "$web" "$@"; }

    as_code test -w "$PROD/web" || { echo "not deployed: $code cannot write $PROD/web" >&2; exit 1; }
    locked="$(as_web find "$LIVE" ! -writable -print -quit)"
    [ -z "$locked" ] || { echo "not deployed: $web cannot write $locked" >&2; exit 1; }

    as_code python3 "$PROD/launch/production/pull_tested.py"

    STAGE="$(as_code mktemp -d /var/tmp/bkk-web.XXXXXX)"
    trap 'sudo -u "$(sudo stat -c %U "$STAGE")" rm -rf "$STAGE"' EXIT
    as_code chmod 755 "$STAGE"
    as_code python3 "$PROD/launch/publish_web.py" "$PROD" "$STAGE"
    # index.html last: a visitor gets the old page or the new one, never a page whose files are missing
    as_code mv "$STAGE/dist/index.html" "$STAGE/index.html"
    as_code chmod -R a+rX "$STAGE"
    as_web cp -R "$STAGE/dist/." "$LIVE/"
    as_web cp "$STAGE/index.html" "$LIVE/index.html"

    # shellcheck disable=SC2086
    sudo systemctl restart $UNITS
    if ! curl -fsS -o /dev/null --retry 45 --retry-delay 2 --retry-connrefused http://127.0.0.1:8000/; then
        echo "production does not answer. Log: sudo journalctl -u bkk-production -n 50" >&2
        exit 1
    fi
    echo "PRODUCTION is up on the new code"
}
main "$@"; exit

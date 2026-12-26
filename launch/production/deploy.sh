#!/usr/bin/env bash
# Put origin/main on PRODUCTION (:8000) and ENVIRO (:5050) of the Linux PC. Needs sudo.
# Stops before any restart when CI did not pass on that commit or the web UI does not build.
set -euo pipefail
PROD="${BKK_PROD_DIR:-/srv/bkk/new_ccty_bangkok}"
UNITS="bkk-production bkk-enviro bkk-monitor-web bkk-monitor-collector bkk-camera-status"

# One function, so bash has read the whole script before git replaces this file
main() {
    local owner
    owner="$(sudo stat -c %U "$PROD/.git")"
    as_owner() { sudo -u "$owner" env npm_config_cache=/var/tmp/bkk-npm-cache "$@"; }
    for d in "$PROD/web" "$PROD/instances/production"; do
        as_owner test -w "$d" || { echo "not deployed: $owner cannot write $d" >&2; exit 1; }
    done
    as_owner "$PROD/.venv/bin/python" "$PROD/launch/production/pull_tested.py"
    as_owner "$PROD/.venv/bin/python" "$PROD/launch/publish_web.py" "$PROD" "$PROD/instances/production"
    # shellcheck disable=SC2086
    sudo systemctl restart $UNITS
    if ! curl -fsS -o /dev/null --retry 45 --retry-delay 2 --retry-connrefused http://127.0.0.1:8000/; then
        echo "production does not answer. Log: sudo journalctl -u bkk-production -n 50" >&2
        exit 1
    fi
    echo "PRODUCTION is up on the new code"
}
main "$@"; exit

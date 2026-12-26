#!/usr/bin/env bash
# One-time setup of the TEST server on the Linux PC. Reads production, never changes it. Safe to run again.
# Run as your own account (it asks for sudo):
#   sudo install -d -o "$USER" -g bkk -m 2755 /srv/bkk/new_ccty_bangkok-test
#   git clone https://github.com/Madaka17/new_ccty_bangkok.git /srv/bkk/new_ccty_bangkok-test
#   bash /srv/bkk/new_ccty_bangkok-test/launch/pc/setup_test.sh
set -euo pipefail
PROD=/srv/bkk/new_ccty_bangkok
TEST=/srv/bkk/new_ccty_bangkok-test
ME="$(id -un)"

[ "$ME" != root ] || { echo "run this as your own account, not with sudo" >&2; exit 1; }
[ "$(cd "$(dirname "$0")/../.." && pwd -P)" = "$TEST" ] || { echo "run the copy in $TEST" >&2; exit 1; }
sudo test -x "$PROD/.venv/bin/python" || { echo "no Python in $PROD/.venv" >&2; exit 1; }

# You own the code and the web build; the server (bkk) writes its data through the group.
sudo install -d -o "$ME" -g bkk -m 2775 "$TEST/instances" "$TEST/instances/test" \
    "$TEST/instances/test/cache" "$TEST/instances/test/data"
if sudo test -f "$PROD/.env" && [ ! -e "$TEST/.env" ]; then
    sudo install -o "$ME" -g bkk -m 640 "$PROD/.env" "$TEST/.env"
fi

# First run only: start with a copy of the production data
SRC="$PROD/instances/production"
DB="$TEST/instances/test/vehicle_counts.db"
if [ ! -e "$DB" ] && sudo test -f "$SRC/vehicle_counts.db"; then
    echo "copying the production database ..."
    sudo -u bkk "$PROD/.venv/bin/python" "$TEST/launch/copy_db.py" "$SRC/vehicle_counts.db" "$DB"
    for f in longdo_cameras.json bma_events.json traffic_history.json twa_key.json; do
        if sudo test -f "$SRC/cache/$f"; then
            sudo install -o bkk -g bkk -m 664 "$SRC/cache/$f" "$TEST/instances/test/cache/$f"
        fi
    done
    if sudo test -f "$SRC/count_cameras.json"; then
        sudo install -o bkk -g bkk -m 664 "$SRC/count_cameras.json" "$TEST/instances/test/count_cameras.json"
    fi
fi

sudo install -m 644 "$TEST/launch/pc/bkk-test.service" /etc/systemd/system/bkk-test.service
sudo systemctl daemon-reload

# Folder shortcuts, so the two are not mixed up
DESKTOP="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
if [ -d "$DESKTOP" ]; then
    ln -sfn "$TEST" "$DESKTOP/BKK TEST"
    ln -sfn "$PROD" "$DESKTOP/BKK PRODUCTION (do not edit)"
fi

exec bash "$TEST/launch/test/deploy.sh"

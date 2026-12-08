#!/usr/bin/env bash
# Copy the production instance and data from the NAS mirror into the test
# server folders. Full copies only (no hardlinks): the test server writes to
# sqlite files, and a hardlink would change the NAS backup too.
# Refuses to run while bkk-test is active, so the copy never races the server.
#
# Usage: bash seed-test.sh
# Env overrides (used by test_test_server.sh):
#   SEED_SRC   default /srv/nas/pi-backup (the NAS mirror of the Pi)
#   SEED_DST   default /srv/bkk/test/instances/test
set -eu

SEED_SRC="${SEED_SRC:-/srv/nas/pi-backup}"
SEED_DST="${SEED_DST:-/srv/bkk/test/instances/test}"

log() { echo "[seed-test] $*"; }

if systemctl is-active --quiet bkk-test; then
    log "bkk-test is active. Stop it first: sudo systemctl stop bkk-test" >&2
    exit 1
fi

mkdir -p "$SEED_DST" "$SEED_DST/data"

# 1. Instance folder from the production checkout (no cache, dist or logs).
log "copying production instance"
rsync -a \
    --exclude=cache/ \
    --exclude=dist/ \
    --exclude='*.log' \
    "$SEED_SRC/new_ccty_bangkok/instances/production/" "$SEED_DST/"

# 2. BMA and other data folder.
log "copying data folder"
rsync -a "$SEED_SRC/data_smartstreet/" "$SEED_DST/data/"

log "seed done"

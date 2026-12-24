#!/usr/bin/env bash
# Build the web UI of a checkout into an instance folder, for the test server.
# The Pi has no Node, so this runs on the laptop.
#
# Usage: bash build_web.sh <checkout> <instance-dir>
#   e.g. bash build_web.sh /srv/bkk/test /srv/bkk/test/instances/test
# Output goes to <instance-dir>/dist. Run it as the owner account.
set -eu

if [ "$#" -ne 2 ]; then
    echo "usage: build_web.sh <checkout> <instance-dir>" >&2
    exit 2
fi

CHECKOUT="$1"
INSTANCE="$2"

cd "$CHECKOUT/web"
npm ci
npm run build -- --outDir "$INSTANCE/dist"
echo "[build_web] built into $INSTANCE/dist"

#!/usr/bin/env bash
# Set up the HP Mint home-lab base layout. Safe to run more than once.
# Run with sudo: sudo bash install.sh
# Files under /srv/bkk belong to the owner account (default: the user who
# ran sudo).
#
# Env overrides (used by test_install.sh):
#   BKK_HOME    default /srv/bkk
#   BIN_DIR     default /usr/local/bin
#   OWNER       default $SUDO_USER
#   SKIP_VENV   set to 1 to skip building the Python venv
#   REQ_FILE    default /srv/nas/pi-backup/new_ccty_bangkok/requirements.txt
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
BKK_HOME="${BKK_HOME:-/srv/bkk}"
BIN_DIR="${BIN_DIR:-/usr/local/bin}"
OWNER="${OWNER:-${SUDO_USER:-user}}"
SKIP_VENV="${SKIP_VENV:-0}"
REQ_FILE="${REQ_FILE:-/srv/nas/pi-backup/new_ccty_bangkok/requirements.txt}"
VENV="$BKK_HOME/venv"
OWNER_SPEC="$OWNER"
OWNER_GROUP="$(id -gn "$OWNER" 2>/dev/null || true)"
[ -n "$OWNER_GROUP" ] && OWNER_SPEC="$OWNER:$OWNER_GROUP"

log() { echo "[install] $*"; }

# Run a command as the owner account (no-op wrapper when already that user).
as_owner() {
    if [ "$(id -un)" = "$OWNER" ]; then
        "$@"
    else
        sudo -u "$OWNER" "$@"
    fi
}

# 1. Folders. Only secrets is private (700).
for d in test standby secrets logs; do
    mkdir -p "$BKK_HOME/$d"
done
chown -R "$OWNER_SPEC" "$BKK_HOME"
chmod 700 "$BKK_HOME/secrets"
log "folders ready under $BKK_HOME"

# 2. ntfy topic. Written only when missing, so re-runs keep the same topic.
if [ ! -s "$BKK_HOME/secrets/ntfy-topic" ]; then
    ( umask 077
      echo "bkk-$(openssl rand -hex 8)" > "$BKK_HOME/secrets/ntfy-topic" )
    chown "$OWNER_SPEC" "$BKK_HOME/secrets/ntfy-topic"
    log "ntfy topic created"
else
    log "ntfy topic already present"
fi

# 3. Helper command. Copy every run so updates to notify.sh arrive.
mkdir -p "$BIN_DIR"
install -m 755 "$HERE/notify.sh" "$BIN_DIR/bkk-notify"
log "helper installed at $BIN_DIR/bkk-notify"

# 4. Python venv with CPU torch, then the repo requirements. Built only
#    when missing. Slow: run with nohup and poll the log.
if [ "$SKIP_VENV" = 1 ]; then
    log "venv step skipped (SKIP_VENV=1)"
elif [ -x "$VENV/bin/python" ]; then
    log "venv already present"
else
    log "building venv at $VENV"
    as_owner python3.12 -m venv "$VENV"
    as_owner "$VENV/bin/pip" install --upgrade pip
    as_owner "$VENV/bin/pip" install torch torchvision \
        --index-url https://download.pytorch.org/whl/cpu
    as_owner "$VENV/bin/pip" install -r "$REQ_FILE"
    log "venv ready"
fi

log "done"

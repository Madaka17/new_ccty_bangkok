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
#   UNIT_DIR    default /etc/systemd/system
#   SKIP_NODE   set to 1 to skip the Node.js step
#   SKIP_SYSTEMD set to 1 to skip daemon-reload
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
BKK_HOME="${BKK_HOME:-/srv/bkk}"
BIN_DIR="${BIN_DIR:-/usr/local/bin}"
OWNER="${OWNER:-${SUDO_USER:-user}}"
SKIP_VENV="${SKIP_VENV:-0}"
REQ_FILE="${REQ_FILE:-/srv/nas/pi-backup/new_ccty_bangkok/requirements.txt}"
UNIT_DIR="${UNIT_DIR:-/etc/systemd/system}"
SKIP_NODE="${SKIP_NODE:-0}"
SKIP_SYSTEMD="${SKIP_SYSTEMD:-0}"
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

# 3b. Test server unit. Copied every run; never enabled, so it does not
#     start at boot. Start it by hand: sudo systemctl start bkk-test
mkdir -p "$UNIT_DIR"
install -m 644 "$HERE/bkk-test.service" "$UNIT_DIR/bkk-test.service"
if [ "$SKIP_SYSTEMD" = 1 ]; then
    log "unit copied to $UNIT_DIR (systemd reload skipped)"
else
    systemctl daemon-reload
    log "unit installed (not enabled): bkk-test"
fi

# 3d. Standby units and nightly sync. The standby servers are copied but
#     never enabled or started: a failover starts them by hand (Task 5).
#     Only the sync timer is enabled.
install -m 755 "$HERE/standby-sync.sh" "$BIN_DIR/standby-sync"
for u in bkk-standby.service bkk-standby-enviro.service standby-sync.service standby-sync.timer; do
    install -m 644 "$HERE/$u" "$UNIT_DIR/$u"
done
if [ "$SKIP_SYSTEMD" = 1 ]; then
    log "standby units copied (systemd reload and timer skipped)"
else
    systemctl daemon-reload
    systemctl enable --now standby-sync.timer
    log "standby units installed (not enabled): bkk-standby, bkk-standby-enviro; timer enabled: standby-sync"
fi

# 3c. Node.js LTS, only when node is missing. Used by build_web.sh.
if [ "$SKIP_NODE" = 1 ]; then
    log "node step skipped (SKIP_NODE=1)"
elif command -v node >/dev/null 2>&1; then
    log "node already present: $(node --version)"
else
    log "installing Node.js 22 from NodeSource"
    curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
    apt-get install -y nodejs
    log "node installed: $(node --version)"
fi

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
    # The pinned versions lie next to the requirements; a mirror from before they existed installs without them
    CONSTRAINTS="$(dirname "$REQ_FILE")/constraints.txt"
    if [ -f "$CONSTRAINTS" ]; then
        as_owner "$VENV/bin/pip" install -r "$REQ_FILE" -c "$CONSTRAINTS"
    else
        log "no $CONSTRAINTS: installing the newest versions"
        as_owner "$VENV/bin/pip" install -r "$REQ_FILE"
    fi
    log "venv ready"
fi

# 4b. ENVIRO venv for the standby copy, from ENVIRO's own requirements.
#     Built only when missing. Slow: run with nohup and poll the log.
ENVIRO_REQ="${ENVIRO_REQ:-/srv/nas/pi-backup/new_ccty_bangkok/ENVIRO/requirements.txt}"
ENVIRO_VENV="$BKK_HOME/standby/ENVIRO/.venv"
if [ "$SKIP_VENV" = 1 ]; then
    log "ENVIRO venv step skipped (SKIP_VENV=1)"
elif [ -x "$ENVIRO_VENV/bin/python" ]; then
    log "ENVIRO venv already present"
else
    log "building ENVIRO venv at $ENVIRO_VENV"
    as_owner mkdir -p "$BKK_HOME/standby/ENVIRO"
    as_owner python3.12 -m venv "$ENVIRO_VENV"
    as_owner "$ENVIRO_VENV/bin/pip" install --upgrade pip
    as_owner "$ENVIRO_VENV/bin/pip" install -r "$ENVIRO_REQ"
    log "ENVIRO venv ready"
fi

log "done"

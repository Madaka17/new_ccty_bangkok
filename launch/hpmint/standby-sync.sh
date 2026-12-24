#!/usr/bin/env bash
# Nightly cold copy of the Pi's public site (BKK + ENVIRO) onto HP Mint.
# Usage: standby-sync.sh [--src MIRROR_DIR] [--dst STANDBY_DIR]
#   MIRROR_DIR  default /srv/nas/pi-backup (holds new_ccty_bangkok/ and data_smartstreet/)
#   STANDBY_DIR default $BKK_HOME/standby
# Env overrides (used by test_standby_sync.sh):
#   BKK_HOME    default /srv/bkk (log and FAILOVER_ACTIVE lock live here)
#   SYSTEMCTL   default systemctl
#   BKK_NOTIFY  default bkk-notify
# Code is copied with --delete. Data and instances are copied without it.
# Skipped while the failover lock exists, because a failover runs from the standby.
# Exits 1 and sends a push alert on any failure.
set -u

BKK_HOME="${BKK_HOME:-/srv/bkk}"
SRC="/srv/nas/pi-backup"
DST="$BKK_HOME/standby"
SYSTEMCTL="${SYSTEMCTL:-systemctl}"
NOTIFY="${BKK_NOTIFY:-bkk-notify}"
LOG="$BKK_HOME/logs/standby-sync.log"
LOCK="$BKK_HOME/FAILOVER_ACTIVE"
STANDBY_UNITS="bkk-standby.service bkk-standby-enviro.service"

while [ $# -gt 0 ]; do
    case "$1" in
        --src) SRC="$2"; shift 2 ;;
        --dst) DST="$2"; shift 2 ;;
        *) echo "usage: $0 [--src MIRROR_DIR] [--dst STANDBY_DIR]" >&2; exit 2 ;;
    esac
done

mkdir -p "$BKK_HOME/logs"

log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }

# Log the reason, send a push alert and stop.
fail() {
    log "failed: $1"
    "$NOTIFY" "Standby sync failed" "$1" >/dev/null 2>&1
    exit 1
}

CODE_SRC="$SRC/new_ccty_bangkok"
DATA_SRC="$SRC/data_smartstreet"

# 1. A failover runs from the standby, so never touch it then.
if [ -e "$LOCK" ]; then
    log "skipped: failover active"
    exit 0
fi

# 2. Never copy over a standby that is running.
for unit in $STANDBY_UNITS; do
    if "$SYSTEMCTL" is-active --quiet "$unit"; then
        fail "refused: $unit is running"
    fi
done

# 3. The mirror must be there.
[ -d "$CODE_SRC" ] || fail "mirror code missing at $CODE_SRC"
[ -d "$DATA_SRC" ] || fail "mirror data missing at $DATA_SRC"
[ -f "$CODE_SRC/.env" ] || fail "mirror has no .env"
[ -d "$CODE_SRC/instances/production" ] || fail "mirror has no instances/production"

mkdir -p "$DST" || fail "cannot create $DST"
log "sync started: $SRC -> $DST"

# 4. Code: --delete, but instances, venvs, monitor and watchdog state and .env are kept.
rsync -a --delete \
    --exclude=/instances/ \
    --exclude=/.venv/ \
    --exclude=/ENVIRO/.venv/ \
    --exclude=/launch/monitor/state/ \
    --exclude=/launch/watchdog/state/ \
    --exclude=/.env \
    "$CODE_SRC/" "$DST/" >>"$LOG" 2>&1 || fail "code rsync failed (exit $?)"

# 5. .env: copied straight to mode 600, never printed.
install -m 600 "$CODE_SRC/.env" "$DST/.env" || fail "copying .env failed"

# 6. Data and instances: copied without --delete.
mkdir -p "$DST/data_smartstreet" "$DST/instances/production"
# Stale SQLite journal files from an earlier failover run would be replayed onto the new snapshot.
rm -f "$DST"/instances/production/*-wal "$DST"/instances/production/*-shm
rsync -a "$DATA_SRC/" "$DST/data_smartstreet/" >>"$LOG" 2>&1 || fail "data rsync failed (exit $?)"
rsync -a "$CODE_SRC/instances/production/" "$DST/instances/production/" >>"$LOG" 2>&1 \
    || fail "instances rsync failed (exit $?)"

commit="$(git -C "$DST" rev-parse --short HEAD 2>/dev/null || echo unknown)"
log "sync done: commit $commit"
exit 0

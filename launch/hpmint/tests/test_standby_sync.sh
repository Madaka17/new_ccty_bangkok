#!/usr/bin/env bash
# Tests for standby-sync.sh. Uses temp folders for the mirror (source) and the
# standby (target), a fake systemctl and a fake bkk-notify. No real ntfy message
# is sent and nothing is started. Needs rsync on PATH (Linux; HP Mint has it).
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
SYNC="$HERE/../standby-sync.sh"
fail=0

check() {
    local name="$1" ok="$2"
    if [ "$ok" = yes ]; then
        echo "PASS: $name"
    else
        echo "FAIL: $name"
        fail=1
    fi
}

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

if ! command -v rsync >/dev/null 2>&1; then
    echo "FAIL: rsync is not installed here (run this test on HP Mint)"
    exit 1
fi

# Fake systemctl: "is-active --quiet UNIT" exits 0 only for FAKE_ACTIVE_UNIT.
mkdir -p "$tmp/bin"
cat > "$tmp/bin/systemctl" <<'EOF'
#!/usr/bin/env bash
[ "$1 $2" = "is-active --quiet" ] || exit 2
[ -n "${FAKE_ACTIVE_UNIT:-}" ] && [ "$3" = "$FAKE_ACTIVE_UNIT" ] && exit 0
exit 3
EOF
# Fake bkk-notify: records its two arguments.
cat > "$tmp/bin/bkk-notify" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$FAKE_NOTIFY_LOG"
exit 0
EOF
chmod +x "$tmp/bin/systemctl" "$tmp/bin/bkk-notify"

# Mirror layout: SRC/new_ccty_bangkok (code), SRC/data_smartstreet (data).
make_source() {
    local src="$1"
    mkdir -p "$src/new_ccty_bangkok/instances/production" \
             "$src/new_ccty_bangkok/launch/monitor/state" \
             "$src/new_ccty_bangkok/ENVIRO" \
             "$src/new_ccty_bangkok/.git" \
             "$src/data_smartstreet/daily"
    echo "server v2, newer build with more code" > "$src/new_ccty_bangkok/server.py"
    echo "fresh module" > "$src/new_ccty_bangkok/new_module.py"
    echo "SECRET=abc" > "$src/new_ccty_bangkok/.env"
    echo "git head" > "$src/new_ccty_bangkok/.git/HEAD"
    echo "counts from mirror" > "$src/new_ccty_bangkok/instances/production/vehicle_counts.db"
    echo "mirror road data" > "$src/data_smartstreet/daily/2026-12-07.csv"
}

# Standby target as left by an earlier sync, plus folders that must survive.
make_target() {
    local dst="$1"
    mkdir -p "$dst/instances/production" "$dst/.venv/bin" "$dst/ENVIRO/.venv/bin" \
             "$dst/launch/monitor/state" "$dst/launch/watchdog/state"
    echo "server v1" > "$dst/server.py"
    echo "old file" > "$dst/old_module.py"
    echo "old db" > "$dst/instances/production/vehicle_counts.db"
    echo "keep" > "$dst/.venv/bin/keep"
    echo "keep" > "$dst/ENVIRO/.venv/bin/keep"
    echo "keep" > "$dst/launch/monitor/state/keep.json"
    echo "keep" > "$dst/launch/watchdog/state/keep.json"
}

export BKK_HOME="$tmp/bkk"
export SYSTEMCTL="$tmp/bin/systemctl"
export BKK_NOTIFY="$tmp/bin/bkk-notify"
export FAKE_NOTIFY_LOG="$tmp/notify.args"
mkdir -p "$BKK_HOME/logs"
LOG="$BKK_HOME/logs/standby-sync.log"
LOCK="$BKK_HOME/FAILOVER_ACTIVE"

# (a) With the failover lock present, the target is unchanged and the log says so.
SRC="$tmp/src-a"; DST="$tmp/dst-a"
make_source "$SRC"; make_target "$DST"
touch "$LOCK"
bash "$SYNC" --src "$SRC" --dst "$DST" >/dev/null 2>&1
rc_a=$?
check "(a) failover run exits 0" "$([ "$rc_a" = 0 ] && echo yes || echo no)"
check "(a) target server.py unchanged" "$([ "$(cat "$DST/server.py")" = "server v1" ] && echo yes || echo no)"
check "(a) new file not copied" "$([ ! -e "$DST/new_module.py" ] && echo yes || echo no)"
check "(a) log says skipped: failover active" "$(grep -q 'skipped: failover active' "$LOG" && echo yes || echo no)"
rm -f "$LOCK"

# (b) Without the lock, a file new in the source appears in the target.
SRC="$tmp/src-b"; DST="$tmp/dst-b"
make_source "$SRC"; make_target "$DST"
bash "$SYNC" --src "$SRC" --dst "$DST" >/dev/null 2>&1
rc_b=$?
check "(b) sync exits 0" "$([ "$rc_b" = 0 ] && echo yes || echo no)"
check "(b) new source file appears in target" "$([ -f "$DST/new_module.py" ] && echo yes || echo no)"
check "(b) server.py updated from source" "$([ "$(cat "$DST/server.py")" = "server v2, newer build with more code" ] && echo yes || echo no)"

# (c) vehicle_counts.db comes from the mirror's instances/production snapshot.
check "(c) vehicle_counts.db copied from mirror" "$(cmp -s "$SRC/new_ccty_bangkok/instances/production/vehicle_counts.db" "$DST/instances/production/vehicle_counts.db" && echo yes || echo no)"
check "(c) data_smartstreet copied" "$([ -f "$DST/data_smartstreet/daily/2026-12-07.csv" ] && echo yes || echo no)"

# (d) Code uses --delete, but excluded folders and state survive.
check "(d) stale code file removed" "$([ ! -e "$DST/old_module.py" ] && echo yes || echo no)"
check "(d) .venv kept" "$([ -f "$DST/.venv/bin/keep" ] && echo yes || echo no)"
check "(d) ENVIRO/.venv kept" "$([ -f "$DST/ENVIRO/.venv/bin/keep" ] && echo yes || echo no)"
check "(d) monitor state kept" "$([ -f "$DST/launch/monitor/state/keep.json" ] && echo yes || echo no)"
check "(d) watchdog state kept" "$([ -f "$DST/launch/watchdog/state/keep.json" ] && echo yes || echo no)"
check "(d) .git copied (standby knows its commit)" "$([ -f "$DST/.git/HEAD" ] && echo yes || echo no)"

# (e) .env is copied with mode 600.
mode="$(stat -c %a "$DST/.env" 2>/dev/null)"
check "(e) .env copied with mode 600" "$([ "$mode" = 600 ] && echo yes || echo no)"

# (f) Instances are not deleted when the mirror no longer has a file.
echo "stale snapshot" > "$DST/instances/production/old_snapshot.json"
bash "$SYNC" --src "$SRC" --dst "$DST" >/dev/null 2>&1
check "(f) instances/production not deleted" "$([ -f "$DST/instances/production/old_snapshot.json" ] && echo yes || echo no)"

# (i) Stale SQLite -wal and -shm files (left by a failover run) must go, so the
#     new snapshot .db is never replayed against an old journal.
echo "stale wal" > "$DST/instances/production/vehicle_counts.db-wal"
echo "stale shm" > "$DST/instances/production/vehicle_counts.db-shm"
bash "$SYNC" --src "$SRC" --dst "$DST" >/dev/null 2>&1
check "(i) stale -wal removed" "$([ ! -e "$DST/instances/production/vehicle_counts.db-wal" ] && echo yes || echo no)"
check "(i) stale -shm removed" "$([ ! -e "$DST/instances/production/vehicle_counts.db-shm" ] && echo yes || echo no)"
check "(i) snapshot db still copied" "$(cmp -s "$SRC/new_ccty_bangkok/instances/production/vehicle_counts.db" "$DST/instances/production/vehicle_counts.db" && echo yes || echo no)"

# (g) A running standby unit refuses the sync, leaves the target alone and alerts.
SRC="$tmp/src-g"; DST="$tmp/dst-g"
make_source "$SRC"; make_target "$DST"
rm -f "$FAKE_NOTIFY_LOG"
FAKE_ACTIVE_UNIT=bkk-standby.service bash "$SYNC" --src "$SRC" --dst "$DST" >/dev/null 2>&1
rc_g=$?
check "(g) refusal exits non-zero" "$([ "$rc_g" != 0 ] && echo yes || echo no)"
check "(g) target unchanged while unit active" "$([ ! -e "$DST/new_module.py" ] && echo yes || echo no)"
check "(g) bkk-notify called with failure title" "$(head -1 "$FAKE_NOTIFY_LOG" 2>/dev/null | grep -qx 'Standby sync failed' && echo yes || echo no)"

# (h) A missing source is a failure with an alert, not a silent success.
rm -f "$FAKE_NOTIFY_LOG"
bash "$SYNC" --src "$tmp/no-such-mirror" --dst "$tmp/dst-h" >/dev/null 2>&1
rc_h=$?
check "(h) missing source exits non-zero" "$([ "$rc_h" != 0 ] && echo yes || echo no)"
check "(h) missing source sends an alert" "$([ -f "$FAKE_NOTIFY_LOG" ] && echo yes || echo no)"

exit $fail

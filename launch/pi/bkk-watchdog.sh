#!/bin/bash
# Linux port of launch/watchdog/watchdog.ps1: keeps the BKK servers on the Acer answering.
# Runs as root every 2 minutes (bkk-watchdog.timer -> bkk-watchdog.service), installed by install_watchdog_uas.sh
# to /usr/local/sbin/bkk-watchdog. For production (:8000, unit bkk-production) and ENVIRO (:5050, unit bkk-enviro)
# it asks the page on 127.0.0.1. Two failed checks in a row (no answer, or a 5xx) take a py-spy stack dump of the
# hung process and restart its unit. A unit that is not active (stopped on purpose) is left alone, and so is a unit
# that became active less than GRACE_SECONDS ago. Log: STATE_DIR/watchdog.log (format parsed by
# launch/monitor/monitor_watchdog.py). State lives in /var/lib/bkk-watchdog (root 0750, group bkk reads): root
# writes it, so it must not sit in a tree the bkk user can write (symlink attack). The monitor reads it through
# symlinks in launch/watchdog/state. Env overrides are for tests only; the timer uses the defaults.
set -u

STATE_DIR="${STATE_DIR:-/var/lib/bkk-watchdog}"
CURL="${CURL:-curl}"
SYSTEMCTL="${SYSTEMCTL:-systemctl}"
PYSPY="${PYSPY:-/opt/bkk-watchdog/bin/py-spy}"
GRACE_SECONDS="${GRACE_SECONDS:-300}"
FAILS_TO_RESTART="${FAILS_TO_RESTART:-2}"
UPTIME_FILE="${UPTIME_FILE:-/proc/uptime}"
DUMPS_KEEP=20

LOG="$STATE_DIR/watchdog.log"
DUMPS="$STATE_DIR/dumps"

log() {
    printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >> "$LOG"
    share "$LOG"
}

# Group bkk must be able to read what this root process writes (the monitor app runs as bkk).
share() {
    chgrp bkk "$1" 2>/dev/null || true
    chmod g+r "$1" 2>/dev/null || true
}

share_dir() {
    chgrp bkk "$1" 2>/dev/null || true
    chmod g+rx "$1" 2>/dev/null || true
}

# Seconds since boot, integer part, from the uptime file.
uptime_seconds() {
    local up
    up=$(cut -d' ' -f1 "$UPTIME_FILE" 2>/dev/null)
    echo "${up%%.*}"
}

# True (0) while the unit has been active for less than GRACE_SECONDS.
in_grace() {
    local unit="$1" mono up_sec started_sec
    mono=$("$SYSTEMCTL" show -p ActiveEnterTimestampMonotonic --value "$unit" 2>/dev/null)
    case "$mono" in ''|*[!0-9]*) return 1 ;; esac
    up_sec=$(uptime_seconds)
    case "$up_sec" in ''|*[!0-9]*) return 1 ;; esac
    started_sec=$(( mono / 1000000 ))
    [ $(( up_sec - started_sec )) -lt "$GRACE_SECONDS" ]
}

# Up when curl returns an HTTP code 1..499. 000 (no answer), 5xx and curl failures count as down.
is_up() {
    local port="$1" code
    code=$("$CURL" -s -o /dev/null -m 20 -w '%{http_code}' "http://127.0.0.1:$port/" 2>/dev/null)
    case "$code" in
        ''|*[!0-9]*) return 1 ;;
    esac
    [ "$code" -ge 1 ] && [ "$code" -le 499 ]
}

# Take a py-spy dump of the main process; echoes the dump file name relative to STATE_DIR, or nothing.
stack_dump() {
    local label="$1" unit="$2" pid file
    pid=$("$SYSTEMCTL" show -p MainPID --value "$unit" 2>/dev/null)
    case "$pid" in ''|*[!0-9]*) return 0 ;; esac
    [ "$pid" -gt 0 ] || return 0
    [ -x "$PYSPY" ] || return 0
    mkdir -p "$DUMPS"
    file="$DUMPS/$label-$(date '+%Y%m%d-%H%M%S').txt"
    timeout -k 5 60 "$PYSPY" dump --pid "$pid" > "$file" 2>&1
    share_dir "$DUMPS"
    share "$file"
    # keep only the newest DUMPS_KEEP dumps
    ls -1t "$DUMPS" 2>/dev/null | tail -n +$((DUMPS_KEEP + 1)) | while read -r old; do
        rm -f "$DUMPS/$old"
    done
    echo "dumps/$(basename "$file")"
}

check_server() {
    local port="$1" label="$2" unit="$3"
    local fails_file="$STATE_DIR/fails_$port" fails

    [ -e "$STATE_DIR/stopped_$port" ] && return 0
    "$SYSTEMCTL" is-active --quiet "$unit" || return 0
    in_grace "$unit" && return 0

    if is_up "$port"; then
        rm -f "$fails_file"
        return 0
    fi

    fails=1
    if [ -f "$fails_file" ]; then
        fails=$(( $(cat "$fails_file" 2>/dev/null || echo 0) + 1 ))
    fi
    if [ "$fails" -lt "$FAILS_TO_RESTART" ]; then
        echo "$fails" > "$fails_file"
        share "$fails_file"
        log "$label :$port did not answer (check $fails of $FAILS_TO_RESTART)"
        return 0
    fi

    rm -f "$fails_file"
    local dump
    dump=$(stack_dump "$label" "$unit")
    "$SYSTEMCTL" restart "$unit"
    if [ -n "$dump" ]; then
        log "$label :$port down: running systemctl restart $unit (stack dump: $dump)"
    else
        log "$label :$port down: running systemctl restart $unit (no stack dump)"
    fi
}

main() {
    mkdir -p "$STATE_DIR"
    date -Iseconds > "$STATE_DIR/heartbeat"
    share "$STATE_DIR/heartbeat"
    touch "$LOG"
    share "$LOG"

    # Without a working checker nothing may be restarted: a missing curl would look like every server down.
    if ! command -v "$CURL" >/dev/null 2>&1; then
        log "watchdog: curl not found, no checks"
        return 0
    fi

    check_server 8000 production bkk-production
    check_server 5050 enviro bkk-enviro
    return 0
}

main "$@"

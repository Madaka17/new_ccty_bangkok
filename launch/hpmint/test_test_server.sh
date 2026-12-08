#!/usr/bin/env bash
# Tests for the :8001 test server files: the unit, seed-test.sh and build_web.sh.
# Uses fake systemctl, rsync and npm on PATH and temp dirs, so no real
# copy, build or service start happens. Runs as the current user.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
UNIT="$HERE/bkk-test.service"
SEED="$HERE/seed-test.sh"
BUILD="$HERE/build_web.sh"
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

yn() { if [ "$1" = 0 ]; then echo yes; else echo no; fi; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin"

# Fake systemctl: prints FAKE_ACTIVE (default inactive) for is-active.
cat > "$tmp/bin/systemctl" <<'EOF'
#!/usr/bin/env bash
if [ "$1" = is-active ]; then
    echo "${FAKE_ACTIVE:-inactive}"
    [ "${FAKE_ACTIVE:-inactive}" = active ] && exit 0
    exit 3
fi
exit 0
EOF
# Fake rsync: logs its arguments, then succeeds.
cat > "$tmp/bin/rsync" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$@" >> "$FAKE_RSYNC_LOG"
echo "---" >> "$FAKE_RSYNC_LOG"
exit 0
EOF
# Fake npm: logs its arguments and cwd, then succeeds.
cat > "$tmp/bin/npm" <<'EOF'
#!/usr/bin/env bash
{ echo "cwd=$(pwd)"; printf '%s\n' "$@"; echo "---"; } >> "$FAKE_NPM_LOG"
exit 0
EOF
chmod +x "$tmp/bin/"*

# ---- Unit file ----
req() { grep -qxF "$1" "$UNIT" && echo yes || echo no; }
check "unit file exists" "$([ -f "$UNIT" ] && echo yes || echo no)"
check "unit runs as user" "$(req 'User=user')"
check "unit working dir is /srv/bkk/test" "$(req 'WorkingDirectory=/srv/bkk/test')"
check "unit port 8001" "$(req 'Environment=PORT=8001')"
check "unit instance dir" "$(req 'Environment=INSTANCE_DIR=/srv/bkk/test/instances/test')"
check "unit BMA data dir" "$(req 'Environment=BMA_DATA_DIR=/srv/bkk/test/instances/test/data')"
check "unit YOLO off" "$(req 'Environment=YOLO_ALLOWED=0')"
check "unit BMA fetch off" "$(req 'Environment=BMA_FETCH=0')"
check "unit uses venv python" "$(req 'ExecStart=/srv/bkk/venv/bin/python server.py')"
check "unit MemoryHigh 1500M" "$(req 'MemoryHigh=1500M')"
check "unit MemoryMax 2G" "$(req 'MemoryMax=2G')"
check "unit has no /mnt/ssd path" "$(grep -q '/mnt/ssd' "$UNIT" && echo no || echo yes)"
check "unit keeps AI model lines empty" "$(grep -qxF 'Environment=CHAT_LLM_MODEL=' "$UNIT" && echo yes || echo no)"
check "unit keeps AI_WORKER_URL empty" "$(grep -qxF 'Environment=AI_WORKER_URL=' "$UNIT" && echo yes || echo no)"

# ---- seed-test.sh ----
export SEED_SRC="$tmp/src" SEED_DST="$tmp/dst" FAKE_RSYNC_LOG="$tmp/rsync.log"
mkdir -p "$SEED_SRC/new_ccty_bangkok/instances/production" "$SEED_SRC/data_smartstreet" "$SEED_DST"
rm -f "$FAKE_RSYNC_LOG"

PATH="$tmp/bin:$PATH" FAKE_ACTIVE=active bash "$SEED" >/dev/null 2>&1
rc=$?
check "seed refuses while bkk-test is active" "$([ "$rc" != 0 ] && echo yes || echo no)"
check "seed runs no rsync while active" "$([ ! -s "$FAKE_RSYNC_LOG" ] && echo yes || echo no)"

PATH="$tmp/bin:$PATH" FAKE_ACTIVE=inactive bash "$SEED" >/dev/null 2>&1
rc=$?
check "seed exits 0 when stopped" "$(yn $rc)"
check "seed never uses hardlinks" "$(grep -q -- '--link-dest\|-H' "$FAKE_RSYNC_LOG" && echo no || echo yes)"
check "seed excludes cache" "$(grep -qxF -- '--exclude=cache/' "$FAKE_RSYNC_LOG" && echo yes || echo no)"
check "seed excludes dist" "$(grep -qxF -- '--exclude=dist/' "$FAKE_RSYNC_LOG" && echo yes || echo no)"
check "seed excludes logs" "$(grep -qxF -- '--exclude=*.log' "$FAKE_RSYNC_LOG" && echo yes || echo no)"
check "seed copies production instance" "$(grep -q 'new_ccty_bangkok/instances/production/' "$FAKE_RSYNC_LOG" && echo yes || echo no)"
check "seed copies data folder" "$(grep -q 'data_smartstreet/' "$FAKE_RSYNC_LOG" && echo yes || echo no)"

# ---- build_web.sh ----
export FAKE_NPM_LOG="$tmp/npm.log"
checkout="$tmp/checkout"
mkdir -p "$checkout/web" "$tmp/inst"
rm -f "$FAKE_NPM_LOG"
PATH="$tmp/bin:$PATH" bash "$BUILD" "$checkout" "$tmp/inst" >/dev/null 2>&1
rc=$?
check "build exits 0" "$(yn $rc)"
check "build runs npm ci" "$(grep -qxF ci "$FAKE_NPM_LOG" && echo yes || echo no)"
check "build outDir is instance dist" "$(grep -qxF "$tmp/inst/dist" "$FAKE_NPM_LOG" && echo yes || echo no)"
check "build runs in web folder" "$(grep -qxF "cwd=$checkout/web" "$FAKE_NPM_LOG" && echo yes || echo no)"

PATH="$tmp/bin:$PATH" bash "$BUILD" "$tmp/missing" "$tmp/inst" >/dev/null 2>&1
check "build fails when checkout has no web folder" "$([ $? != 0 ] && echo yes || echo no)"

exit $fail

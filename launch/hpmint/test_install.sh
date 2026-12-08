#!/usr/bin/env bash
# Tests for install.sh folder layout and idempotency.
# Uses temp paths via BKK_HOME and BIN_DIR, and SKIP_VENV=1 to skip the
# slow pip step. Runs as the current user, so no sudo is needed here.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
INSTALL="$HERE/install.sh"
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
export BKK_HOME="$tmp/bkk" BIN_DIR="$tmp/bin" SKIP_VENV=1 OWNER="$(id -un)"
export UNIT_DIR="$tmp/units" SKIP_NODE=1 SKIP_SYSTEMD=1
mkdir -p "$BIN_DIR" "$UNIT_DIR"

bash "$INSTALL" >/dev/null 2>&1
rc1=$?
topic1="$(cat "$BKK_HOME/secrets/ntfy-topic" 2>/dev/null)"

check "first run exits 0" "$([ "$rc1" = 0 ] && echo yes || echo no)"
check "test unit copied to unit dir" "$([ -f "$UNIT_DIR/bkk-test.service" ] && echo yes || echo no)"
check "install enables only the standby sync timer" "$([ -z "$(grep 'systemctl enable' "$INSTALL" | grep -v 'standby-sync.timer')" ] && echo yes || echo no)"
for u in bkk-standby.service bkk-standby-enviro.service standby-sync.service standby-sync.timer; do
    check "standby unit $u copied to unit dir" "$([ -f "$UNIT_DIR/$u" ] && echo yes || echo no)"
done
check "standby sync command installed" "$([ -x "$BIN_DIR/standby-sync" ] && echo yes || echo no)"
check "standby server units are never enabled" "$(grep -q 'systemctl enable.*bkk-standby' "$INSTALL" && echo no || echo yes)"
check "node step can be skipped" "$(grep -q 'SKIP_NODE' "$INSTALL" && echo yes || echo no)"
for d in test standby secrets logs; do
    check "folder $d exists" "$([ -d "$BKK_HOME/$d" ] && echo yes || echo no)"
done
if [ "$(uname -s)" = Linux ]; then
    mode="$(stat -c %a "$BKK_HOME/secrets" 2>/dev/null)"
    check "secrets folder is mode 700" "$([ "$mode" = 700 ] && echo yes || echo no)"
else
    echo "SKIP: secrets mode 700 (needs Linux; checked on HP Mint)"
fi
check "topic starts with bkk-" "$(echo "$topic1" | grep -q '^bkk-[0-9a-f]\{16\}$' && echo yes || echo no)"
check "helper installed" "$([ -x "$BIN_DIR/bkk-notify" ] && echo yes || echo no)"

# Second run must keep the same topic and succeed.
bash "$INSTALL" >/dev/null 2>&1
rc2=$?
topic2="$(cat "$BKK_HOME/secrets/ntfy-topic" 2>/dev/null)"
check "second run exits 0" "$([ "$rc2" = 0 ] && echo yes || echo no)"
check "second run keeps topic" "$([ "$topic1" = "$topic2" ] && echo yes || echo no)"

exit $fail

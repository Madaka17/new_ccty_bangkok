#!/usr/bin/env bash
# Tests for notify.sh. Uses a fake curl on PATH and a temp BKK_HOME,
# so no real ntfy message is sent and no secret is read.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
NOTIFY="$HERE/notify.sh"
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
mkdir -p "$tmp/bin" "$tmp/home/secrets" "$tmp/home/logs"
echo "bkk-test-topic" > "$tmp/home/secrets/ntfy-topic"

# Fake curl: records its arguments, fails when FAKE_CURL_FAIL=1.
cat > "$tmp/bin/curl" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$FAKE_CURL_LOG"
[ "${FAKE_CURL_FAIL:-0}" = 1 ] && exit 6
exit 0
EOF
chmod +x "$tmp/bin/curl"

run_notify() {
    PATH="$tmp/bin:$PATH" BKK_HOME="$tmp/home" FAKE_CURL_LOG="$tmp/curl.args" \
        bash "$NOTIFY" "$@"
}

# Test 1: a normal send posts title, priority and body to the topic URL.
rc=0
FAKE_CURL_FAIL=0 run_notify "BKK test" "hello" >/dev/null 2>&1 || rc=$?
args="$(cat "$tmp/curl.args" 2>/dev/null)"
check "send exits 0" "$([ "$rc" = 0 ] && echo yes || echo no)"
check "send uses Title header" "$(echo "$args" | grep -qx 'Title: BKK test' && echo yes || echo no)"
check "send uses default priority" "$(echo "$args" | grep -qx 'Priority: default' && echo yes || echo no)"
check "send posts body" "$(echo "$args" | grep -qx 'hello' && echo yes || echo no)"
check "send targets topic URL" "$(echo "$args" | grep -qx 'https://ntfy.sh/bkk-test-topic' && echo yes || echo no)"

# Test 2: explicit priority is passed through.
FAKE_CURL_FAIL=0 run_notify "Alarm" "disk full" "high" >/dev/null 2>&1
check "priority argument is used" "$(grep -qx 'Priority: high' "$tmp/curl.args" && echo yes || echo no)"

# Test 3: network failure still exits 0 and writes to the log.
rc=0
FAKE_CURL_FAIL=1 run_notify "BKK test" "offline" >/dev/null 2>&1 || rc=$?
check "network failure exits 0" "$([ "$rc" = 0 ] && echo yes || echo no)"
check "network failure is logged" "$(grep -q 'notify failed' "$tmp/home/logs/notify.log" 2>/dev/null && echo yes || echo no)"

exit $fail

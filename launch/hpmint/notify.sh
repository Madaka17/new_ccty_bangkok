#!/usr/bin/env bash
# Send a push message to the phone through ntfy.
# Usage: bkk-notify <title> <message> [priority]
# Always exits 0, so a failed push never breaks the job that called it.
# BKK_HOME can be set to test with another folder (default /srv/bkk).

BKK_HOME="${BKK_HOME:-/srv/bkk}"
LOG="$BKK_HOME/logs/notify.log"
mkdir -p "$BKK_HOME/logs" 2>/dev/null

topic_file="$BKK_HOME/secrets/ntfy-topic"
if [ ! -s "$topic_file" ]; then
    echo "$(date '+%F %T') notify failed: no topic file" >> "$LOG" 2>/dev/null
    exit 0
fi

if ! curl -fsS -H "Title: $1" -H "Priority: ${3:-default}" -d "$2" \
        "https://ntfy.sh/$(cat "$topic_file")" >/dev/null 2>&1; then
    echo "$(date '+%F %T') notify failed: $1" >> "$LOG" 2>/dev/null
fi
exit 0

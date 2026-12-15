#!/bin/bash
# One-time setup of the Linux watchdog and the UAS quirk for the USB-SSD (JMicron JMS578, USB id 152d:0578) on the
# Acer. Run once from the repo root with sudo:  sudo bash launch/pi/install_watchdog_uas.sh
# It installs py-spy in /opt/bkk-watchdog, copies bkk-watchdog.sh to /usr/local/sbin/bkk-watchdog (root-owned, never
# the group-writable repo file), installs and enables bkk-watchdog.timer, and disables UAS for the JMS578 bridge
# (usb-storage quirk). The UAS change needs a reboot.
set -euo pipefail

REPO_PI="launch/pi"
STATE_DIR="/var/lib/bkk-watchdog"
GRUB_FILE="${GRUB_FILE:-/etc/default/grub}"
UAS_TOKEN="usb-storage.quirks=152d:0578:u"

# Runs one sed expression over $GRUB_FILE. Writes a sibling file and copies it back, so the original keeps its
# owner and mode (sed -i would replace the inode and can fail across filesystems).
grub_edit() {
    sed -E "$1" "$GRUB_FILE" > "$GRUB_FILE.new"
    cat "$GRUB_FILE.new" > "$GRUB_FILE"
    rm -f "$GRUB_FILE.new"
}

# Appends the UAS quirk to GRUB_CMDLINE_LINUX in $GRUB_FILE. Idempotent: a second run changes nothing.
# True when a real GRUB_CMDLINE_LINUX= line (not a comment, not GRUB_CMDLINE_LINUX_DEFAULT) carries the token.
grub_has_token() {
    grep -qE '^GRUB_CMDLINE_LINUX="[^"]*usb-storage\.quirks=152d:0578:u[^"]*"' "$GRUB_FILE"
}

add_grub_quirk() {
    if grub_has_token; then
        echo "GRUB: $UAS_TOKEN already on GRUB_CMDLINE_LINUX in $GRUB_FILE"
        return 0
    fi
    local backup="${GRUB_FILE}.bak-$(date +%Y%m%d-%H%M%S)"
    if [[ -e "$backup" ]]; then
        backup="${backup}-$$"
    fi
    cp -p "$GRUB_FILE" "$backup"
    echo "GRUB: backed up $GRUB_FILE to $backup"
    if grep -q '^GRUB_CMDLINE_LINUX=' "$GRUB_FILE"; then
        # non-empty value (trailing blanks trimmed): token appended inside the quotes; then empty/blank value: token alone
        grub_edit "s|^(GRUB_CMDLINE_LINUX=\")([^\"]*[^\" ])[ ]*\"|\1\2 ${UAS_TOKEN}\"|"
        grub_edit "s|^(GRUB_CMDLINE_LINUX=\")[ ]*\"|\1${UAS_TOKEN}\"|"
    else
        echo "GRUB_CMDLINE_LINUX=\"${UAS_TOKEN}\"" >> "$GRUB_FILE"
    fi
    if ! grub_has_token; then
        cp -p "$backup" "$GRUB_FILE"
        echo "GRUB: could not add $UAS_TOKEN: GRUB_CMDLINE_LINUX is not a plain double-quoted line in $GRUB_FILE." >&2
        echo "GRUB: file restored from $backup; fix the line by hand and rerun." >&2
        return 1
    fi
    echo "GRUB: added $UAS_TOKEN"
}

main() {
    if [[ "$EUID" -ne 0 ]]; then
        echo "Run as root: sudo bash launch/pi/install_watchdog_uas.sh" >&2
        exit 1
    fi
    if [[ ! -f "$REPO_PI/bkk-watchdog.sh" ]]; then
        echo "Run from the repo root (launch/pi/ not found in $(pwd))" >&2
        exit 1
    fi

    echo "== py-spy"
    if [[ ! -d /opt/bkk-watchdog ]]; then
        python3 -m venv /opt/bkk-watchdog
    fi
    /opt/bkk-watchdog/bin/pip install --upgrade py-spy

    echo "== watchdog script"
    install -o root -g root -m 755 "$REPO_PI/bkk-watchdog.sh" /usr/local/sbin/bkk-watchdog

    echo "== state dir (root writes, group bkk reads; never a tree bkk can write)"
    install -d -o root -g bkk -m 0750 "$STATE_DIR"
    # The monitor (launch/monitor) reads these through the repo. They are made as bkk, so root never creates
    # anything inside the bkk-writable repo tree.
    runuser -u bkk -- mkdir -p launch/watchdog/state
    runuser -u bkk -- ln -sfn /var/lib/bkk-watchdog/watchdog.log launch/watchdog/state/watchdog.log
    runuser -u bkk -- ln -sfn /var/lib/bkk-watchdog/heartbeat launch/watchdog/state/heartbeat

    echo "== systemd units"
    install -o root -g root -m 644 "$REPO_PI/bkk-watchdog.service" /etc/systemd/system/bkk-watchdog.service
    install -o root -g root -m 644 "$REPO_PI/bkk-watchdog.timer" /etc/systemd/system/bkk-watchdog.timer
    systemctl daemon-reload
    systemctl enable --now bkk-watchdog.timer

    echo "== UAS quirk for the USB-SSD"
    install -o root -g root -m 644 "$REPO_PI/disable-uas-jms578.conf" /etc/modprobe.d/disable-uas-jms578.conf
    add_grub_quirk
    update-initramfs -u
    update-grub

    echo
    echo "Installed:"
    echo "  /usr/local/sbin/bkk-watchdog (from $REPO_PI/bkk-watchdog.sh)"
    echo "  watchdog state: $STATE_DIR (root 0750, group bkk reads); the monitor reads it through repo symlinks"
    echo "  /etc/systemd/system/bkk-watchdog.service and bkk-watchdog.timer (timer enabled)"
    echo "  /etc/modprobe.d/disable-uas-jms578.conf and the GRUB cmdline token"
    echo
    systemctl list-timers bkk-watchdog.timer
    echo
    echo "REBOOT REQUIRED for the UAS change. After reboot, 'lsusb -t' should show Driver=usb-storage (not uas)"
    echo "for the 5000M Mass Storage device (152d:0578)."
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi

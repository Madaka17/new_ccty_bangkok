"""Throttle failed logins per client IP and per username.

Sliding window of failed attempts (WINDOW_SECONDS). Once an IP has MAX_FAILURES_PER_IP failures, further
attempts from it are refused with 429. A username is refused only from an IP that already has a failure of
its own, once the username has MAX_FAILURES_PER_USER failures, so outsiders cannot lock the real user out
from fresh IPs. Each attempt is checked and recorded under one lock before the password is checked, so
parallel wrong passwords cannot all pass the check. A successful login forgets its own attempt, and only
the failures its username made from its IP, so a valid account elsewhere cannot reset another user's limit.
IPv6 counts per /64 (one customer network); an IPv4-mapped address counts as its IPv4 address.
Behind Cloudflare Tunnel the peer is loopback, so the real client IP is read from CF-Connecting-IP.
"""
import ipaddress
import threading
import time
from collections import deque

from flask import request

WINDOW_SECONDS = 15 * 60
MAX_FAILURES_PER_IP = 5
MAX_FAILURES_PER_USER = 10
BLOCKED_MESSAGE = "ลองเข้าสู่ระบบผิดหลายครั้ง กรุณารอ 15 นาทีแล้วลองใหม่"

_lock = threading.Lock()
# Each failed attempt is one entry [timestamp, username], held by both tables, so a success can
# remove its own entry from the username table by identity.
_ip_failures = {}  # ip key -> deque of entries
_user_failures = {}  # username -> deque of entries
SWEEP_INTERVAL_SECONDS = 60
MAX_KEY_LENGTH = 64
_clock = time.monotonic
_last_sweep = None  # clock value of the last stale-key sweep, None before the first one


def reset():
    global _last_sweep
    with _lock:
        _ip_failures.clear()
        _user_failures.clear()
        _last_sweep = None


def _user_key(username):
    return (username or "").strip().lower()[:MAX_KEY_LENGTH]


def _ip_key(ip):
    raw = (ip or "").strip()
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return raw[:MAX_KEY_LENGTH]
    if addr.version == 6:
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network((addr, 64), strict=False).network_address)
    return str(addr)


def _sweep_stale(now):
    """Drop keys whose newest failure has left the window, in both tables."""
    cutoff = now - WINDOW_SECONDS
    for table in (_ip_failures, _user_failures):
        stale = [key for key, dq in table.items() if not dq or dq[-1][0] <= cutoff]
        for key in stale:
            del table[key]


def _is_loopback(addr):
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def client_ip():
    remote = request.remote_addr or ""
    forwarded = request.headers.get("CF-Connecting-IP", "").strip()
    if forwarded and _is_loopback(remote):
        return forwarded
    return remote


def _count(table, key, now):
    dq = table.get(key)
    if dq is None:
        return 0
    cutoff = now - WINDOW_SECONDS
    while dq and dq[0][0] <= cutoff:
        dq.popleft()
    if not dq:
        del table[key]
        return 0
    return len(dq)


def _sweep_if_due(now):
    global _last_sweep
    if _last_sweep is None or now - _last_sweep >= SWEEP_INTERVAL_SECONDS:
        _sweep_stale(now)
        _last_sweep = now


def attempt(ip, username):
    """Count one login attempt before its password is checked. None means refused (429).

    A refused attempt is not recorded. An allowed one is recorded as a failure and its entry is returned;
    a successful login passes that entry to clear().
    """
    now = _clock()
    ip_key, user_key = _ip_key(ip), _user_key(username)
    with _lock:
        _sweep_if_due(now)
        ip_failures = _count(_ip_failures, ip_key, now)
        user_failures = _count(_user_failures, user_key, now)
        if ip_failures >= MAX_FAILURES_PER_IP or (ip_failures and user_failures >= MAX_FAILURES_PER_USER):
            return None
        entry = [now, user_key]
        _ip_failures.setdefault(ip_key, deque()).append(entry)
        _user_failures.setdefault(user_key, deque()).append(entry)
        return entry


def _without(dq, drop):
    return deque(item for item in dq if not drop(item))


def clear(ip, username, entry):
    """A successful login: forget this attempt, and this username's failures from this IP only."""
    ip_key, user_key = _ip_key(ip), _user_key(username)
    with _lock:
        for table, key, drop in (
            (_ip_failures, ip_key, lambda item: item[1] == user_key),
            (_user_failures, user_key, lambda item: item is entry),
        ):
            dq = table.get(key)
            if dq is None:
                continue
            kept = _without(dq, drop)
            if kept:
                table[key] = kept
            else:
                del table[key]

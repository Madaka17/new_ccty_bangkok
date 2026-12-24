import secrets
import threading
import time
from functools import wraps

from flask import request, jsonify
from werkzeug.security import check_password_hash

from . import db as dbmod

_lock = threading.Lock()
_tokens = {}  # token -> (time.monotonic() at login, {"username":..., "role":..., "display_name":...})
TOKEN_TTL_S = 12 * 3600  # a login lasts half a day; after that the visitor logs in again

# A visitor who has not logged in browses as this read-only guest, so the dashboard opens without a
# password (it is embedded in BKK StreetSmart). require_auth lets the guest through; require_role
# still needs a real account, so only admin/operator can send alerts, simulate quakes or change settings.
GUEST = {"username": "guest", "role": "guest", "display_name": "ผู้เยี่ยมชม"}


def login(username, password):
    conn = dbmod.get_conn()
    row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    conn.close()
    if not row or not check_password_hash(row["password_hash"], password):
        return None
    token = secrets.token_hex(20)
    with _lock:
        now = time.monotonic()
        for old in [t for t, (issued, _) in _tokens.items() if now - issued > TOKEN_TTL_S]:
            del _tokens[old]   # tokens never shown again would otherwise stay for ever
        _tokens[token] = (now, {"username": row["username"], "role": row["role"], "display_name": row["display_name"]})
    return {"token": token, "username": row["username"], "role": row["role"], "display_name": row["display_name"]}


def logout(token):
    with _lock:
        _tokens.pop(token, None)


def user_for_token(token):
    with _lock:
        entry = _tokens.get(token)
        if entry is None:
            return None
        issued, user = entry
        if time.monotonic() - issued > TOKEN_TTL_S:
            _tokens.pop(token, None)
            return None
        return user


def current_user():
    auth = request.headers.get("Authorization", "")
    # Header only: a ?token= query string would leak the token into logs and history
    token = auth[7:] if auth.startswith("Bearer ") else None
    if not token:
        return GUEST
    # An unknown token (e.g. from before a server restart) still answers 401, so the page drops it
    return user_for_token(token)


def require_auth(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify({"error": "unauthorized", "message": "ต้องเข้าสู่ระบบก่อนใช้งาน"}), 401
        request.user = user
        return f(*args, **kwargs)
    return wrapper


def require_role(*roles):
    def deco(f):
        @wraps(f)
        @require_auth
        def wrapper(*args, **kwargs):
            if request.user["role"] not in roles:
                return jsonify({"error": "forbidden", "message": "สิทธิ์ไม่เพียงพอสำหรับการทำรายการนี้"}), 403
            return f(*args, **kwargs)
        return wrapper
    return deco

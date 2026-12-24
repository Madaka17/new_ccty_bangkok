from flask import Blueprint, request, jsonify

from .. import auth, login_throttle
from ..inputs import BadInput, text

bp = Blueprint("auth_routes", __name__, url_prefix="/api/auth")


@bp.post("/login")
def login():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "bad_request"}), 400
    try:
        raw_username = text(body.get("username") or "")
        password = text(body.get("password") or "")
    except BadInput:
        return jsonify({"error": "bad_request"}), 400
    username = raw_username.strip()
    ip = login_throttle.client_ip()
    attempt = login_throttle.attempt(ip, username.lower())
    if attempt is None:
        return jsonify({"error": "too_many_attempts", "message": login_throttle.BLOCKED_MESSAGE}), 429
    result = auth.login(username, password)
    if not result:
        return jsonify({"error": "invalid_credentials", "message": "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง"}), 401
    login_throttle.clear(ip, username.lower(), attempt)
    return jsonify(result)


@bp.post("/logout")
@auth.require_auth
def logout():
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else None
    if token:
        auth.logout(token)
    return jsonify({"ok": True})


@bp.get("/me")
@auth.require_auth
def me():
    return jsonify(request.user)

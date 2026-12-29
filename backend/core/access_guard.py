"""Access guard for public exposure (Cloudflare Tunnel at bkksmartstreet.com / LAN).

- Control endpoints (POST/PUT/DELETE that change AI or scanner state) are only
  allowed from trusted networks (localhost, LAN) or with a valid
  ``X-Admin-Token`` header matching ``ADMIN_TOKEN`` in .env.
- A write sent by another website's page (``Origin`` is not this host, nor in ``ALLOWED_ORIGINS``) is refused for
  everyone: the operator's browser is on a trusted network, so any page it opens could otherwise use the controls.
- A trusted address counts only when the page was opened by one of this server's own names: an IP, a name without a
  dot, ``.local``, the public domain or ``ALLOWED_HOSTS`` (comma separated). Another website can point its own domain
  at this server's LAN address (DNS rebinding), and its page would otherwise act as the operator.
- Rate limits count an IPv6 visitor by /64: one customer owns the whole block and could change address at will.
- ``/api/chat`` (uses the Qwen model behind ``CHAT_LLM_*``, which can be a metered gateway) is rate limited per client
  IP and the request body is size-capped, so a stranger with the link cannot use up the model or its budget. Set
  ``CHAT_RATE_PER_MIN`` / ``CHAT_RATE_PER_DAY`` in .env to tune.
- ``POST /api/telemetry/`` bodies are capped at ``TELEMETRY_MAX_BODY``; chat and telemetry bodies sent without a
  Content-Length (chunked) are counted as they arrive and refused the same way.
- ``POST /api/flood/user-reports`` (a flood report with a photo from the public) is the one other public
  write: that exact path and method only (deleting a report stays operator-only), body capped at
  ``USER_REPORT_MAX_BODY`` and ``USER_REPORT_RATE_PER_HOUR`` / ``USER_REPORT_RATE_PER_DAY`` per IP.
- ``POST /api/flood/parking/{id}/full`` ("this flood car park is full", no body) is public too,
  ``PARKING_FULL_RATE_PER_HOUR`` per IP.
- Any other request is soft rate limited to stop scripted floods (per minute and per day).
- Paths with a backslash, ``..`` or ``:`` are refused before routing: ids in the URL end up in file
  paths (``/api/helmet/{hid}/crop``), and on Windows those let a request read any .jpg on the disk.
- Anti-scraping: from outside the trusted networks, /api/ answers only requests a browser makes from
  this site's own pages (``Sec-Fetch-Site: same-origin``, or a same-host Referer on browsers without
  fetch metadata). A script, another website or a pasted API URL gets 403. ``API_BROWSER_ONLY=0``
  turns it off. This raises the bar; it cannot stop someone copying what the page itself shows.
- Page session: that header is easy to fake, so from outside the trusted networks /api/ also wants the
  ``bkk_s`` cookie. The server signs it (HMAC of the time with a secret kept in the instance's cache) and
  sets it with the page (HttpOnly, SameSite=Strict, 12 h, renewed while the page keeps calling the API).
  A script must now load the page and keep its cookies first. ``API_SESSION=0`` turns it off.
- /docs, /redoc and /openapi.json (the full endpoint map) are trusted-only.
- Every response carries security headers (CSP, no framing, nosniff, referrer / permissions policy,
  HSTS, noindex).

A local proxy on 127.0.0.1 forwards the real client address in ``X-Forwarded-For``,
so the limiter keys on that header when the direct peer is loopback.
Cloudflare Tunnel (cloudflared) connects to ``CLOUDFLARE_TUNNEL_ADDR`` (127.0.0.2) instead of 127.0.0.1,
and only those requests are keyed on ``CF-Connecting-IP``: a request through any other local proxy
could carry that header from the visitor.
"""
import hashlib
import hmac
import os
import time
import ipaddress
import re
import threading
from collections import deque
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from backend.core import security_log
from backend.core.instance import DATA_DIR

ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()
ALLOWED_ORIGINS = {o.strip().lower() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()}   # as in server.py (CORS)
OWN_HOSTS = {"bkksmartstreet.com"} | {h.strip().lower() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()}
CHAT_RATE_PER_MIN = int(os.getenv("CHAT_RATE_PER_MIN", "6"))
CHAT_RATE_PER_DAY = int(os.getenv("CHAT_RATE_PER_DAY", "60"))
CHAT_MAX_BODY = int(os.getenv("CHAT_MAX_BODY", "8000"))       # bytes
TELEMETRY_MAX_BODY = 2000                                     # bytes: an anonymous page-view event is a few dozen
GENERAL_RATE_PER_MIN = int(os.getenv("GENERAL_RATE_PER_MIN", "600"))
GENERAL_RATE_PER_DAY = int(os.getenv("GENERAL_RATE_PER_DAY", "40000"))
USER_REPORT_PATH = "/api/flood/user-reports"
USER_REPORT_MAX_BODY = int(os.getenv("USER_REPORT_MAX_BODY", str(6 * 2**20)))   # bytes: one photo as a data: URL
USER_REPORT_RATE_PER_HOUR = int(os.getenv("USER_REPORT_RATE_PER_HOUR", "5"))
USER_REPORT_RATE_PER_DAY = int(os.getenv("USER_REPORT_RATE_PER_DAY", "20"))
PARKING_FULL_PATH = re.compile(r"/api/flood/parking/[^/]+/full")
PARKING_FULL_RATE_PER_HOUR = int(os.getenv("PARKING_FULL_RATE_PER_HOUR", "10"))
API_BROWSER_ONLY = os.getenv("API_BROWSER_ONLY", "1").strip() != "0"
API_SESSION = os.getenv("API_SESSION", "1").strip() != "0"
SESSION_COOKIE = "bkk_s"
SESSION_MAX_AGE = 12 * 3600
SESSION_RENEW = 3600          # a cookie older than this is replaced on the next page or API answer
SESSION_SECRET_FILE = os.path.join(DATA_DIR, "cache", "session_secret")
TUNNEL_ADDR = os.getenv("CLOUDFLARE_TUNNEL_ADDR", "127.0.0.2")   # cloudflared's origin: http://127.0.0.2:8000
DOC_PATHS = ("/docs", "/redoc", "/openapi.json")
BAD_PATH = re.compile(r"\\|\.\.|:")
# Paths only vulnerability scanners ask for: answered 404 and recorded (no route of this app matches)
PROBE_PATH = re.compile(
    r"/\.env|/\.git(/|$)|/wp-|/wordpress|phpmyadmin|\.php(\?|$)|/cgi-bin/|/actuator|/server-status"
    r"|/\.aws|/\.ssh|/vendor/phpunit|/boaform|/HNAP1|/\.DS_Store|xmlrpc|/admin(/|$)"
    r"|/config\.(json|yml|yaml)$|/backup|\.sql$", re.I)

# Sent with every response. script-src 'self' is the XSS guard; images / video / HLS come from many
# camera and map hosts, so those stay open to any https (and http for old camera feeds).
SECURITY_HEADERS = {
    "Content-Security-Policy": "; ".join((
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com data:",
        "img-src 'self' https: http: data: blob:",
        "media-src 'self' https: http: blob:",
        "connect-src 'self' https: http: blob: data:",
        "worker-src 'self' blob:",
        # 'self': the Earthquake page frames ENVIRO at /enviro/; nstcctv: Nakhon Si Thammarat's camera player
        "frame-src 'self' https://embed.windy.com https://nstcctv.nakhoncity.org",
        "frame-ancestors 'none'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
    )),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(self), camera=(), microphone=(), payment=(), usb=()",
    "Strict-Transport-Security": "max-age=31536000",
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Robots-Tag": "noindex, nofollow",
}

# Networks that may call control endpoints without a token
TRUSTED_NETS = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "::1/128",
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",   # LAN
)]

# Mutating endpoints that are public by design (anonymous usage telemetry)
PUBLIC_WRITE_PREFIXES = ("/api/telemetry/", "/api/chat")


SWEEP_SECONDS = 60
SWEEP_MIN_KEYS = 5000


class _Window:
    """Sliding window counter per key."""
    def __init__(self, limit, seconds, clock=time.time):
        self.limit = limit
        self.seconds = seconds
        self.clock = clock
        self.hits = {}
        self.lock = threading.Lock()
        self._last_sweep = clock()

    def _sweep(self, now):
        """Drop keys with no hit inside the window (caller holds the lock)."""
        self._last_sweep = now
        for k in [k for k, v in self.hits.items() if not v or v[-1] < now - self.seconds]:
            self.hits.pop(k, None)

    def allow(self, key):
        if self.limit <= 0:
            return True
        now = self.clock()
        with self.lock:
            # keep the map from growing forever, but at most once per SWEEP_SECONDS (load test 2026-10-13:
            # a sweep on every call over >5000 IPs took half the server's CPU)
            if len(self.hits) > SWEEP_MIN_KEYS and now - self._last_sweep >= SWEEP_SECONDS:
                self._sweep(now)
            q = self.hits.setdefault(key, deque())
            while q and q[0] < now - self.seconds:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True


class _FixedWindow:
    """Fixed-window counter per key: {key: [window_start, count]}, constant memory per key. The window
    starts at the key's first hit and lasts ``seconds``."""
    def __init__(self, limit, seconds, clock=time.time):
        self.limit = limit
        self.seconds = seconds
        self.clock = clock
        self.hits = {}
        self.lock = threading.Lock()
        self._last_sweep = clock()

    def _sweep(self, now):
        """Drop keys whose window has ended (caller holds the lock)."""
        self._last_sweep = now
        for k in [k for k, v in self.hits.items() if now - v[0] >= self.seconds]:
            self.hits.pop(k, None)

    def allow(self, key):
        if self.limit <= 0:
            return True
        now = self.clock()
        with self.lock:
            # throttled like _Window: never more than one sweep per SWEEP_SECONDS
            if len(self.hits) > SWEEP_MIN_KEYS and now - self._last_sweep >= SWEEP_SECONDS:
                self._sweep(now)
            entry = self.hits.get(key)
            if entry is None or now - entry[0] >= self.seconds:
                entry = self.hits[key] = [now, 0]
            if entry[1] >= self.limit:
                return False
            entry[1] += 1
            return True


chat_min = _Window(CHAT_RATE_PER_MIN, 60)
chat_day = _Window(CHAT_RATE_PER_DAY, 86400)
general_min = _Window(GENERAL_RATE_PER_MIN, 60)
general_day = _FixedWindow(GENERAL_RATE_PER_DAY, 86400)
report_hour = _Window(USER_REPORT_RATE_PER_HOUR, 3600)
report_day = _Window(USER_REPORT_RATE_PER_DAY, 86400)
parking_hour = _Window(PARKING_FULL_RATE_PER_HOUR, 3600)


def _is_trusted_ip(ip):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in TRUSTED_NETS)


def _via_tunnel(request: Request) -> bool:
    """True when the connection came in on the loopback address only cloudflared is pointed at."""
    server = (getattr(request, "scope", None) or {}).get("server") or ("",)
    return server[0] == TUNNEL_ADDR


def client_ip(request: Request) -> str:
    if _via_tunnel(request):
        # Cloudflare sets CF-Connecting-IP to the visitor's address, replacing any the visitor sent. A tunnel
        # request without it still comes from outside: never fall back to the loopback peer, which is trusted.
        return request.headers.get("cf-connecting-ip", "").strip() or "cloudflare"
    peer = request.client.host if request.client else ""
    # Only trust X-Forwarded-For when the direct peer is a local proxy
    if peer in ("127.0.0.1", "::1"):
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            # The proxy appends the real peer; earlier entries come from the client and can be forged
            return fwd.split(",")[-1].strip()
    return peer



def _own_host(request: Request) -> bool:
    """True when the Host is a name only this server's owner can give it. No Host at all: not a browser."""
    try:
        host = (urlsplit("//" + request.headers.get("host", "").strip()).hostname or "").rstrip(".")
    except ValueError:
        return False
    if "." not in host and ":" not in host:
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return host.endswith(".local") or host in OWN_HOSTS


def rate_key(ip: str) -> str:
    """What the per-visitor limits count: the IPv4 address, or the /64 of an IPv6 one."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 4:
        return str(addr)
    if addr.ipv4_mapped:
        return str(addr.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(addr), 64), strict=False).network_address)


def _foreign_origin(request: Request) -> bool:
    """True when a browser sent this from another website's page. Scripts and curl send no Origin."""
    origin = request.headers.get("origin", "").strip().lower()
    if not origin or origin in ALLOWED_ORIGINS:
        return False
    try:
        return urlsplit(origin).netloc != request.headers.get("host", "").strip().lower()   # "null" has no host: foreign
    except ValueError:
        return True


def is_trusted(request: Request) -> bool:
    if ADMIN_TOKEN and hmac.compare_digest(request.headers.get("x-admin-token", "").encode(), ADMIN_TOKEN.encode()):
        return True
    return _is_trusted_ip(client_ip(request)) and _own_host(request)


def without_paths(request: Request, body: dict) -> dict:
    """A patrol or violation answer without this machine's paths (evidence folder and files, model file), unless
    the caller is trusted. The keys stay, empty."""
    if is_trusted(request):
        return body
    out = {**body, **{k: "" for k in ("archive_dir", "detector_path") if k in body}}
    if "items" in out:
        out["items"] = [{**i, "archive": None} if "archive" in i else i for i in out["items"]]
    return out


def _from_own_page(request: Request) -> bool:
    """True when a browser fetched this from one of this site's pages."""
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site == "same-origin"
    # browsers without fetch metadata: fall back to the Referer host
    ref = request.headers.get("referer", "")
    host = request.headers.get("host", "")
    return bool(host) and re.match(rf"^https?://{re.escape(host)}(/|$)", ref) is not None


def _load_secret():
    """The key that signs page-session cookies, made once per instance and kept so a restart keeps them valid."""
    try:
        with open(SESSION_SECRET_FILE, encoding="ascii") as f:
            key = bytes.fromhex(f.read().strip())
        if len(key) >= 32:
            return key
    except (OSError, ValueError):
        pass
    key = os.urandom(32)
    try:
        os.makedirs(os.path.dirname(SESSION_SECRET_FILE), exist_ok=True)
        with open(SESSION_SECRET_FILE, "w", encoding="ascii") as f:
            f.write(key.hex())
    except OSError:
        pass   # cookies then last until the next restart
    return key


_secret = None


def _sign(ts):
    global _secret
    if _secret is None:
        _secret = _load_secret()
    return hmac.new(_secret, str(ts).encode(), hashlib.sha256).hexdigest()[:32]


SELF_CHECK_HEADER = "x-bkk-self-check"
SELF_CHECK_WINDOW = 600


def self_check_token(now=None):
    """Code the security checker sends so its own test requests are recorded as ``self_check``.
    Derived from the session secret, changes every 10 minutes. It never grants trust."""
    global _secret
    if _secret is None:
        _secret = _load_secret()
    n = int((time.time() if now is None else now) // SELF_CHECK_WINDOW)
    return hmac.new(_secret, f"self-check:{n}".encode(), hashlib.sha256).hexdigest()[:32]


def _is_self_check(request):
    """True when the request carries the token for this or the previous window. Never raises."""
    try:
        got = request.headers.get(SELF_CHECK_HEADER)
        if not got:
            return False
        now = time.time()
        return any(hmac.compare_digest(got, self_check_token(now - k * SELF_CHECK_WINDOW)) for k in (0, 1))
    except Exception:
        return False


def session_age(value, now=None):
    """Seconds since a page-session cookie was signed, or None when it is missing, forged or expired."""
    try:
        ts, sig = (value or "").split(".", 1)
        ts = int(ts)
    except ValueError:
        return None
    age = (now or time.time()) - ts
    if not -300 <= age <= SESSION_MAX_AGE or not hmac.compare_digest(sig, _sign(ts)):
        return None
    return age


def _set_session(response, request):
    ts = int(time.time())
    https = _via_tunnel(request) or request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https"
    response.set_cookie(SESSION_COOKIE, f"{ts}.{_sign(ts)}", max_age=SESSION_MAX_AGE, path="/",
                        httponly=True, samesite="strict", secure=https)


def _is_page(path):
    """The page itself: "/", an .html file or an app route. Its request reaches the server on every load
    (no-cache), even when the answer is a 304, so the session cookie rides on it."""
    if path == "/healthz":          # a monitor's probe, not a page: no session cookie
        return False
    last = path.rsplit("/", 1)[-1]
    return path == "/" or last.endswith(".html") or "." not in last


def _secure(response, path=""):
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    # Vite names every /assets/ file by its content hash, so a name never gets new content: Cloudflare's edge
    # and the browser keep it for a year instead of asking the server again (default edge TTL is 4 h).
    if path.startswith("/assets/") and response.status_code == 200:
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    # The page (index.html) names the hashed JS/CSS of the current build. Without this the browser keeps an
    # old copy by heuristic caching (it has Last-Modified only) and a new deploy shows up only after Ctrl+F5.
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


async def _body_over(request: Request, limit: int) -> bool:
    """True when the body is over ``limit`` bytes. Without a Content-Length the body is read here, and what was
    read is kept on the request so the route still gets all of it."""
    if request.headers.get("content-length"):
        try:
            return int(request.headers["content-length"]) > limit
        except ValueError:
            return False
    body = bytearray()
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                return True
    except ClientDisconnect:
        return True   # nobody is left to answer
    request._body = bytes(body)
    return False


def _deny(status, msg):
    return _secure(JSONResponse(status_code=status, content={"error": msg}))


def is_probe(path: str) -> bool:
    return PROBE_PATH.search(path) is not None


def _block(request, ip, kind, status, msg):
    """Record an untrusted request that is being refused, then answer it."""
    if _is_self_check(request):
        kind = "self_check"   # still refused exactly the same; only the record differs
    security_log.log.record(kind, ip, request.url.path, request.method, request.headers.get("user-agent", ""))
    return _deny(status, msg)


async def guard(request: Request, call_next):
    path = request.url.path
    if BAD_PATH.search(path):
        if is_trusted(request):
            return _deny(400, "bad path")
        return _block(request, client_ip(request), "bad_path", 400, "bad path")
    trusted = is_trusted(request)
    if path.startswith(DOC_PATHS) and not trusted:
        return _block(request, client_ip(request), "docs_probe", 404, "not found")
    if not trusted and is_probe(path):
        return _block(request, client_ip(request), "probe", 404, "not found")
    if not path.startswith("/api/"):
        response = await call_next(request)
        if API_SESSION and request.method == "GET" and _is_page(path) and response.status_code < 400:
            age = session_age(request.cookies.get(SESSION_COOKIE))
            if age is None or age > SESSION_RENEW:
                _set_session(response, request)
        return _secure(response, path)

    ip = client_ip(request)
    key = rate_key(ip)

    if request.method not in ("GET", "HEAD", "OPTIONS") and _foreign_origin(request):
        return _block(request, ip, "cross_site", 403, "writes are accepted from this site's own pages only")

    user_report = path == USER_REPORT_PATH and request.method == "POST"
    parking_full = request.method == "POST" and PARKING_FULL_PATH.fullmatch(path) is not None
    if request.method in ("POST", "PUT", "DELETE") and not path.startswith(PUBLIC_WRITE_PREFIXES) and not user_report             and not parking_full:
        if not trusted:
            return _block(request, ip, "control_denied", 403, "control endpoints are limited to the operator")

    if parking_full and not trusted and not parking_hour.allow(key):
        return _block(request, ip, "report_limited", 429, "too many reports, try again later")

    if user_report and not trusted:
        if await _body_over(request, USER_REPORT_MAX_BODY):
            return _block(request, ip, "too_large", 413, "photo too large")
        if not report_hour.allow(key) or not report_day.allow(key):
            return _block(request, ip, "report_limited", 429, "too many reports, try again later")

    if path == "/api/chat" and request.method == "POST" and not trusted:
        if await _body_over(request, CHAT_MAX_BODY):
            return _block(request, ip, "too_large", 413, "message too long")
        if not chat_min.allow(key) or not chat_day.allow(key):
            return _block(request, ip, "chat_limited", 429, "too many chat requests, try again later")

    if path.startswith("/api/telemetry/") and request.method == "POST" and not trusted:
        if await _body_over(request, TELEMETRY_MAX_BODY):
            return _block(request, ip, "too_large", 413, "message too long")

    if not trusted and API_BROWSER_ONLY and not _from_own_page(request):
        return _block(request, ip, "not_browser", 403, "the API answers this site's own pages only")

    session = None
    if not trusted and API_SESSION:
        session = session_age(request.cookies.get(SESSION_COOKIE))
        if session is None:
            return _block(request, ip, "no_session", 403, "the API answers this site's own pages only (reload the page)")

    if not trusted and (not general_min.allow(key) or not general_day.allow(key)):
        return _block(request, ip, "rate_limited", 429, "too many requests")

    response = await call_next(request)
    if session is not None and session > SESSION_RENEW:
        _set_session(response, request)   # a page left open for days keeps working
    return _secure(response)

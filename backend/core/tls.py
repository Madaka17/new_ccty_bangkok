"""
TLS trust for the outside fetches that need intermediate certificates the server does not send.

Some hosts forget an intermediate. Windows fetches the missing one by itself (AIA), but OpenSSL on Linux (the
Raspberry Pi) does not. Every .pem in config/certs is loaded on top of the system store, once.
"""
import os
import ssl
import sys
import tempfile

from backend.core.instance import BASE_DIR
from backend.core.log import get_logger

log = get_logger("TLS")

# Air4Thai sends a Sectigo chain for a Let's Encrypt leaf, issued by YR1 or YR2 (it changes at renewal). Both are
# issued by Root YR, and Root YR is cross-signed by ISRG Root X1 (which Linux trusts), so the bundle carries all three.
# udoncity.go.th sends only its leaf, issued by Certum DV TLS G2 R39 CA.
EXTRA_CA_DIR = os.path.join(BASE_DIR, "config", "certs")
_ctx = None


def extra_ca_context():
    """System trust store plus the bundled intermediates in config/certs (built once)."""
    global _ctx
    if _ctx is None:
        ctx = ssl.create_default_context()
        for name in sorted(os.listdir(EXTRA_CA_DIR)) if os.path.isdir(EXTRA_CA_DIR) else []:
            if name.endswith(".pem"):
                ctx.load_verify_locations(cafile=os.path.join(EXTRA_CA_DIR, name))
        _ctx = ctx
    return _ctx


def opencv_ca_file():
    """One PEM file (system CAs + every .pem in config/certs) for OpenCV's own OpenSSL, which finds no system store
    on Linux. Written to a fresh temp dir: the service runs with PrivateTmp and a read-only /home."""
    candidates = [ssl.get_default_verify_paths().cafile, "/etc/ssl/certs/ca-certificates.crt"]
    system = next((p for p in candidates if p and os.path.exists(p)), None)
    if system is None:
        import certifi
        system = certifi.where()
    out = os.path.join(tempfile.mkdtemp(prefix="opencv-ca-"), "ca-bundle.pem")
    with open(out, "wb") as f:
        with open(system, "rb") as src:
            f.write(src.read())
        for name in sorted(os.listdir(EXTRA_CA_DIR)) if os.path.isdir(EXTRA_CA_DIR) else []:
            if name.endswith(".pem"):
                with open(os.path.join(EXTRA_CA_DIR, name), "rb") as src:
                    f.write(b"\n" + src.read())
    return out


def use_opencv_ca(platform=sys.platform, env=os.environ):
    """Point OpenSSL (used by OpenCV's FFmpeg) at opencv_ca_file() on Linux. Returns the path, or None when nothing
    was set. Verification stays on; a failure is only logged."""
    if platform == "win32" or env.get("SSL_CERT_FILE"):
        return None
    try:
        env["SSL_CERT_FILE"] = opencv_ca_file()
    except Exception as e:  # noqa: BLE001 - streams then fail as before, the service still starts
        log.warning(f"could not build the CA file for OpenCV streams: {e}")
        return None
    return env["SSL_CERT_FILE"]

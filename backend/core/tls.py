"""
TLS trust for the outside fetches that need intermediate certificates the server does not send.

Some hosts forget an intermediate. Windows fetches the missing one by itself (AIA), but OpenSSL on Linux (the
Raspberry Pi) does not. Every .pem in config/certs is loaded on top of the system store, once.
"""
import os
import ssl

from backend.core.instance import BASE_DIR

# Air4Thai sends a Sectigo chain for a Let's Encrypt YR1 leaf. YR1 is issued by Root YR, and Root YR is
# cross-signed by ISRG Root X1 (which Linux trusts), so the bundle carries YR1 and Root YR.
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

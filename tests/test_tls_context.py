import backend.water.air_service as air
from backend.core import tls


def _common_names(ctx):
    return [dict(x[0] for x in c["subject"]).get("commonName") for c in ctx.get_ca_certs()]


def test_context_holds_bundled_intermediates():
    # Air4Thai sends a Sectigo chain for a Let's Encrypt YR1 leaf. Linux needs YR1 and Root YR
    # (cross-signed by ISRG Root X1) bundled, next to the Certum intermediate.
    names = _common_names(tls.extra_ca_context())
    assert "YR1" in names
    assert "Root YR" in names
    assert "Certum DV TLS G2 R39 CA" in names


def test_context_is_built_once():
    assert tls.extra_ca_context() is tls.extra_ca_context()


def test_air_get_uses_extra_ca_context(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(req, timeout=None, context=None):
        seen["context"] = context
        return Resp()

    monkeypatch.setattr(air.urllib.request, "urlopen", fake_urlopen)
    air._get("https://air4thai.pcd.go.th/example")
    assert seen["context"] is tls.extra_ca_context()

import backend.water.air_service as air
from backend.core import tls


def _common_names(ctx):
    return [dict(x[0] for x in c["subject"]).get("commonName") for c in ctx.get_ca_certs()]


def test_context_holds_bundled_intermediates():
    # Air4Thai sends a Sectigo chain for a Let's Encrypt YR1 or YR2 leaf. Linux needs both and Root YR
    # (cross-signed by ISRG Root X1) bundled, next to the Certum intermediate.
    names = _common_names(tls.extra_ca_context())
    assert "YR1" in names
    assert "YR2" in names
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


def test_opencv_ca_file_holds_system_and_bundled_certs(tmp_path):
    import os
    import ssl
    rapidssl = os.path.join(tls.EXTRA_CA_DIR, "rapidssl-g5-tls-rsa4096-sha384-2022-ca1.pem")
    path = tls.opencv_ca_file()
    with open(path) as f:
        bundle = f.read()
    with open(rapidssl) as f:
        assert f.read().strip() in bundle
    ssl.create_default_context(cafile=path)   # loads as a CA file


def test_use_opencv_ca_sets_ssl_cert_file_on_linux_only(monkeypatch):
    monkeypatch.setattr(tls, "opencv_ca_file", lambda: "/tmp/x/ca.pem")
    env = {}
    assert tls.use_opencv_ca("win32", env) is None and env == {}
    assert tls.use_opencv_ca("linux", env) == "/tmp/x/ca.pem"
    assert env == {"SSL_CERT_FILE": "/tmp/x/ca.pem"}


def test_use_opencv_ca_keeps_an_existing_setting(monkeypatch):
    monkeypatch.setattr(tls, "opencv_ca_file", lambda: "/tmp/x/ca.pem")
    env = {"SSL_CERT_FILE": "/etc/mine.pem"}
    assert tls.use_opencv_ca("linux", env) is None
    assert env == {"SSL_CERT_FILE": "/etc/mine.pem"}


def test_use_opencv_ca_failure_is_only_a_warning(monkeypatch):
    def boom():
        raise OSError("no space")
    monkeypatch.setattr(tls, "opencv_ca_file", boom)
    env = {}
    assert tls.use_opencv_ca("linux", env) is None
    assert env == {}


def test_rsc_checks_the_certificate():
    import ssl
    from backend.traffic import rsc_service
    ctx = rsc_service.extra_ca_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert not hasattr(rsc_service, "_SSL_CTX")

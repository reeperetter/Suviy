import ssl

from modules.common import net


def test_context_verifies_and_has_certifi_roots():
    ctx = net.ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    import certifi
    with open(certifi.where(), encoding="ascii") as f:
        n_bundle = f.read().count("BEGIN CERTIFICATE")
    assert ctx.cert_store_stats()["x509_ca"] >= n_bundle * 0.9   # набір certifi завантажено


def test_context_is_cached():
    assert net.ssl_context() is net.ssl_context()


def test_works_without_certifi(monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "certifi":
            raise ImportError
        return real(name, *a, **k)
    monkeypatch.setattr(net, "_ctx", None)
    monkeypatch.setattr(builtins, "__import__", fake)
    assert isinstance(net.ssl_context(), ssl.SSLContext)

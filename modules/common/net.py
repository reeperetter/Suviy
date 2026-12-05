"""Спільне HTTPS-з'єднання програми.

Проблема: у збірці для Windows Python перевіряє сертифікати лише за системним
сховищем, а Windows підвантажує кореневі сертифікати "на вимогу". Тому на
частині комп'ютерів завантаження моделі чи оновлення падало з
`CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate`.

Рішення: довіряємо ОБОМ джерелам - системному сховищу (воно потрібне за
корпоративних проксі й антивірусів, що підміняють сертифікат власним) і
набору certifi, який постачається разом із програмою.
Перевірку сертифіката НЕ вимикаємо.
"""
import ssl
import urllib.request

_ctx = None


def ssl_context():
    global _ctx
    if _ctx is None:
        ctx = ssl.create_default_context()
        try:
            import certifi
            ctx.load_verify_locations(cafile=certifi.where())
        except Exception:                 # без certifi лишається системне сховище
            pass
        _ctx = ctx
    return _ctx


def urlopen(req, timeout=30):
    """urllib.request.urlopen із надійним контекстом SSL."""
    return urllib.request.urlopen(req, timeout=timeout, context=ssl_context())

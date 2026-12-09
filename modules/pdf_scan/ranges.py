"""Збережені діапазони адрес для пошуку сканерів (напр. інша підмережа 192.168.2.0/24).

Діапазон запам'ятовується, лише якщо в ньому щось знайшли, тож випадкові
помилки вводу не накопичуються. Кожен пошук сканерів перевіряє й їх -
корисно, коли МФП отримує інший IP за DHCP або вмикається пізніше.
"""
from . import escl

KEY = "scan/ranges"
LIMIT = 5
RESET_WORDS = ("скинути", "reset", "clear")


def load(settings):
    try:
        value = settings.value(KEY, []) or []
    except Exception:
        return []
    if isinstance(value, str):
        value = [value]
    return [str(v) for v in value if str(v).strip()][:LIMIT]


def remember(settings, text):
    """Додає діапазон (найновіший - останній). -> оновлений список."""
    text = text.strip()
    items = load(settings)
    if text and escl.is_range(text):
        items = [x for x in items if x != text] + [text]
        items = items[-LIMIT:]
        try:
            settings.setValue(KEY, items)
        except Exception:
            pass
    return items


def clear(settings):
    try:
        settings.setValue(KEY, [])
    except Exception:
        pass


def is_reset(text):
    return text.strip().lower() in RESET_WORDS

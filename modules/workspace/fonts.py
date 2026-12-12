"""Шрифти для редактора PDF: системні (скан тек шрифтів) і додані користувачем.

Реєстр: родина -> {(жирний, курсив): шлях до .ttf/.otf}. Імена беремо з таблиці
name самого файлу (без сторонніх бібліотек), TTC-колекції пропускаємо.
"""
import hashlib
import os
import struct
import threading
import sys

import pymupdf

USER_KEY = "editor/fonts"
SYS_PREFIX = "sys:"
EXTS = (".ttf", ".otf")
_MAGIC = (b"\x00\x01\x00\x00", b"OTTO", b"true")

_cache = {"system": None, "user_paths": ()}


def system_font_dirs():
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        dirs = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")]
    elif sys.platform == "darwin":
        dirs = ["/System/Library/Fonts", "/Library/Fonts", os.path.join(home, "Library", "Fonts")]
    else:
        dirs = ["/usr/share/fonts", "/usr/local/share/fonts", os.path.join(home, ".fonts"),
                os.path.join(home, ".local", "share", "fonts")]
    return [d for d in dirs if d and os.path.isdir(d)]


def _decode(raw, platform):
    try:
        return raw.decode("utf-16-be" if platform in (0, 3) else "mac-roman").strip("\x00 ")
    except Exception:
        return ""


def read_names(path):
    """(родина, підродина) з таблиці name шрифту або None, якщо файл не підходить."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if head[:4] not in _MAGIC:
                return None
            n = struct.unpack(">H", head[4:6])[0]
            tables = f.read(16 * n)
            off = ln = 0
            for i in range(n):
                tag, _crc, o, length = struct.unpack(">4sIII", tables[i * 16:i * 16 + 16])
                if tag == b"name":
                    off, ln = o, length
                    break
            if not off or ln > 1_000_000:
                return None
            f.seek(off)
            data = f.read(ln)
        _fmt, count, str_off = struct.unpack(">HHH", data[:6])
        found = {}
        for i in range(count):
            plat, _enc, lang, name_id, length, o = struct.unpack(">HHHHHH", data[6 + i * 12:18 + i * 12])
            if name_id not in (1, 2, 16, 17):
                continue
            text = _decode(data[str_off + o:str_off + o + length], plat)
            if not text:
                continue
            en = plat == 3 and lang == 0x409
            if name_id not in found or en:
                found[name_id] = text
        family = found.get(16) or found.get(1)
        style = found.get(17) or found.get(2) or "Regular"
        return (family, style) if family else None
    except Exception:
        return None


def style_flags(style):
    s = (style or "").lower()
    return ("bold" in s or "black" in s or "heavy" in s), ("italic" in s or "oblique" in s)


def _scan(dirs, limit=6000):
    reg, seen = {}, 0
    for base in dirs:
        for root, _dirs, files in os.walk(base):
            for name in files:
                if not name.lower().endswith(EXTS):
                    continue
                seen += 1
                if seen > limit:
                    return reg
                path = os.path.join(root, name)
                names = read_names(path)
                if names:
                    add_file(reg, path, names)
    return reg


def add_file(reg, path, names=None):
    names = names or read_names(path)
    if not names:
        return None
    family, style = names
    bold, italic = style_flags(style)
    fam = reg.setdefault(family, {})
    key = (bold, italic)
    if "regular" in style.lower() or key not in fam:
        fam.setdefault(key, path)
    return family


def system_registry(refresh=False):
    if _cache["system"] is None or refresh:
        _cache["system"] = _scan(system_font_dirs())
    return _cache["system"]


def system_registry_ready():
    return _cache["system"] is not None


def warm_system_registry(on_done):
    """Сканує системні шрифти у фоні (на Windows це сотні файлів - у GUI-потоці було б підвисання).
    on_done() викликається з фонового потоку."""
    if system_registry_ready():
        on_done()
        return

    def work():
        try:
            system_registry()
        finally:
            on_done()
    threading.Thread(target=work, daemon=True).start()


def user_registry(paths):
    reg = {}
    for p in paths:
        if os.path.isfile(p):
            add_file(reg, p)
    return reg


def user_paths(settings):
    v = settings.value(USER_KEY, [])
    if isinstance(v, str):
        v = [v] if v else []
    return [p for p in (v or []) if p]


def registry(settings=None, wait=True):
    """Усі доступні родини: системні + додані користувачем (останні мають пріоритет).
    wait=False - без очікування сканування: поки воно не завершилось, лише користувацькі."""
    reg = {k: dict(v) for k, v in system_registry().items()} if (wait or system_registry_ready()) else {}
    if settings is not None:
        for fam, files in user_registry(user_paths(settings)).items():
            reg.setdefault(fam, {}).update(files)
    return reg


def remember_user_font(settings, path):
    """Додає файл шрифту до списку користувача. Повертає назву родини або None."""
    names = read_names(path)
    if not names:
        return None
    paths = user_paths(settings)
    if path not in paths:
        paths.append(path)
        settings.setValue(USER_KEY, paths)
    return names[0]


def resolve(family_key, bold, italic):
    """Шлях до файлу шрифту для ключа "sys:<Родина>" з урахуванням початку/стилю,
    а також (використано_жирний, використано_курсив). None - родини немає."""
    if not family_key.startswith(SYS_PREFIX):
        return None
    reg = _active_registry()
    files = reg.get(family_key[len(SYS_PREFIX):])
    if not files:
        return None
    for key in ((bold, italic), (bold, False), (False, italic), (False, False)):
        if key in files:
            return files[key], key
    path = next(iter(files.values()))
    return path, (False, False)


_ACTIVE = {"reg": None}


def set_active_registry(reg):
    _ACTIVE["reg"] = reg


def _active_registry():
    if _ACTIVE["reg"] is None:
        _ACTIVE["reg"] = registry()
    return _ACTIVE["reg"]


def has_glyphs(path, text):
    try:
        font = pymupdf.Font(fontfile=path)
        return all(font.has_glyph(ord(c)) for c in text if not c.isspace())
    except Exception:
        return False


def pdf_fontname(path):
    return "sf" + hashlib.md5(path.encode("utf-8")).hexdigest()[:8]

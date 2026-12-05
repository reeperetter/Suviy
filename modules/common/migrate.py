"""Перенесення даних зі старої назви програми (PDF Manager) на Suviy.

Користувач не повинен втратити завантажені моделі, налаштування чи теку
зі сканами через перейменування. Запускається один раз на початку програми
і нічого не робить, якщо переносити немає чого або нова тека вже існує.
"""
import os
import shutil
import sys

from PyQt5 import QtCore

from modules.common import settings as app_settings_mod

OLD_NAME = "PDFManager"
OLD_SETTINGS_ORG = "pdf-ocr-translator"
OLD_SETTINGS_APP = "PDFManager"
OLD_DOCS_NAME = "PDF Manager"
NEW_NAME = "Suviy"


def _data_base():
    if sys.platform == "win32":
        return os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    return os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")


def _move_dir(old, new):
    """Перейменовує теку, якщо стара є, а нової ще немає. True, якщо перенесено."""
    if not os.path.isdir(old) or os.path.exists(new):
        return False
    try:
        os.rename(old, new)
    except OSError:
        try:
            shutil.copytree(old, new)         # інший диск тощо
        except OSError:
            return False
    return True


def migrate_data_dirs():
    moved = []
    base = _data_base()
    if _move_dir(os.path.join(base, OLD_NAME), os.path.join(base, NEW_NAME)):
        moved.append("data")
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    if _move_dir(os.path.join(docs, OLD_DOCS_NAME), os.path.join(docs, NEW_NAME)):
        moved.append("scans")
    return moved


def migrate_settings():
    """Копіює ключі зі старого сховища QSettings, якщо нове порожнє."""
    new = app_settings_mod.app_settings()
    if new.allKeys():
        return 0
    old = QtCore.QSettings(OLD_SETTINGS_ORG, OLD_SETTINGS_APP)
    keys = old.allKeys()
    for key in keys:
        new.setValue(key, old.value(key))
    new.sync()
    return len(keys)


def migrate_all():
    try:
        return migrate_data_dirs(), migrate_settings()
    except Exception:                                  # перенесення не має валити запуск
        return [], 0

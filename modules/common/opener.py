"""Відкриття тек і посилань у системних програмах - надійно і зі збірки.

У зібраній (PyInstaller) програмі на Linux змінна LD_LIBRARY_PATH вказує на
вбудовані бібліотеки. Дочірній процес xdg-open / файловий менеджер / браузер
успадковує її, підвантажує невідповідні libstdc++/libssl... і мовчки падає, тому
кнопки «Відкрити теку» та посилання «нічого не робили». Тут ми запускаємо їх зі
«чистим» оточенням.
"""
import os
import shutil
import subprocess
import sys

from PyQt5 import QtCore, QtGui

from modules.common.crashlog import logger

# Змінні, які PyInstaller/AppImage підміняють для самої програми.
_LIB_VARS = ("LD_LIBRARY_PATH", "LD_PRELOAD")
_APP_VARS = ("PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE", "QT_PLUGIN_PATH",
             "QT_QPA_PLATFORM_PLUGIN_PATH", "QML2_IMPORT_PATH", "QT_QPA_FONTDIR",
             "APPDIR", "ARGV0", "OWD")


def clean_env(env=None):
    """Копія оточення для зовнішніх програм: без підмін бібліотек самої програми."""
    env = dict(os.environ if env is None else env)
    for var in _LIB_VARS:
        orig = env.pop(var + "_ORIG", None)   # PyInstaller зберігає оригінал тут
        if orig is not None:
            env[var] = orig
        elif getattr(sys, "frozen", False) or "APPIMAGE" in env:
            env.pop(var, None)
    if getattr(sys, "frozen", False) or "APPIMAGE" in env:
        for var in _APP_VARS:
            env.pop(var, None)
    return env


def _linux_openers(target):
    for cmd in (("xdg-open",), ("gio", "open"), ("kde-open5",), ("kde-open",),
                ("gnome-open",), ("exo-open",)):
        if shutil.which(cmd[0]):
            yield list(cmd) + [target]


def _launch(cmd):
    """Запускає без очікування; True, якщо процес стартував."""
    try:
        subprocess.Popen(cmd, env=clean_env(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
        return True
    except OSError as e:
        logger.info("Не вдалося запустити %s: %s", cmd[0], e)
        return False


def _open(target, is_url):
    try:
        if sys.platform == "win32":
            os.startfile(target)                      # noqa: S606 - свідомо: відкрити в системі
            return True
        if sys.platform == "darwin":
            return _launch(["open", target])
        for cmd in _linux_openers(target):
            if _launch(cmd):
                return True
    except Exception:
        logger.exception("Відкриття %s", target)
    # Остання надія - Qt (на Linux він сам викликає xdg-open, але зі старим оточенням).
    url = QtCore.QUrl(target) if is_url else QtCore.QUrl.fromLocalFile(target)
    return bool(QtGui.QDesktopServices.openUrl(url))


def open_path(path):
    """Відкриває теку чи файл у системній програмі. -> True, якщо вдалося запустити."""
    return _open(os.path.abspath(path), is_url=False)


def open_url(url):
    """Відкриває посилання в браузері за замовчуванням."""
    return _open(url, is_url=True)

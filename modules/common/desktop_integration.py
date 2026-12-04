"""Інтеграція AppImage в систему Linux: ярлик у меню програм і іконка на панелі задач.

AppImage - один файл, і сам по собі нічого не реєструє, тому оболонка (GNOME,
KDE...) не знає його іконки й показує стандартну. Ми додаємо стандартний
ярлик у ~/.local/share/applications та іконку в ~/.local/share/icons - лише в
домашню теку користувача, без прав адміністратора; прибирається видаленням цих
двох файлів.
"""
import os
import shutil
import subprocess
import sys

from modules.common.crashlog import logger

APP_ID = "pdfmanager"            # ім'я .desktop-файлу й іконки; також app_id у Wayland
WM_CLASS = "PDFManager"          # WM_CLASS на X11 (ім'я виконуваного файлу)


def appimage_path():
    path = os.environ.get("APPIMAGE")
    return path if path and os.path.isfile(path) else None


def _data_home():
    return os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")


def desktop_file():
    return os.path.join(_data_home(), "applications", f"{APP_ID}.desktop")


def icon_file():
    return os.path.join(_data_home(), "icons", "hicolor", "256x256", "apps", f"{APP_ID}.png")


def desktop_entry(exec_path):
    quoted = '"' + exec_path.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=PDF Manager\n"
        "Comment=Обʼєднання, розділення, OCR, переклад і редагування PDF\n"
        f"Exec={quoted} %F\n"
        f"Icon={APP_ID}\n"
        "Terminal=false\n"
        "Categories=Office;Utility;\n"
        "MimeType=application/pdf;\n"
        f"StartupWMClass={WM_CLASS}\n"
    )


def _bundled_icon():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))))
    p = os.path.join(base, "PDFManager.png")
    return p if os.path.isfile(p) else None


def is_integrated(exec_path=None):
    """Чи є наш ярлик (і, якщо задано, чи вказує він на цей файл AppImage)."""
    try:
        text = open(desktop_file(), encoding="utf-8").read()
    except OSError:
        return False
    return exec_path is None or desktop_entry(exec_path) == text


def integrate(exec_path=None, icon_src=None):
    """Створює/оновлює ярлик та іконку. -> шлях до .desktop; кидає OSError при помилці."""
    exec_path = exec_path or appimage_path()
    if not exec_path:
        raise OSError("Не вдалося визначити шлях до AppImage.")
    os.makedirs(os.path.dirname(desktop_file()), exist_ok=True)
    with open(desktop_file(), "w", encoding="utf-8") as f:
        f.write(desktop_entry(exec_path))
    os.chmod(desktop_file(), 0o755)
    icon_src = icon_src or _bundled_icon()
    if icon_src:
        os.makedirs(os.path.dirname(icon_file()), exist_ok=True)
        shutil.copyfile(icon_src, icon_file())
    _refresh_caches()
    return desktop_file()


def remove():
    for p in (desktop_file(), icon_file()):
        try:
            os.remove(p)
        except OSError:
            pass
    _refresh_caches()


def _refresh_caches():
    """Просимо систему підхопити зміни (необовʼязково; помилки ігноруємо)."""
    from modules.common.opener import clean_env
    for cmd in (["update-desktop-database", os.path.dirname(desktop_file())],
                ["gtk-update-icon-cache", "-f", "-t", os.path.join(_data_home(), "icons", "hicolor")]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, env=clean_env(), timeout=10, check=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                logger.info("Не вдалося виконати %s", cmd[0])

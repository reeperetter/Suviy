import os
import sys

from modules.common import desktop_integration as di
from modules.common import opener


def test_clean_env_restores_original_library_path(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    env = opener.clean_env({"LD_LIBRARY_PATH": "/app/_internal", "LD_LIBRARY_PATH_ORIG": "/usr/lib/x",
                           "PYTHONHOME": "/app", "QT_PLUGIN_PATH": "/app/qt", "HOME": "/h"})
    assert env["LD_LIBRARY_PATH"] == "/usr/lib/x"
    assert "LD_LIBRARY_PATH_ORIG" not in env
    assert "PYTHONHOME" not in env and "QT_PLUGIN_PATH" not in env
    assert env["HOME"] == "/h"
    env = opener.clean_env({"LD_LIBRARY_PATH": "/app/_internal"})      # оригіналу не було
    assert "LD_LIBRARY_PATH" not in env


def test_clean_env_untouched_when_not_frozen(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    env = opener.clean_env({"LD_LIBRARY_PATH": "/custom", "PYTHONPATH": "/p"})
    assert env["LD_LIBRARY_PATH"] == "/custom" and env["PYTHONPATH"] == "/p"


def test_open_path_uses_xdg_open_with_clean_env(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(opener.shutil, "which", lambda n: "/usr/bin/" + n if n == "xdg-open" else None)
    calls = []
    monkeypatch.setattr(opener.subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw)))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/app/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/sys/lib")
    assert opener.open_path(str(tmp_path))
    cmd, kw = calls[0]
    assert cmd == ["xdg-open", str(tmp_path)]
    assert kw["env"]["LD_LIBRARY_PATH"] == "/sys/lib"
    assert kw["start_new_session"] is True


def test_open_falls_back_to_qt_when_no_opener(monkeypatch, qapp, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(opener.shutil, "which", lambda n: None)
    seen = []
    monkeypatch.setattr(opener.QtGui.QDesktopServices, "openUrl", lambda u: seen.append(u.toString()) or True)
    assert opener.open_url("https://example.com/x")
    assert seen == ["https://example.com/x"]


def test_settings_open_button_reports_failure(qapp, monkeypatch, tmp_path):
    import settings_page
    shown = []
    monkeypatch.setattr(opener, "open_path", lambda p: False)
    monkeypatch.setattr(settings_page.QtWidgets.QMessageBox, "information",
                        lambda *a, **k: shown.append(a[2]))
    settings_page._open_dir(str(tmp_path / "новa"), None)
    assert shown and "Вона тут" in shown[0]


def test_desktop_integration_writes_entry_and_icon(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(di, "_refresh_caches", lambda: None)
    appimage = tmp_path / "my apps" / "Suviy.AppImage"
    appimage.parent.mkdir()
    appimage.write_bytes(b"x")
    icon = tmp_path / "i.png"
    icon.write_bytes(b"png")
    assert not di.is_integrated()
    path = di.integrate(str(appimage), str(icon))
    text = open(path, encoding="utf-8").read()
    assert f'Exec="{appimage}" %F' in text           # шлях із пробілом - у лапках
    assert "Icon=suviy" in text and "StartupWMClass=Suviy" in text
    assert open(di.icon_file(), "rb").read() == b"png"
    assert di.is_integrated(str(appimage))
    assert not di.is_integrated(str(tmp_path / "moved.AppImage"))    # файл перенесли -> застарів
    di.remove()
    assert not os.path.exists(di.desktop_file()) and not os.path.exists(di.icon_file())


def test_app_icon_png_exists_and_loads(qapp):
    from PyQt5 import QtGui
    import main
    assert os.path.isfile(main.APP_ICON_PNG)
    assert not QtGui.QIcon(main.APP_ICON_PNG).isNull()


def test_failed_opener_falls_through_to_next(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(opener.shutil, "which", lambda n: "/usr/bin/" + n)
    tried = []

    class P:
        def __init__(self, cmd, **kw):
            tried.append(cmd[0])
            self.code = 3 if cmd[0] == "xdg-open" else 0

        def wait(self, timeout=None):
            return self.code

    monkeypatch.setattr(opener.subprocess, "Popen", P)
    assert opener.open_url("https://example.com")
    assert tried[:2] == ["xdg-open", "gio"]       # xdg-open упав -> спробовано gio


def test_release_page_button_never_silent(qapp, monkeypatch):
    from modules.updater import ui
    shown = []
    monkeypatch.setattr(opener, "open_url", lambda u: False)
    monkeypatch.setattr(ui.QtWidgets.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    ctrl = ui.UpdateController()
    msgs = []
    ctrl.status.connect(msgs.append)
    ctrl.open_release_page()
    assert shown and "github.com" in shown[0]
    assert msgs and "скопійовано" in msgs[0]
    assert "github.com" in qapp.clipboard().text()

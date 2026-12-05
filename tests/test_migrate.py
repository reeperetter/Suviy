from PyQt5 import QtCore

from modules.common import migrate


def test_moves_old_data_dir_and_keeps_models(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "share"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    old = tmp_path / "share" / "PDFManager" / "models"
    old.mkdir(parents=True)
    (old / "model.bin").write_text("x")
    scans = tmp_path / "Documents" / "PDF Manager" / "Скани"
    scans.mkdir(parents=True)
    moved = migrate.migrate_data_dirs()
    assert set(moved) == {"data", "scans"}
    assert (tmp_path / "share" / "Suviy" / "models" / "model.bin").read_text() == "x"
    assert (tmp_path / "Documents" / "Suviy" / "Скани").is_dir()
    assert not (tmp_path / "share" / "PDFManager").exists()


def test_does_not_overwrite_existing_new_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / "PDFManager").mkdir()
    (tmp_path / "Suviy").mkdir()
    assert migrate.migrate_data_dirs() == []
    assert (tmp_path / "PDFManager").exists()


def test_settings_copied_once(tmp_path, monkeypatch):
    QtCore.QSettings.setPath(QtCore.QSettings.NativeFormat, QtCore.QSettings.UserScope, str(tmp_path))
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(tmp_path))
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    old = QtCore.QSettings(migrate.OLD_SETTINGS_ORG, migrate.OLD_SETTINGS_APP)
    old.setValue("window/geometry", "abc")
    old.setValue("ocr/workers", 3)
    old.sync()
    assert migrate.migrate_settings() == 2
    from modules.common.settings import app_settings
    assert str(app_settings().value("ocr/workers")) == "3"
    assert migrate.migrate_settings() == 0          # вдруге нічого не робимо

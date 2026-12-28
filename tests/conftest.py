import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymupdf  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    from PyQt5 import QtCore, QtWidgets
    # Ізолюємо QSettings від налаштувань користувача.
    QtCore.QCoreApplication.setOrganizationName("suviy-tests")
    QtCore.QSettings.setPath(QtCore.QSettings.NativeFormat, QtCore.QSettings.UserScope,
                             tempfile.mkdtemp())
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope,
                             tempfile.mkdtemp())
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    # тести перегляду розраховані на режим «одна сторінка» без мініатюр; усі інші режими вмикаються явно
    from modules.common.settings import app_settings
    app_settings().setValue("view/continuous", "false")
    app_settings().setValue("view/thumbs", "false")
    return app


@pytest.fixture
def make_pdf(tmp_path):
    """make_pdf(name, pages=2, toc=None) -> шлях до простого PDF."""
    def _make(name="a.pdf", pages=2, toc=None, folder=None):
        d = tmp_path / folder if folder else tmp_path
        d.mkdir(parents=True, exist_ok=True)
        path = str(d / name)
        doc = pymupdf.open()
        for i in range(pages):
            doc.new_page().insert_text((72, 72), f"Page {i + 1}")
        if toc:
            doc.set_toc(toc)
        doc.save(path)
        doc.close()
        return path
    return _make


@pytest.fixture(scope="session", autouse=True)
def _fonts_warm():
    """Фонове сканування шрифтів не має працювати під час завершення інтерпретатора."""
    from modules.workspace import fonts
    fonts.system_registry()
    yield


@pytest.fixture(autouse=True)
def _close_top_level_widgets():
    """Вікна, створені тестом, не мають доживати до наступних тестів (накопичені вікна давали segfault)."""
    yield
    from PyQt5 import QtWidgets
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    for w in app.topLevelWidgets():
        try:
            w.close()
            w.deleteLater()
        except RuntimeError:
            pass
    app.processEvents()


@pytest.fixture(autouse=True)
def _fail_on_slot_exceptions():
    """PyQt друкує винятки зі слотів і йде далі; у тестах це має бути провалом, а не тихим повідомленням."""
    import sys
    errors = []
    old = sys.excepthook
    sys.excepthook = lambda *a: errors.append(a)
    try:
        yield
    finally:
        sys.excepthook = old
    if errors:
        raise AssertionError(f"Необроблений виняток у слоті Qt: {errors[0][1]!r}")

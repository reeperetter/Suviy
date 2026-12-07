"""Qt-обгортка оновлень: фонова перевірка, банер зі сповіщенням, установка."""
import logging
import os
import tempfile
import threading

from PyQt5 import QtCore, QtWidgets

from modules.common import opener
from modules.common.progress_task import run_with_progress
from modules.common.settings import app_settings
from modules.updater import core
from version import __version__

logger = logging.getLogger(__name__)


class _Bridge(QtCore.QObject):
    done = QtCore.pyqtSignal(object, str, bool)   # реліз|None, помилка, ручна перевірка


class UpdateController(QtCore.QObject):
    """Перевіряє наявність оновлень і встановлює їх за згодою користувача."""

    available = QtCore.pyqtSignal(object)   # ReleaseInfo нової версії
    status = QtCore.pyqtSignal(str)         # текст для сторінки налаштувань

    def __init__(self, parent=None, busy_check=None):
        super().__init__(parent)
        self._bridge = _Bridge(self)
        self._bridge.done.connect(self._on_result)
        self._busy_check = busy_check or (lambda: False)
        self.release = None

    # ------------------------------------------------------ перевірка --
    def check(self, manual=False):
        """manual=False - тиха перевірка при запуску (з урахуванням налаштувань)."""
        if not manual and not core.should_check(app_settings()):
            return
        self.status.emit("Перевірка оновлень…")

        def work():
            try:
                rel, err = core.fetch_latest(), ""
            except core.UpdateError as e:
                rel, err = None, str(e)
            self._bridge.done.emit(rel, err, manual)

        threading.Thread(target=work, daemon=True).start()

    def _on_result(self, rel, err, manual):
        if err:
            logger.info("Перевірка оновлень (%s): %s", "ручна" if manual else "тиха", err)
            self.status.emit(err if manual else "")
            return
        core.mark_checked(app_settings())
        if rel is None or not core.is_newer(rel.version):
            self.status.emit(f"У вас остання версія ({__version__}).")
            return
        self.release = rel
        self.status.emit(f"Доступна нова версія {rel.version}.")
        skipped = str(app_settings().value(core.KEY_SKIPPED, "") or "")
        if manual or skipped != rel.version:
            self.available.emit(rel)

    def skip(self, rel):
        app_settings().setValue(core.KEY_SKIPPED, rel.version)

    # ---------------------------------------------------- встановлення --
    def open_release_page(self, rel=None):
        rel = rel or self.release
        url = rel.page_url if rel else core.RELEASES_URL
        if opener.open_url(url):
            return
        # Браузер не відкрився: кнопка не повинна «мовчати» - даємо адресу й копіюємо її.
        QtWidgets.QApplication.clipboard().setText(url)
        self.status.emit(f"Не вдалося відкрити браузер. Адресу скопійовано: {url}")
        QtWidgets.QMessageBox.information(
            QtWidgets.QApplication.activeWindow(), "Сторінка завантажень",
            f"Не вдалося відкрити браузер автоматично.\nАдресу скопійовано в буфер обміну:\n\n{url}")

    def install(self, rel, parent_widget):
        """Завантажує й ставить оновлення (лише після натискання користувачем)."""
        kind = core.install_kind()
        name = core.asset_for(kind)
        if name is None or name not in rel.assets:
            QtWidgets.QMessageBox.information(
                parent_widget, "Оновлення",
                "Для цього способу встановлення автоматичне оновлення недоступне.\n"
                "Відкриваю сторінку завантаження - візьміть нову версію звідти.")
            self.open_release_page(rel)
            return
        if self._busy_check():
            QtWidgets.QMessageBox.warning(
                parent_widget, "Оновлення",
                "Зараз виконується обробка файлів. Дочекайтесь завершення й повторіть.")
            return
        try:
            if kind == "appimage":
                target = core.appimage_target()
                dest = target + ".new"
            else:
                dest = os.path.join(tempfile.mkdtemp(prefix="suviy-update-"), name)
        except core.UpdateError as e:
            QtWidgets.QMessageBox.warning(parent_widget, "Оновлення", str(e))
            return

        def work(report, cancel):
            report(0, 0, "Завантаження оновлення…")
            core.download_verified(
                rel, name, dest, cancel=cancel,
                progress=lambda d, t: report(d, t, f"Завантаження оновлення… {d // (1 << 20)} МБ"))
            return dest

        _res, err, cancelled = run_with_progress(
            parent_widget, f"Оновлення до {rel.version}", work)
        if cancelled:
            return
        if err:
            QtWidgets.QMessageBox.warning(parent_widget, "Оновлення", err)
            return
        try:
            if kind == "appimage":
                core.apply_appimage(dest, target)
            else:
                core.apply_windows_installer(dest)
        except Exception as e:
            QtWidgets.QMessageBox.warning(parent_widget, "Оновлення",
                                          f"Не вдалося встановити оновлення: {e}")
            return
        QtWidgets.QApplication.quit()


class UpdateBanner(QtWidgets.QFrame):
    """Смуга зверху вікна: 'Доступна нова версія ...' з кнопками."""

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.setObjectName("UpdateBanner")
        self._controller = controller
        self._rel = None
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 10, 6)
        self.label = QtWidgets.QLabel()
        self.label.setObjectName("UpdateBannerText")
        lay.addWidget(self.label, 1)
        self.btn_update = QtWidgets.QPushButton("Оновити")
        self.btn_update.setObjectName("BtnPrimary")
        self.btn_notes = QtWidgets.QPushButton("Що нового")
        self.btn_notes.setObjectName("BtnSecondary")
        self.btn_skip = QtWidgets.QPushButton("Пропустити версію")
        self.btn_skip.setObjectName("BtnSecondary")
        self.btn_close = QtWidgets.QPushButton("✕")
        self.btn_close.setObjectName("BtnSecondary")
        self.btn_close.setToolTip("Нагадати пізніше")
        self.btn_close.setFixedWidth(34)
        for b in (self.btn_update, self.btn_notes, self.btn_skip, self.btn_close):
            lay.addWidget(b)
        self.btn_update.clicked.connect(lambda: controller.install(self._rel, self.window()))
        self.btn_notes.clicked.connect(lambda: controller.open_release_page(self._rel))
        self.btn_skip.clicked.connect(self._skip)
        self.btn_close.clicked.connect(self.hide)
        controller.available.connect(self.show_release)
        self.hide()

    def show_release(self, rel):
        self._rel = rel
        self.label.setText(f"Доступна нова версія Suviy {rel.version} "
                           f"(у вас {__version__}).")
        self.show()

    def _skip(self):
        self._controller.skip(self._rel)
        self.hide()

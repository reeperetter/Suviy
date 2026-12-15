"""Сторінка "Налаштування": OCR, моделі, гарячі клавіші, вікно."""
import os
import shutil

from PyQt5 import QtCore, QtWidgets

from modules.common import crashlog
from modules.common.settings import app_settings
from modules.pdf_translator import nllb, tesseract_setup
from modules.common.progress_task import run_with_progress
from modules.pdf_translator.nllb_installer import ensure_translation_model
from modules.common import desktop_integration, opener
from modules.updater import core as update_core
import theme as theme_mod
from ui_icons import set_icon
from version import __version__


def _dir_size(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def _open_dir(path, parent=None):
    """Відкриває теку в провіднику; якщо система не змогла - показує шлях."""
    os.makedirs(path, exist_ok=True)
    if not opener.open_path(path):
        QtWidgets.QMessageBox.information(
            parent, "Відкрити теку",
            f"Не вдалося відкрити теку автоматично. Вона тут:\n{path}")


class SettingsPage(QtWidgets.QWidget):
    back_requested = QtCore.pyqtSignal()
    check_updates_requested = QtCore.pyqtSignal()
    open_releases_requested = QtCore.pyqtSignal()

    def __init__(self, shortcuts=(), parent=None):
        super().__init__(parent)
        self._shortcuts = list(shortcuts)
        self._init_ui()
        self.refresh()

    # --------------------------------------------------------- UI --
    def _section(self, layout, title):
        box = QtWidgets.QGroupBox(title)
        inner = QtWidgets.QVBoxLayout(box)
        inner.setSpacing(10)
        layout.addWidget(box)
        return inner

    @staticmethod
    def _muted(text):
        label = QtWidgets.QLabel(text)
        label.setObjectName("MutedLabel")
        label.setWordWrap(True)
        return label

    def _theme_chosen(self, i):
        theme_mod.set_theme(QtWidgets.QApplication.instance(), self.theme_combo.itemData(i))

    def _sync_theme_combo(self):
        i = self.theme_combo.findData(theme_mod.current_mode())
        if i >= 0 and i != self.theme_combo.currentIndex():
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentIndex(i)
            self.theme_combo.blockSignals(False)

    def _init_ui(self):
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(40, 40, 40, 40)
        outer.setSpacing(16)

        head = QtWidgets.QHBoxLayout()
        self.btn_back = QtWidgets.QPushButton("Назад")
        self.btn_back.setObjectName("BtnSecondary")
        set_icon(self.btn_back, "back")
        self.btn_back.setToolTip("Повернутися до файлів і дій (Esc)")
        self.btn_back.clicked.connect(self.back_requested.emit)
        head.addWidget(self.btn_back)
        title = QtWidgets.QLabel("Налаштування")
        title.setObjectName("HomeTitle")
        head.addWidget(title)
        head.addStretch()
        outer.addLayout(head)
        subtitle = QtWidgets.QLabel("Розпізнавання, мовні моделі та гарячі клавіші")
        subtitle.setObjectName("HomeSubtitle")
        outer.addWidget(subtitle)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        outer.addWidget(scroll, 1)
        body = QtWidgets.QWidget()
        scroll.setWidget(body)
        body.setStyleSheet("QLabel { background: transparent; }")
        lay = QtWidgets.QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 10, 0)
        lay.setSpacing(16)

        # --- Оновлення ---
        sec = self._section(lay, "Про програму та оновлення")
        sec.addWidget(QtWidgets.QLabel(f"Suviy, версія {__version__}"))
        self.chk_updates = QtWidgets.QCheckBox("Перевіряти оновлення при запуску")
        self.chk_updates.setToolTip(
            "Один запит до GitHub із назвою програми та версією. Нічого не ставиться "
            "без вашої згоди - лише зʼявляється повідомлення.")
        self.chk_updates.toggled.connect(
            lambda on: app_settings().setValue(update_core.KEY_ENABLED, bool(on)))
        sec.addWidget(self.chk_updates)
        row = QtWidgets.QHBoxLayout()
        self.btn_check_updates = QtWidgets.QPushButton("Перевірити зараз")
        self.btn_check_updates.setObjectName("BtnSecondary")
        set_icon(self.btn_check_updates, "download")
        self.btn_check_updates.clicked.connect(self.check_updates_requested.emit)
        row.addWidget(self.btn_check_updates)
        btn_rel = QtWidgets.QPushButton("Сторінка завантажень")
        btn_rel.setObjectName("BtnSecondary")
        btn_rel.clicked.connect(lambda: self.open_releases_requested.emit())
        row.addWidget(btn_rel)
        btn_log = QtWidgets.QPushButton("Відкрити теку журналів")
        set_icon(btn_log, "folder")
        btn_log.setObjectName("BtnSecondary")
        btn_log.setToolTip("Журнали роботи програми й розпізнавання: їх варто надсилати, якщо щось працює неправильно.")
        btn_log.clicked.connect(lambda: _open_dir(crashlog.log_dir(), self))
        row.addWidget(btn_log)
        row.addStretch()
        sec.addLayout(row)
        self.update_status = self._muted("")
        sec.addWidget(self.update_status)
        if desktop_integration.appimage_path():
            self.btn_integrate = QtWidgets.QPushButton("Додати ярлик і іконку в меню програм")
            self.btn_integrate.setObjectName("BtnSecondary")
            self.btn_integrate.setToolTip(
                "Створює ярлик у ~/.local/share/applications та іконку, щоб на панелі задач "
                "і в меню була іконка програми, а не стандартна.")
            self.btn_integrate.clicked.connect(self._integrate_desktop)
            row = QtWidgets.QHBoxLayout()
            row.addWidget(self.btn_integrate)
            row.addStretch()
            sec.addLayout(row)
            self.btn_integrate.setVisible(not desktop_integration.is_integrated(desktop_integration.appimage_path()))

        # --- Вигляд ---
        sec = self._section(lay, "Вигляд")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Тема:"))
        self.theme_combo = QtWidgets.QComboBox()
        for key, label in (("light", "Світла"), ("dark", "Темна"), ("auto", "Як у системі")):
            self.theme_combo.addItem(label, key)
        self.theme_combo.setCurrentIndex(max(self.theme_combo.findData(theme_mod.current_mode()), 0))
        self.theme_combo.activated.connect(self._theme_chosen)
        row.addWidget(self.theme_combo)
        row.addStretch()
        sec.addLayout(row)
        sec.addWidget(self._muted("Швидко перемкнути можна кнопкою з місяцем/сонцем у верхній панелі."))
        theme_mod.on_theme_changed(self._sync_theme_combo)

        # --- OCR ---
        sec = self._section(lay, "Розпізнавання (OCR)")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Сторінок одночасно:"))
        self.workers_combo = QtWidgets.QComboBox()
        auto = max(1, min(4, (os.cpu_count() or 2) // 2))
        self.workers_combo.addItem(f"Авто ({auto})", 0)
        for n in range(1, 9):
            self.workers_combo.addItem(str(n), n)
        row.addWidget(self.workers_combo)
        row.addStretch()
        sec.addLayout(row)
        sec.addWidget(self._muted(
            "Скільки сторінок розпізнається паралельно. Більше - швидше, але "
            "більше пам'яті й навантаження на процесор. На слабкому комп'ютері "
            "залиште «Авто» або 1."))
        self.workers_combo.currentIndexChanged.connect(self._save_workers)

        # --- NLLB ---
        sec = self._section(lay, "Модель перекладу NLLB-200")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Модель:"))
        self.model_combo = QtWidgets.QComboBox()
        for m in nllb.MODELS:
            self.model_combo.addItem(m.title, m.id)
        row.addWidget(self.model_combo, 1)
        sec.addLayout(row)
        self.model_info = self._muted("")
        sec.addWidget(self.model_info)
        self.model_hint = self._muted("")
        sec.addWidget(self.model_hint)
        self.model_combo.currentIndexChanged.connect(self._select_model)
        self.nllb_status = QtWidgets.QLabel()
        self.nllb_status.setWordWrap(True)
        self.nllb_status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        sec.addWidget(self.nllb_status)
        row = QtWidgets.QHBoxLayout()
        self.btn_nllb_download = QtWidgets.QPushButton("Завантажити модель")
        set_icon(self.btn_nllb_download, "download")
        self.btn_nllb_download.setObjectName("BtnPrimary")
        self.btn_nllb_download.clicked.connect(self._download_nllb)
        btn_open = QtWidgets.QPushButton("Відкрити теку")
        set_icon(btn_open, "folder")
        btn_open.setObjectName("BtnSecondary")
        btn_open.clicked.connect(self._open_nllb_dir)
        self.btn_nllb_test = QtWidgets.QPushButton("Перевірити переклад")
        self.btn_nllb_test.setObjectName("BtnSecondary")
        self.btn_nllb_test.clicked.connect(self._test_nllb)
        self.btn_nllb_delete = QtWidgets.QPushButton("Видалити модель")
        set_icon(self.btn_nllb_delete, "trash")
        self.btn_nllb_delete.setObjectName("BtnDanger")
        self.btn_nllb_delete.clicked.connect(self._delete_nllb)
        for b in (self.btn_nllb_download, self.btn_nllb_test, btn_open, self.btn_nllb_delete):
            row.addWidget(b)
        row.addStretch()
        sec.addLayout(row)
        sec.addWidget(self._muted(
            "Обрана модель завантажується один раз і лежить поруч зі збіркою "
            "(тека models), а якщо туди не можна писати - у теці даних користувача. "
            "Можна тримати кілька моделей і перемикатися між ними; переклад "
            "використовує обрану. Більші моделі точніші, але повільніші й "
            "потребують більше пам'яті. Ліцензія ваг NLLB-200: CC-BY-NC 4.0 "
            "(некомерційна)."))

        # --- Tesseract ---
        sec = self._section(lay, "Мовні моделі Tesseract")
        self.tess_status = QtWidgets.QLabel()
        self.tess_status.setWordWrap(True)
        self.tess_status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        sec.addWidget(self.tess_status)
        row = QtWidgets.QHBoxLayout()
        btn = QtWidgets.QPushButton("Відкрити теку")
        btn.setObjectName("BtnSecondary")
        btn.clicked.connect(
            lambda: _open_dir(os.path.join(tesseract_setup.USER_TESSDATA_ROOT, "tessdata"), self))
        row.addWidget(btn)
        row.addStretch()
        sec.addLayout(row)
        sec.addWidget(self._muted(
            "Додаткові мови розпізнавання докачуються автоматично, коли ви "
            "обираєте мову, якої ще немає."))

        # --- гарячі клавіші ---
        sec = self._section(lay, "Гарячі клавіші")
        grid = QtWidgets.QGridLayout()
        for r, (keys, text) in enumerate(self._shortcuts):
            key_label = QtWidgets.QLabel(f"<b>{keys}</b>")
            grid.addWidget(key_label, r, 0)
            grid.addWidget(QtWidgets.QLabel(text), r, 1)
        grid.setColumnStretch(1, 1)
        sec.addLayout(grid)

        # --- вікно ---
        sec = self._section(lay, "Вікно")
        row = QtWidgets.QHBoxLayout()
        btn = QtWidgets.QPushButton("Скинути розмір і позицію вікна")
        btn.setObjectName("BtnSecondary")
        btn.clicked.connect(self._reset_window)
        row.addWidget(btn)
        row.addStretch()
        sec.addLayout(row)
        sec.addWidget(self._muted("Застосується при наступному запуску."))

        lay.addStretch()

    # ------------------------------------------------------ логіка --
    def showEvent(self, event):
        self.refresh()
        super().showEvent(event)

    def _integrate_desktop(self):
        try:
            desktop_integration.integrate()
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "Ярлик", f"Не вдалося створити ярлик: {e}")
            return
        QtWidgets.QMessageBox.information(
            self, "Ярлик",
            "Ярлик додано в меню програм. Щоб іконка зʼявилась на панелі задач, "
            "перезапустіть програму.")
        self.btn_integrate.hide()          # дія одноразова: кнопка більше не потрібна

    def set_update_status(self, text):
        self.update_status.setText(text)

    def refresh(self):
        self.chk_updates.blockSignals(True)
        self.chk_updates.setChecked(
            str(app_settings().value(update_core.KEY_ENABLED, True)).lower() not in ("false", "0"))
        self.chk_updates.blockSignals(False)
        forced = int(app_settings().value("ocr/workers", 0) or 0)
        self.workers_combo.blockSignals(True)
        self.workers_combo.setCurrentIndex(
            max(0, self.workers_combo.findData(forced)))
        self.workers_combo.blockSignals(False)

        spec = nllb.get_spec()
        self.model_combo.blockSignals(True)
        for i, m in enumerate(nllb.MODELS):
            mark = "✔ " if nllb.find_model(m.id) else ""
            self.model_combo.setItemText(i, mark + m.title)
        self.model_combo.setCurrentIndex(self.model_combo.findData(spec.id))
        self.model_combo.blockSignals(False)
        self.model_info.setText(
            f"{spec.note} Завантаження ≈ {spec.size_mb} МБ, пам'ять ≈ {spec.ram_gb:g} ГБ.")
        hint = nllb.model_hint(spec.id, crashlog.total_memory_mb())
        self.model_hint.setText(hint)
        self.model_hint.setVisible(bool(hint))

        path = nllb.find_model(spec.id)
        if path:
            mb = _dir_size(path) / 1048576
            self.nllb_status.setText(f"✔ Завантажена ({mb:.0f} МБ)\n{path}")
        else:
            self.nllb_status.setText(
                "Не завантажена. Буде запропоновано при першому перекладі.\n"
                f"Куди: {nllb.download_target_hint(spec.id)}")
        self.btn_nllb_download.setEnabled(path is None)
        self.btn_nllb_delete.setEnabled(path is not None)
        self.btn_nllb_test.setEnabled(path is not None)

        tess_dir = os.path.join(tesseract_setup.USER_TESSDATA_ROOT, "tessdata")
        langs = sorted(f[:-len(".traineddata")] for f in os.listdir(tess_dir)
                       if f.endswith(".traineddata")) if os.path.isdir(tess_dir) else []
        cmd = tesseract_setup.TESSERACT_CMD or "не знайдено"
        extra = f"Завантажені мови: {', '.join(langs)}" if langs else "Додаткових мов не завантажено."
        self.tess_status.setText(f"Tesseract: {cmd}\n{extra}\n{tess_dir}")

    def _select_model(self):
        nllb.set_active_model(self.model_combo.currentData())
        self.refresh()

    def _save_workers(self):
        app_settings().setValue("ocr/workers", int(self.workers_combo.currentData() or 0))

    def _download_nllb(self):
        ensure_translation_model(self)
        self.refresh()

    TEST_SAMPLES = [
        ("ukr_Cyrl", "eng_Latn", "Доброго дня! Як у вас справи? Сьогодні гарна погода."),
        ("eng_Latn", "ukr_Cyrl", "The weather is nice today, and we are going to the park."),
        ("rus_Cyrl", "ukr_Cyrl", "Это простой пример текста для проверки перевода."),
    ]

    def _test_nllb(self):
        """Переклад кількох контрольних речень: показує, чи модель працює,
        незалежно від OCR, мови оригіналу та розбиття на рядки."""
        import time

        def work(report, cancel):
            report(0, 0, "Завантаження моделі в пам'ять...")
            tr = nllb.get_translator()
            results = []
            for src, tgt, text in self.TEST_SAMPLES:
                t0 = time.time()
                out = tr.translate([text], src, tgt)[0]
                results.append((src, tgt, text, out, time.time() - t0))
            return results

        results, error, cancelled = run_with_progress(self, "Перевірка перекладу", work)
        if cancelled:
            return
        if error:
            QtWidgets.QMessageBox.warning(self, "Помилка перекладу", error)
            return
        lines = []
        for src, tgt, text, out, secs in results:
            lines.append(f"{src} → {tgt} ({secs:.1f} с)\n  {text}\n  ⇒ {out}")
        QtWidgets.QMessageBox.information(
            self, "Результат перевірки", "\n\n".join(lines))

    def _open_nllb_dir(self):
        path = nllb.find_model()
        _open_dir(path if path else os.path.dirname(nllb.download_target()), self)

    def _delete_nllb(self):
        path = nllb.find_model()
        if not path:
            return
        ans = QtWidgets.QMessageBox.question(
            self, "Видалити модель?",
            f"Буде видалено теку:\n{path}\n\nЗавантажити її знову можна "
            "будь-коли (потрібен інтернет).",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
            QtWidgets.QMessageBox.Cancel)
        if ans != QtWidgets.QMessageBox.Yes:
            return
        nllb.unload()
        try:
            shutil.rmtree(path)
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "Не вдалося видалити", str(e))
        self.refresh()

    def _reset_window(self):
        app_settings().remove("window/geometry")
        QtWidgets.QMessageBox.information(
            self, "Готово", "Розмір вікна буде скинуто при наступному запуску.")

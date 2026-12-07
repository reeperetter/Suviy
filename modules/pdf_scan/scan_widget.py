"""Вкладка «Сканування»: сканування з МФП/сканера по eSCL (AirScan) у PDF.

Потік роботи: знайти сканер -> обрати джерело (скло / АДП), колір,
роздільність, розмір -> «Сканувати» (сторінки додаються до списку; зі скла
можна сканувати ще й ще) -> за потреби змінити порядок, повернути, видалити
-> «Зберегти як PDF».
"""
import os
import threading
from datetime import datetime

from PyQt5 import QtCore, QtGui, QtWidgets

from modules.common.crashlog import logger
from modules.common.settings import app_settings
from modules.pdf_scan import assemble, escl


class _Bridge(QtCore.QObject):
    """Передає результати з фонових потоків у потік інтерфейсу."""
    scanners = QtCore.pyqtSignal(object, str)      # [Scanner], помилка
    caps = QtCore.pyqtSignal(object, str)          # Capabilities, помилка
    page = QtCore.pyqtSignal(object, str)          # bytes, mime
    scan_done = QtCore.pyqtSignal(str, bool)       # помилка, скасовано?
    progress = QtCore.pyqtSignal(str)              # текст стану під час пошуку


class ScanWidget(QtWidgets.QWidget):
    pdf_ready = QtCore.pyqtSignal(str)   # у режимі робочого простору

    def __init__(self, parent=None, workspace_mode=False):
        super().__init__(parent)
        self.workspace_mode = workspace_mode
        self.scanners = []
        self.caps = None
        self.pages = []            # [{"data","mime","rot"}]
        self._report = ""
        self._cancel = threading.Event()
        self._busy = False
        self._bridge = _Bridge(self)
        self._bridge.scanners.connect(self._on_scanners)
        self._bridge.progress.connect(lambda t: self.status.setText(t))
        self._bridge.caps.connect(self._on_caps)
        self._bridge.page.connect(self._on_page)
        self._bridge.scan_done.connect(self._on_scan_done)
        self._build_ui()
        self._load_manual()

    # ------------------------------------------------------------- UI --
    def _build_ui(self):
        root = QtWidgets.QHBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(16)

        left = QtWidgets.QVBoxLayout()
        left.setSpacing(10)
        root.addLayout(left, 0)

        title = QtWidgets.QLabel("Сканування")
        title.setObjectName("HomeTitle")
        left.addWidget(title)
        hint = QtWidgets.QLabel(
            "Для мережевих МФП і сканерів із підтримкою AirScan (eSCL). "
            "Драйвери не потрібні; пристрій має бути в тій самій мережі.")
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        hint.setMaximumWidth(360)
        left.addWidget(hint)

        box = QtWidgets.QGroupBox("Сканер")
        bl = QtWidgets.QVBoxLayout(box)
        self.scanner_combo = QtWidgets.QComboBox()
        self.scanner_combo.currentIndexChanged.connect(self._scanner_selected)
        bl.addWidget(self.scanner_combo)
        row = QtWidgets.QHBoxLayout()
        self.btn_find = QtWidgets.QPushButton("Знайти сканери")
        self.btn_find.setObjectName("BtnSecondary")
        self.btn_find.clicked.connect(self.find_scanners)
        self.btn_manual = QtWidgets.QPushButton("Додати за адресою…")
        self.btn_manual.setObjectName("BtnSecondary")
        self.btn_manual.clicked.connect(self.add_by_address)
        row.addWidget(self.btn_find)
        row.addWidget(self.btn_manual)
        bl.addLayout(row)
        self.status = QtWidgets.QLabel("Натисніть «Знайти сканери».")
        self.status.setObjectName("MutedLabel")
        self.status.setWordWrap(True)
        bl.addWidget(self.status)
        # Звіт пошуку лишається видимим (статус перезаписується іншими повідомленнями).
        self.report_label = QtWidgets.QLabel("")
        self.report_label.setObjectName("MutedLabel")
        self.report_label.setWordWrap(True)
        self.report_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.report_label.setVisible(False)
        bl.addWidget(self.report_label)
        left.addWidget(box)

        opts = QtWidgets.QGroupBox("Параметри")
        form = QtWidgets.QFormLayout(opts)
        self.source_combo = QtWidgets.QComboBox()
        self.color_combo = QtWidgets.QComboBox()
        self.dpi_combo = QtWidgets.QComboBox()
        self.paper_combo = QtWidgets.QComboBox()
        for label, w in (("Джерело:", self.source_combo), ("Колір:", self.color_combo),
                         ("Роздільність (dpi):", self.dpi_combo), ("Розмір аркуша:", self.paper_combo)):
            form.addRow(label, w)
        self.source_combo.currentIndexChanged.connect(self._source_changed)
        left.addWidget(opts)

        self.progress = QtWidgets.QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setTextVisible(False)
        left.addWidget(self.progress)
        self.btn_scan = QtWidgets.QPushButton("Сканувати")
        self.btn_scan.setObjectName("BtnPrimary")
        self.btn_scan.setMinimumHeight(38)
        self.btn_scan.setEnabled(False)
        self.btn_scan.clicked.connect(self.start_scan)
        self.btn_cancel = QtWidgets.QPushButton("Скасувати")
        self.btn_cancel.setObjectName("BtnSecondary")
        self.btn_cancel.setMinimumHeight(35)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_scan)
        left.addWidget(self.btn_scan)
        left.addWidget(self.btn_cancel)
        left.addStretch()

        right = QtWidgets.QVBoxLayout()
        root.addLayout(right, 1)
        right.addWidget(QtWidgets.QLabel("Відскановані сторінки"))
        self.page_list = QtWidgets.QListWidget()
        self.page_list.setViewMode(QtWidgets.QListView.IconMode)
        self.page_list.setIconSize(QtCore.QSize(150, 200))
        self.page_list.setResizeMode(QtWidgets.QListView.Adjust)
        self.page_list.setMovement(QtWidgets.QListView.Static)
        self.page_list.setSpacing(8)
        self.page_list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        right.addWidget(self.page_list, 1)

        tools = QtWidgets.QHBoxLayout()
        for text, slot, name in (("↑ Вгору", lambda: self._move(-1), "BtnSecondary"),
                                 ("↓ Вниз", lambda: self._move(1), "BtnSecondary"),
                                 ("↻ Повернути", self._rotate_selected, "BtnSecondary"),
                                 ("Видалити", self._delete_selected, "BtnDanger"),
                                 ("Очистити все", self._clear_pages, "BtnDanger")):
            b = QtWidgets.QPushButton(text)
            b.setObjectName(name)
            b.clicked.connect(slot)
            tools.addWidget(b)
        tools.addStretch()
        right.addLayout(tools)

        if self.workspace_mode:
            dir_row = QtWidgets.QHBoxLayout()
            dir_row.addWidget(QtWidgets.QLabel("Тека для сканів:"))
            self.scan_dir_label = QtWidgets.QLabel()
            self.scan_dir_label.setWordWrap(True)
            dir_row.addWidget(self.scan_dir_label, 1)
            btn_dir = QtWidgets.QPushButton("Змінити…")
            btn_dir.setObjectName("BtnSecondary")
            btn_dir.clicked.connect(self.choose_scans_dir)
            dir_row.addWidget(btn_dir)
            right.addLayout(dir_row)
            self._refresh_scan_dir_label()

        self.btn_save = QtWidgets.QPushButton("Зберегти як PDF…")
        self.btn_save.setObjectName("BtnPrimary")
        self.btn_save.setMinimumHeight(38)
        self.btn_save.setEnabled(False)
        self.btn_save.clicked.connect(self.save_pdf)
        right.addWidget(self.btn_save)
        if self.workspace_mode:
            self.btn_save.setObjectName("BtnSecondary")
            self.btn_to_ws = QtWidgets.QPushButton("Додати до файлів і закрити")
            self.btn_to_ws.setObjectName("BtnPrimary")
            self.btn_to_ws.setMinimumHeight(38)
            self.btn_to_ws.setEnabled(False)
            self.btn_to_ws.clicked.connect(self.add_to_workspace)
            right.addWidget(self.btn_to_ws)

    # ---------------------------------------------------- пошук/можливості --
    def _set_busy(self, busy):
        self._busy = busy
        self.progress.setRange(0, 0 if busy else 1)
        self.btn_find.setEnabled(not busy)
        self.btn_manual.setEnabled(not busy)
        self.scanner_combo.setEnabled(not busy)
        self.btn_scan.setEnabled(not busy and self.caps is not None)

    def _load_manual(self):
        """Додані вручну сканери зберігаються між запусками."""
        try:
            urls = app_settings().value("scan/manual", []) or []
            if isinstance(urls, str):
                urls = [urls]
        except Exception:
            urls = []
        for u in urls:
            self._add_scanner(escl.Scanner(u.split("//", 1)[-1].split("/")[0], u), select=False)

    def _remember_manual(self, scanner):
        try:
            urls = app_settings().value("scan/manual", []) or []
            if isinstance(urls, str):
                urls = [urls]
            if scanner.base_url not in urls:
                app_settings().setValue("scan/manual", list(urls) + [scanner.base_url])
        except Exception:
            pass

    def _add_scanner(self, scanner, select=True):
        for i, s in enumerate(self.scanners):
            if s.base_url == scanner.base_url:
                if select:
                    self.scanner_combo.setCurrentIndex(i)
                return
        self.scanners.append(scanner)
        self.scanner_combo.blockSignals(True)
        self.scanner_combo.addItem(f"{scanner.name}  ({scanner.base_url.split('//', 1)[-1].split('/')[0]})")
        self.scanner_combo.blockSignals(False)
        if select or self.scanner_combo.count() == 1:
            self.scanner_combo.setCurrentIndex(len(self.scanners) - 1)
            self._scanner_selected()

    def find_scanners(self):
        self.status.setText("Пошук сканерів у мережі (до ~15 с)…")
        self._set_busy(True)

        def work():
            try:
                found = escl.discover(timeout=6.0, progress=self._bridge.progress.emit)
                self._report = found.report
                self._bridge.scanners.emit(list(found), "")
            except Exception as e:
                logger.exception("Пошук сканерів")
                self._bridge.scanners.emit([], str(e))
        threading.Thread(target=work, daemon=True, name="scan-discover").start()

    def _on_scanners(self, found, error):
        self._set_busy(False)
        if error:
            self.status.setText(error)
            return
        for s in found:
            self._add_scanner(s, select=False)
        report = getattr(self, "_report", "")
        if report:
            self.report_label.setText("Звіт пошуку: " + report)
            self.report_label.setVisible(True)
        if found:
            self.status.setText(f"Знайдено: {len(found)}. ({report})" if report
                                else f"Знайдено: {len(found)}.")
            if self.caps is None and self.scanners:
                self.scanner_combo.setCurrentIndex(0)
                self._scanner_selected()
        else:
            self.status.setText(
                "Сканерів із підтримкою eSCL (AirScan) не знайдено. Перевірте, що МФП увімкнено "
                "й у тій самій мережі; у веб-інтерфейсі МФП має бути ввімкнено AirPrint/Mopria/eSCL. "
                "Інша підмережа - введіть її через «Додати за адресою» (напр. 192.168.2.0/24). "
                "Старі моделі без eSCL (лише TWAIN/WSD) ця програма сканувати не вміє."
                + (f" ({report})" if report else ""))

    def add_by_address(self):
        text, ok = QtWidgets.QInputDialog.getText(
            self, "Додати сканер",
            "IP-адреса або ім'я МФП (напр. 192.168.1.50 чи 192.168.1.50:8080).\n"
            "Щоб знайти всі МФП іншої мережі - діапазон: 192.168.2.0/24 або 192.168.2.10-80:")
        if not ok or not text.strip():
            return
        text = text.strip()
        self.status.setText("Перевірка сканера…")
        self._set_busy(True)

        def work():
            try:
                if escl.is_range(text):
                    found = escl.discover(deep=False, extra_targets=[text], timeout=0.5,
                                          progress=self._bridge.progress.emit)
                    self._report = found.report
                    for s in found:
                        self._remember_manual(s)
                    self._bridge.scanners.emit(list(found), "")
                    return
                s = escl.scanner_from_address(text)
                self._bridge.scanners.emit([s], "")
                self._remember_manual(s)
            except Exception as e:
                self._bridge.scanners.emit([], str(e))
        threading.Thread(target=work, daemon=True, name="scan-add").start()

    def _scanner_selected(self):
        i = self.scanner_combo.currentIndex()
        self.caps = None
        self.btn_scan.setEnabled(False)
        if i < 0 or i >= len(self.scanners):
            return
        scanner = self.scanners[i]
        self.status.setText("Отримання можливостей сканера…")

        def work():
            try:
                self._bridge.caps.emit(scanner.capabilities(), "")
            except Exception as e:
                self._bridge.caps.emit(None, str(e))
        threading.Thread(target=work, daemon=True, name="scan-caps").start()

    def _on_caps(self, caps, error):
        if error or caps is None:
            self.caps = None
            self.status.setText(error or "Не вдалося отримати можливості сканера.")
            return
        self.caps = caps
        self.status.setText(f"Готово: {caps.make_model or 'сканер'}.")
        s = app_settings()
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        for key in (escl.SOURCE_PLATEN, escl.SOURCE_FEEDER, escl.SOURCE_DUPLEX):
            if key in caps.sources:
                self.source_combo.addItem(escl.SOURCE_TITLES[key], key)
        want = s.value("scan/source", escl.SOURCE_PLATEN)
        idx = self.source_combo.findData(want)
        self.source_combo.setCurrentIndex(max(idx, 0))
        self.source_combo.blockSignals(False)
        self._source_changed()
        self.btn_scan.setEnabled(not self._busy)

    def _source_changed(self):
        key = self.source_combo.currentData()
        if not self.caps or key not in self.caps.sources:
            return
        sc = self.caps.sources[key]
        s = app_settings()

        def fill(combo, items, saved, default):
            combo.clear()
            for text, data in items:
                combo.addItem(text, data)
            i = combo.findData(saved)
            if i < 0:
                i = combo.findData(default)
            combo.setCurrentIndex(max(i, 0))

        modes = sc.color_modes or ["RGB24", "Grayscale8", "BlackAndWhite1"]
        fill(self.color_combo, [(escl.COLOR_TITLES.get(m, m), m) for m in modes
                                if m in escl.COLOR_TITLES] or [("Кольоровий", "RGB24")],
             s.value("scan/color", "RGB24"), "RGB24")
        dpis = sc.resolutions or [150, 300, 600]
        try:
            saved_dpi = int(s.value("scan/dpi", 300))
        except (TypeError, ValueError):
            saved_dpi = 300
        fill(self.dpi_combo, [(str(d), d) for d in dpis], saved_dpi,
             min(dpis, key=lambda d: abs(d - 300)))
        papers = [(k, k) for k in escl.PAPER_SIZES] + [("Максимальна область сканера", "max")]
        fill(self.paper_combo, papers, s.value("scan/paper", "A4"), "A4")

    # --------------------------------------------------------- сканування --
    def current_settings(self):
        src = self.source_combo.currentData()
        color = self.color_combo.currentData() or "RGB24"
        return escl.ScanSettings(
            source=src, color_mode=color, dpi=int(self.dpi_combo.currentData() or 300),
            paper=self.paper_combo.currentData() or "A4",
            document_format=escl.choose_format(self.caps.sources[src], color))

    def start_scan(self):
        if self._busy or not self.caps:
            return
        scanner = self.scanners[self.scanner_combo.currentIndex()]
        settings = self.current_settings()
        src_caps = self.caps.sources[settings.source]
        s = app_settings()
        s.setValue("scan/source", settings.source)
        s.setValue("scan/color", settings.color_mode)
        s.setValue("scan/dpi", settings.dpi)
        s.setValue("scan/paper", settings.paper)
        self._dpi = settings.dpi
        self._cancel.clear()
        self._scanning = True
        self.status.setText("Сканування… Не відкривайте кришку до завершення.")
        self._set_busy(True)
        self.btn_cancel.setVisible(True)
        self.btn_cancel.setEnabled(True)
        self.btn_scan.setVisible(False)

        def on_page(data, mime, n):
            for d, m in assemble.to_image_page(data, mime, settings.dpi):
                self._bridge.page.emit(d, m)

        def work():
            try:
                escl.scan(scanner, settings, src_caps, self._cancel, on_page)
                self._bridge.scan_done.emit("", self._cancel.is_set())
            except Exception as e:
                logger.exception("Сканування")
                self._bridge.scan_done.emit(str(e), self._cancel.is_set())
        threading.Thread(target=work, daemon=True, name="scan-job").start()

    def _cancel_scan(self):
        self._cancel.set()
        self.btn_cancel.setEnabled(False)
        self.status.setText("Скасування…")

    def _on_page(self, data, mime):
        self.pages.append({"data": data, "mime": mime, "rot": 0})
        self._refresh_list()
        self.status.setText(f"Отримано сторінок: {len(self.pages)}…")

    def _on_scan_done(self, error, cancelled):
        self._scanning = False
        self._set_busy(False)
        self.btn_cancel.setVisible(False)
        self.btn_scan.setVisible(True)
        self.btn_scan.setEnabled(self.caps is not None)
        if error:
            self.status.setText(error)
            QtWidgets.QMessageBox.warning(self, "Сканування", error)
        elif cancelled:
            self.status.setText("Скасовано.")
        else:
            self.status.setText(
                f"Готово. Сторінок у списку: {len(self.pages)}. Для зі скла можна "
                "покласти наступний аркуш і натиснути «Сканувати» ще раз.")

    # ---------------------------------------------------- список сторінок --
    def _thumb(self, page):
        data, mime = assemble.rotate(page["data"], page["mime"], page["rot"])
        pix = QtGui.QPixmap()
        pix.loadFromData(data)
        return pix.scaled(150, 200, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)

    def _refresh_list(self, select=()):
        self.page_list.clear()
        for i, page in enumerate(self.pages, 1):
            item = QtWidgets.QListWidgetItem(QtGui.QIcon(self._thumb(page)), f"Стор. {i}")
            self.page_list.addItem(item)
        for r in select:
            if 0 <= r < self.page_list.count():
                self.page_list.item(r).setSelected(True)
        self.btn_save.setEnabled(bool(self.pages))
        if getattr(self, "btn_to_ws", None):
            self.btn_to_ws.setEnabled(bool(self.pages))

    def _selected_rows(self):
        return sorted(self.page_list.row(i) for i in self.page_list.selectedItems())

    def _move(self, delta):
        rows = self._selected_rows()
        if not rows:
            return
        if delta < 0 and rows[0] == 0 or delta > 0 and rows[-1] == len(self.pages) - 1:
            return
        for r in (reversed(rows) if delta > 0 else rows):
            self.pages[r], self.pages[r + delta] = self.pages[r + delta], self.pages[r]
        self._refresh_list([r + delta for r in rows])

    def _rotate_selected(self):
        rows = self._selected_rows()
        for r in rows:
            self.pages[r]["rot"] = (self.pages[r]["rot"] + 90) % 360
        self._refresh_list(rows)

    def _delete_selected(self):
        rows = self._selected_rows()
        for r in reversed(rows):
            del self.pages[r]
        self._refresh_list()

    def _clear_pages(self):
        if self.pages and QtWidgets.QMessageBox.question(
                self, "Очистити", "Видалити всі відскановані сторінки?") != QtWidgets.QMessageBox.Yes:
            return
        self.pages.clear()
        self._refresh_list()

    # ------------------------------------------------------------- збереження --
    def save_pdf(self, path=None):
        if not self.pages:
            return
        if not path:
            start = app_settings().value("last_dir", os.path.expanduser("~"))
            name = datetime.now().strftime("Скан_%Y%m%d_%H%M%S.pdf")
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, "Зберегти PDF", os.path.join(str(start), name), "PDF (*.pdf)")
            if not path:
                return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            assemble.pages_to_pdf(
                [(p["data"], p["mime"], p["rot"]) for p in self.pages], path,
                dpi=getattr(self, "_dpi", 300))
        except Exception as e:
            logger.exception("Збереження скану")
            QtWidgets.QMessageBox.critical(self, "Помилка", f"Не вдалося зберегти: {e}")
            return
        app_settings().setValue("last_dir", os.path.dirname(path))
        self.status.setText(f"Збережено: {path}")

    DEFAULT_SCANS_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Suviy", "Скани")

    def scans_dir(self):
        """Тека для сканів: обрана користувачем (QSettings `scan/dir`) або типова."""
        base = str(app_settings().value("scan/dir", "") or "") or self.DEFAULT_SCANS_DIR
        try:
            os.makedirs(base, exist_ok=True)
        except OSError:
            base = os.path.expanduser("~")
        return base

    def _refresh_scan_dir_label(self):
        if hasattr(self, "scan_dir_label"):
            d = str(app_settings().value("scan/dir", "") or "") or self.DEFAULT_SCANS_DIR
            self.scan_dir_label.setText(d)
            self.scan_dir_label.setToolTip(d)

    def choose_scans_dir(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Тека для сканів", self.scans_dir())
        if d:
            app_settings().setValue("scan/dir", d)
            self._refresh_scan_dir_label()

    def add_to_workspace(self):
        """Зберігає скан у теці «Документи/Suviy/Скани» і передає в робочий простір."""
        if not self.pages:
            return
        path = os.path.join(self.scans_dir(), datetime.now().strftime("Скан_%Y%m%d_%H%M%S.pdf"))
        self.save_pdf(path)
        if os.path.isfile(path):
            self.pdf_ready.emit(path)

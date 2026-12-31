import os

from PyQt5 import QtCore, QtGui, QtWidgets

from modules.common.settings import app_settings
from modules.updater.ui import UpdateBanner, UpdateController
from modules.workspace.workspace_page import WorkspacePage
from settings_page import SettingsPage


class MainHubWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Suviy")
        self.resize(1350, 880)
        self.setMinimumSize(1000, 650)

        self._init_ui()
        self._init_shortcuts()
        self._restore_window_state()

    # ------------------------------------------------ стан вікна --
    def _restore_window_state(self):
        self._has_saved_geometry = False
        try:
            geometry = app_settings().value("window/geometry")
            if geometry:
                self._has_saved_geometry = bool(self.restoreGeometry(geometry))
        except Exception:
            pass  # пошкоджені налаштування - лишаємо розмір за замовчуванням

    def show_initial(self):
        """Показує вікно: розгорнутим на весь екран, якщо розмір ще не запамʼятовано.

        Якщо користувач сам змінив розмір (або зняв розгортання), наступного разу
        вікно відкриється таким, яким його закрили.
        """
        if self._has_saved_geometry:
            self.show()
        else:
            self.showMaximized()

    def open_paths(self, paths):
        """Відкриває файли, передані з командного рядка або іншим запуском програми, і виводить вікно вперед."""
        from modules.common import crashlog
        crashlog.logger.info("Відкриваємо файли: %r", paths)
        self.go_to_module(0)
        added = self.workspace_page.add_paths(paths, origin="added")
        if len(added) == 1:                                  # один файл - одразу показуємо його
            self.workspace_page._select_rows([self.workspace_page.model.files.index(added[0])])
        elif not added:                                      # вже у списку: просто вибираємо його
            files = self.workspace_page.model.files
            rows = [i for i, f in enumerate(files) if os.path.abspath(f.path) in {os.path.abspath(p) for p in paths}]
            if len(rows) == 1:
                self.workspace_page._select_rows(rows)
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        try:
            app_settings().setValue("window/geometry", self.saveGeometry())
        except Exception:
            pass
        super().closeEvent(event)

    # ------------------------------------------------ гарячі клавіші --
    SHORTCUTS = [
        ("Ctrl+O", "Додати файли до списку"),
        ("Ctrl+0", "Файли та дії (повернутися з налаштувань)"),
        ("Ctrl+1 … Ctrl+9", "Вибрати дію: обʼєднати, розділити, повернути, обрізати, стиснути, "
                            "конвертувати, редактор PDF, розпізнати, перекласти"),
        ("Ctrl+P", "Друк вибраних файлів"),
        ("Ctrl+,", "Налаштування"),
        ("Esc", "Назад з налаштувань"),
        ("Ctrl+Q", "Вийти"),
    ]

    def _init_shortcuts(self):
        self.shortcuts = {}

        def add(seq, handler):
            sc = QtWidgets.QShortcut(QtGui.QKeySequence(seq), self)
            sc.setContext(QtCore.Qt.WindowShortcut)
            sc.activated.connect(handler)
            self.shortcuts[seq] = sc

        add("Ctrl+O", self._shortcut_add_files)
        add("Ctrl+Q", self.close)
        add("Ctrl+,", lambda: self.go_to_module(1))
        add("Ctrl+0", lambda: self.go_to_module(0))
        add("Ctrl+P", lambda: self._shortcut_action(9))
        add("Esc", self._escape)
        for i in range(1, 10):
            add(f"Ctrl+{i}", lambda i=i: self._shortcut_action(i - 1))

    def _escape(self):
        if self.stack.currentIndex() == 1:
            self.go_to_module(0)

    def _shortcut_action(self, index):
        self.go_to_module(0)
        self.workspace_page.select_action_index(index)

    def _shortcut_add_files(self):
        self.go_to_module(0)
        self.workspace_page.add_files_dialog()

    def _init_ui(self):
        self.stack = QtWidgets.QStackedWidget()
        self.stack.setObjectName("ContentArea")
        central = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(central)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.updater = UpdateController(self, busy_check=lambda: self.workspace_page._running)
        self.update_banner = UpdateBanner(self.updater)
        col.addWidget(self.update_banner)
        col.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.workspace_page = WorkspacePage()
        self.settings_page = SettingsPage(self.SHORTCUTS)
        self.settings_page.check_updates_requested.connect(lambda: self.updater.check(manual=True))
        self.settings_page.open_releases_requested.connect(self.updater.open_release_page)
        self.updater.status.connect(self.settings_page.set_update_status)
        self.stack.addWidget(self.workspace_page)
        self.stack.addWidget(self.settings_page)
        self.workspace_page.settings_requested.connect(lambda: self.go_to_module(1))
        self.settings_page.back_requested.connect(lambda: self.go_to_module(0))

    def go_to_module(self, index):
        """0 - файли та дії, 1 - налаштування."""
        self.stack.setCurrentIndex(index)
        if index == 1:
            self.settings_page.refresh()

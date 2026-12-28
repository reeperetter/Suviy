"""Робочий простір: файли зліва, перегляд і дії справа.

Філософія: спочатку обираємо файли (або скануємо), потім застосовуємо до них
будь-яку дію. Результат - нові файли поруч з оригіналами, вони самі
з'являються в списку, тож наступну дію можна застосувати відразу.
"""
import os
import threading

import pymupdf
from PyQt5 import QtCore, QtGui, QtWidgets

from modules.common.crashlog import logger
from modules.common.settings import app_settings
from modules.workspace import actions as actions_mod
from modules.workspace.files import ALL_EXT, WorkspaceModel
from modules.workspace.preview import PagePreview
from theme import COLORS, current_mode, is_dark, on_theme_changed, set_theme
from ui_icons import action_icon, create_vector_icon, set_icon

GROUP_CATS = {"Сторінки": "pages", "Вигляд і формат": "format", "Текст": "text", "Вивід": "output"}
DARK_ICON = "#FFFFFF"   # іконки на кнопках із темним тлом

FILTER = "Підтримувані файли (" + " ".join("*" + e for e in sorted(ALL_EXT)) + ");;Усі файли (*)"


def human_size(n):
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024


class _Bridge(QtCore.QObject):
    log = QtCore.pyqtSignal(str)
    progress = QtCore.pyqtSignal(int, int)
    done = QtCore.pyqtSignal(object, str)   # [paths], помилка


class _RibbonApi:
    """Дає дії змогу додати власні групи кнопок у свою вкладку стрічки (вони зникають, коли дію закрито)."""

    def __init__(self, row):
        self.row = row
        self._items = []

    def add_group(self, caption, widget):
        sep = QtWidgets.QFrame()
        sep.setObjectName("RibbonSep")
        sep.setFrameShape(QtWidgets.QFrame.VLine)
        box = QtWidgets.QVBoxLayout()
        box.setSpacing(0)
        box.addWidget(widget, 1)
        cap = QtWidgets.QLabel(caption)
        cap.setObjectName("RibbonCaption")
        cap.setAlignment(QtCore.Qt.AlignHCenter)
        cap.setVisible(False)                  # підписи груп забирають висоту, а кнопки й так підписані
        widget.setToolTip(widget.toolTip() or caption)
        box.addWidget(cap)
        pos = self.row.count() - 1             # останній елемент - розтяжка
        self.row.insertWidget(pos, sep)
        self.row.insertLayout(pos + 1, box)
        self._items += [sep, widget, cap]

    def clear(self):
        for w in self._items:
            w.setParent(None)
            w.deleteLater()
        self._items = []


class _ActionDialog(QtWidgets.QDialog):
    """Вікно параметрів для пакетних дій (злиття, розділення): не займає місце поруч із переглядом."""

    def __init__(self, page):
        super().__init__(page)
        self._page = page
        self.setObjectName("ActionDialog")
        self.setModal(False)
        self.setMinimumWidth(420)
        QtWidgets.QVBoxLayout(self).setContentsMargins(10, 10, 10, 10)

    def closeEvent(self, e):
        if self._page._running:
            e.ignore()                      # дію виконано ще не до кінця
            return
        super().closeEvent(e)

    def reject(self):
        if not self._page._running:
            super().reject()


class _FileList(QtWidgets.QListWidget):
    files_dropped = QtCore.pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setIconSize(QtCore.QSize(40, 54))
        self.setSpacing(2)

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else super().dragMoveEvent(e)

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            self.files_dropped.emit([u.toLocalFile() for u in e.mimeData().urls()])
            e.acceptProposedAction()
        else:
            super().dropEvent(e)


def _thumb(wf):
    """Мініатюра першої сторінки / зображення (None - стандартна іконка)."""
    try:
        if wf.is_pdf and not wf.error:
            with pymupdf.open(wf.path) as doc:
                page = doc[0]
                z = 54 / page.rect.height
                p = page.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
                img = QtGui.QImage(p.samples, p.width, p.height, p.stride, QtGui.QImage.Format_RGB888)
                return QtGui.QPixmap.fromImage(img.copy())
        if wf.kind == "image":
            pm = QtGui.QPixmap(wf.path)
            if not pm.isNull():
                return pm.scaled(40, 54, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    except Exception:
        pass
    return None


class WorkspacePage(QtWidgets.QWidget):
    settings_requested = QtCore.pyqtSignal()

    def __init__(self, actions=None, parent=None):
        super().__init__(parent)
        self.model = WorkspaceModel(self)
        self.actions = actions or actions_mod.default_actions()
        self._cat_of = {}
        self.current = None
        self._running = False
        self._hold = False
        self._cancel = threading.Event()
        self._bridge = _Bridge(self)
        self._bridge.log.connect(self._on_log)
        self._bridge.progress.connect(self._on_progress)
        self._bridge.done.connect(self._on_done)
        self._thumbs = {}
        self.setAcceptDrops(True)
        self._build()
        for seq, slot in (("Ctrl+F", lambda: self.preview.show_search()),
                          ("F3", lambda: self.preview.search_step(1)),
                          ("Shift+F3", lambda: self.preview.search_step(-1))):
            sc = QtWidgets.QShortcut(QtGui.QKeySequence(seq), self)
            sc.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)
        self.model.changed.connect(self._refresh_list)
        self._update_actions()

    # --------------------------------------------------------------- тема --
    def _toggle_theme(self):
        set_theme(QtWidgets.QApplication.instance(), "light" if is_dark() else "dark")

    def _refresh_theme_widgets(self):
        """Перебудовує те, що малюється «запеченим» кольором: логотип, іконки дій, кнопку теми."""
        self.logo.setPixmap(create_vector_icon("doc", COLORS["accent"]).pixmap(30, 30))
        dark = is_dark()
        set_icon(self.btn_theme, "sun" if dark else "moon", DARK_ICON)
        self.btn_theme.setToolTip("Світла тема" if dark else "Темна тема")
        self.btn_theme.setProperty("mode", current_mode())
        for a in getattr(self, "actions", []):
            b = self.action_buttons.get(a.id) if hasattr(self, "action_buttons") else None
            if b is not None and a.icon:
                b.setIcon(action_icon(a.icon, self._cat_of.get(a.id, "format")))

    # --------------------------------------------------------------- UI --
    # Вкладки стрічки: (назва, [(підпис групи, [id дій])]); спеціальні елементи - рядки "@..."
    RIBBON = (
        ("Файл", (("Файли", ("@add", "@folder", "@scan", "@files")), ("Вивід", ("print",)))),
        ("Перегляд", (("Пошук", ("@search",)), ("Масштаб", ("@zoom_out", "@zoom_in", "@fit", "@100")),
                      ("Сторінки", ("@prev", "@next", "@continuous", "@thumbs")))),
        ("Редагування", (("Документ", ("edit",)), ("Текст і зображення", ("ocr", "translate")))),
        ("Сторінки", (("Сторінки", ("merge", "split", "rotate")), ("Вигляд", ("crop",)))),
        ("Інструменти", (("Файл", ("compress", "convert")),)),
    )

    def _ribbon_button(self, text, icon, cat, slot=None, checkable=False, tip=""):
        b = QtWidgets.QToolButton()
        b.setObjectName("RibbonBtn")
        b.setProperty("cat", cat)
        b.setText(text)
        b.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon)
        b.setCheckable(checkable)
        b.setAutoRaise(True)
        b.setFixedHeight(48)
        b.setMinimumWidth(max(76, b.fontMetrics().horizontalAdvance(text) + 26))
        if icon:
            b.setIcon(action_icon(icon, cat))
            b.setIconSize(QtCore.QSize(20, 20))
        if tip:
            b.setToolTip(tip)
        if slot is not None:
            b.clicked.connect(slot)
        return b

    def _build_ribbon(self):
        ribbon = QtWidgets.QFrame()
        ribbon.setObjectName("Ribbon")
        col = QtWidgets.QVBoxLayout(ribbon)
        col.setContentsMargins(10, 4, 10, 4)
        col.setSpacing(0)
        tabs = QtWidgets.QHBoxLayout()
        tabs.setSpacing(2)
        self.ribbon_tabs_layout = tabs
        self.ribbon_group = QtWidgets.QButtonGroup(self)
        self.ribbon_group.setExclusive(True)
        self.ribbon_tabs = []
        self.ribbon_stack = QtWidgets.QStackedWidget()
        self.ribbon_stack.setFixedHeight(50)
        pv = self.preview
        special = {
            "@add": ("Додати файли", "add_file", "pages", self.add_files_dialog, False, "Додати файли (Ctrl+O)"),
            "@folder": ("Додати теку", "folder", "pages", self.add_folder_dialog, False, ""),
            "@scan": ("Сканувати", "scan", "pages", self.open_scan, False, "Сканувати зі сканера"),
            "@files": ("Усі файли", "merge", "format", None, True, "Вікно зі списком файлів: порядок, вибір кількох, видалення"),
            "@search": ("Пошук", "search", "format", lambda: pv.show_search(), False, "Знайти в документі (Ctrl+F)"),
            "@zoom_out": ("Зменшити", "zoom_out", "format", lambda: pv.btn_out.click(), False, "Зменшити масштаб"),
            "@zoom_in": ("Збільшити", "zoom_in", "format", lambda: pv.btn_in.click(), False, "Збільшити масштаб"),
            "@fit": ("По вікну", "fit", "format", lambda: pv.btn_fit.click(), False, "Показати сторінку цілком"),
            "@100": ("100%", "zoom_in", "format", lambda: pv.btn_100.click(), False, "Справжній розмір"),
            "@prev": ("Попередня", "chevron_left", "pages", lambda: pv.btn_prev.click(), False, "Попередня сторінка"),
            "@next": ("Наступна", "chevron_right", "pages", lambda: pv.btn_next.click(), False, "Наступна сторінка"),
            "@continuous": ("Усі підряд", "view_scroll", "pages", lambda: pv.btn_mode.click(), False,
                            "Перемкнути: одна сторінка чи всі підряд"),
            "@thumbs": ("Мініатюри", "view_thumbs", "pages", lambda: pv.btn_thumbs.click(), False,
                        "Показати або сховати мініатюри сторінок"),
        }
        self.ribbon_special = {}
        self._ribbon_rows = {}
        self._tab_of = {}
        by_id = {a.id: a for a in self.actions}
        index = {a.id: i for i, a in enumerate(self.actions)}
        self.action_group = QtWidgets.QButtonGroup(self)
        self.action_group.setExclusive(True)
        self.action_buttons = {}
        for ti, (tname, groups) in enumerate(self.RIBBON):
            tab = QtWidgets.QPushButton(tname)
            tab.setObjectName("RibbonTab")
            tab.setCheckable(True)
            tab.setFlat(True)
            self.ribbon_group.addButton(tab, ti)
            self.ribbon_tabs.append(tab)
            tabs.addWidget(tab)
            page = QtWidgets.QWidget()
            row = QtWidgets.QHBoxLayout(page)
            row.setContentsMargins(0, 2, 0, 0)
            row.setSpacing(6)
            for gi, (gname, items) in enumerate(groups):
                if gi:
                    sep = QtWidgets.QFrame()
                    sep.setObjectName("RibbonSep")
                    sep.setFrameShape(QtWidgets.QFrame.VLine)
                    row.addWidget(sep)
                box = QtWidgets.QVBoxLayout()
                box.setSpacing(0)
                btns = QtWidgets.QHBoxLayout()
                btns.setSpacing(2)
                for it in items:
                    if it.startswith("@"):
                        text, icon, cat, slot, chk, tip = special[it]
                        b = self._ribbon_button(text, icon, cat, slot, chk, tip)
                        self.ribbon_special[it] = b
                    else:
                        a = by_id[it]
                        cat = GROUP_CATS.get(a.group, "format")
                        self._cat_of[a.id] = cat
                        b = self._ribbon_button(a.title, a.icon, cat, None, True)
                        b.setProperty("action", a.id)
                        i = index[a.id]
                        b.setToolTip(f"{a.title} (Ctrl+{i + 1})" if i < 9 else a.title)
                        self.action_group.addButton(b)
                        self.action_buttons[a.id] = b
                        b.clicked.connect(lambda _=False, act=a: self._select_action(act))
                    btns.addWidget(b)
                box.addLayout(btns)
                cap = QtWidgets.QLabel(gname)
                cap.setObjectName("RibbonCaption")
                cap.setAlignment(QtCore.Qt.AlignHCenter)
                cap.setVisible(False)
                box.addWidget(cap)
                row.addLayout(box)
            row.addStretch(1)
            self._ribbon_rows[ti] = row
            for _g, items in groups:
                for it in items:
                    if not it.startswith("@"):
                        self._tab_of[it] = ti
            self.ribbon_stack.addWidget(page)
        self.ribbon_group.idClicked.connect(self.ribbon_stack.setCurrentIndex)
        self.ribbon_tabs[0].setChecked(True)
        # на вузькому вікні стрічка гортається вбік, а не розтягує вікно
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(self.ribbon_stack)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        scroll.setFixedHeight(64)
        self.ribbon_scroll = scroll
        col.addWidget(scroll)
        return ribbon

    def _build(self):
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # перегляд має існувати до стрічки (її кнопки ним керують)
        self.preview = PagePreview()
        self.preview.setMinimumHeight(300)
        ribbon = self._build_ribbon()
        bar = QtWidgets.QFrame()
        bar.setObjectName("TopBar")
        top = QtWidgets.QHBoxLayout(bar)
        top.setContentsMargins(14, 6, 14, 6)
        self.logo = QtWidgets.QLabel()
        self.logo.setPixmap(create_vector_icon("doc", COLORS["accent"]).pixmap(26, 26))
        top.addWidget(self.logo)
        title = QtWidgets.QLabel("Suviy")
        title.setObjectName("AppTitle")
        top.addWidget(title)
        top.addSpacing(18)
        top.addLayout(self.ribbon_tabs_layout)
        top.addStretch()
        self.btn_theme = QtWidgets.QPushButton("")
        self.btn_theme.setObjectName("BtnSecondary")
        self.btn_theme.clicked.connect(self._toggle_theme)
        top.addWidget(self.btn_theme)
        self._refresh_theme_widgets()
        on_theme_changed(self._refresh_theme_widgets)
        self.btn_settings = QtWidgets.QPushButton("Налаштування")
        self.btn_settings.setObjectName("BtnSecondary")
        self.btn_settings.setToolTip("Налаштування (Ctrl+,)")
        set_icon(self.btn_settings, "settings", DARK_ICON)
        self.btn_settings.clicked.connect(self.settings_requested.emit)
        top.addWidget(self.btn_settings)
        outer.addWidget(bar)

        outer.addWidget(ribbon)

        split = QtWidgets.QSplitter()
        split.setChildrenCollapsible(True)
        split.setHandleWidth(6)
        body = QtWidgets.QVBoxLayout()
        body.setContentsMargins(10, 8, 10, 4)
        body.addWidget(split, 1)
        outer.addLayout(body, 1)
        self._split = split
        self._ribbon_api = _RibbonApi(self._ribbon_rows[self._tab_of["edit"]])

        # --- ліворуч: файли (їх можна сховати кнопкою «Список файлів»)
        files_w = QtWidgets.QWidget()
        files_w.setMinimumWidth(300)
        self._files_w = files_w
        ll = QtWidgets.QVBoxLayout(files_w)
        ll.setContentsMargins(0, 0, 6, 0)
        self.list = _FileList()
        self.list.files_dropped.connect(self.add_paths)
        self._auto_sel = False
        self._viewed = None
        self.list.itemSelectionChanged.connect(self._user_selection_changed)
        ll.addWidget(self.list, 1)
        tools = QtWidgets.QHBoxLayout()
        for text, slot, name, icon, tip in (("", lambda: self._move(-1), "BtnSecondary", "arrow_up", "Вгору"),
                                            ("", lambda: self._move(1), "BtnSecondary", "arrow_down", "Вниз"),
                                            ("", self._remove_selected, "BtnDanger", "trash", "Прибрати вибрані"),
                                            ("", self.model.clear, "BtnDanger", "clear", "Очистити список")):
            b = QtWidgets.QPushButton(text)
            b.setObjectName(name)
            b.setToolTip(tip)
            set_icon(b, icon, DARK_ICON if name == "BtnSecondary" else "#FFFFFF")
            b.clicked.connect(slot)
            tools.addWidget(b)
        ll.addLayout(tools)
        self.summary = QtWidgets.QLabel("")
        self.summary.setObjectName("MutedLabel")
        self.summary.setWordWrap(True)
        ll.addWidget(self.summary)
        # список файлів живе у власному вікні «Усі файли»: перемикання робить вкладки документів над сторінкою
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Усі файли")
        dlg.setModal(False)
        dlg.resize(360, 520)
        QtWidgets.QVBoxLayout(dlg).setContentsMargins(10, 10, 10, 10)
        files_w.setParent(dlg)
        dlg.layout().addWidget(files_w)
        self._files_dlg = dlg
        btn_files = self.ribbon_special["@files"]
        btn_files.setChecked(False)
        btn_files.toggled.connect(dlg.setVisible)
        dlg.finished.connect(lambda *_: btn_files.setChecked(False))


        # --- по центру: перегляд (як в Acrobat Reader - головна частина вікна)
        center = QtWidgets.QWidget()
        cl = QtWidgets.QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(4)
        self.doc_tabs = QtWidgets.QTabBar()
        self.doc_tabs.setObjectName("DocTabs")
        self.doc_tabs.setTabsClosable(True)
        self.doc_tabs.setExpanding(False)
        self.doc_tabs.setUsesScrollButtons(True)
        self.doc_tabs.setElideMode(QtCore.Qt.ElideMiddle)
        self.doc_tabs.setDrawBase(False)
        self.doc_tabs.setVisible(False)
        self.doc_tabs.currentChanged.connect(self._tab_clicked)
        self.doc_tabs.tabCloseRequested.connect(self._tab_closed)
        self.doc_tabs.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.doc_tabs.customContextMenuRequested.connect(self._tab_menu)
        cl.addWidget(self.doc_tabs)
        cl.addWidget(self.preview, 1)
        split.addWidget(center)

        # --- праворуч: параметри вибраної дії; без дії перегляд займає все вікно
        self.actions_box = QtWidgets.QFrame()
        self.actions_box.setObjectName("SidePanel")
        al = QtWidgets.QVBoxLayout(self.actions_box)
        al.setContentsMargins(8, 4, 4, 4)
        head = QtWidgets.QHBoxLayout()
        self.side_title = QtWidgets.QLabel("")
        self.side_title.setObjectName("SideTitle")
        head.addWidget(self.side_title, 1)
        self.btn_close_action = QtWidgets.QPushButton("✕")
        self.btn_close_action.setObjectName("BtnSecondary")
        self.btn_close_action.setFixedWidth(34)
        self.btn_close_action.setToolTip("Закрити панель (повернутися до перегляду)")
        self.btn_close_action.clicked.connect(lambda: self._select_action(None))
        head.addWidget(self.btn_close_action)
        al.addLayout(head)
        self.hint = QtWidgets.QLabel("")
        self.hint.setObjectName("MutedLabel")
        self.hint.setWordWrap(True)
        al.addWidget(self.hint)
        self.options_holder = QtWidgets.QVBoxLayout()
        al.addLayout(self.options_holder)
        outrow = QtWidgets.QHBoxLayout()
        outrow.addWidget(QtWidgets.QLabel("Результат:"))
        self.out_label = QtWidgets.QLabel("")
        self.out_label.setObjectName("MutedLabel")
        self.out_label.setWordWrap(True)
        outrow.addWidget(self.out_label, 1)
        b1 = QtWidgets.QPushButton("Змінити…")
        b1.setObjectName("BtnSecondary")
        set_icon(b1, "folder", DARK_ICON, 16)
        b1.clicked.connect(self._choose_out_dir)
        b2 = QtWidgets.QPushButton("Поруч")
        b2.setToolTip("Зберігати поруч з оригіналом")
        b2.setObjectName("BtnSecondary")
        set_icon(b2, "home", DARK_ICON, 16)
        b2.clicked.connect(lambda: self._set_out_dir(""))
        outrow.addWidget(b1)
        outrow.addWidget(b2)
        al.addLayout(outrow)
        run = QtWidgets.QHBoxLayout()
        self.btn_run = QtWidgets.QPushButton("Виконати")
        self.btn_run.setObjectName("BtnPrimary")
        set_icon(self.btn_run, "play", "#FFFFFF", 20)
        self.btn_run.setMinimumHeight(36)
        self.btn_run.clicked.connect(self.run_action)
        self.btn_cancel = QtWidgets.QPushButton("Скасувати")
        self.btn_cancel.setObjectName("BtnDanger")
        set_icon(self.btn_cancel, "stop", "#FFFFFF", 18)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel.set)
        run.addWidget(self.btn_run, 1)
        run.addWidget(self.btn_cancel)
        al.addLayout(run)
        al.addStretch(1)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setWidget(self.actions_box)
        scroll.setMinimumWidth(330)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.side = scroll
        split.addWidget(scroll)
        scroll.setVisible(False)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        split.setSizes([260, 800, 360])
        split.setCollapsible(1, False)

        # --- рядок стану внизу: повідомлення й прогрес
        sbar = QtWidgets.QFrame()
        sbar.setObjectName("StatusBar")
        sl = QtWidgets.QHBoxLayout(sbar)
        sl.setContentsMargins(14, 3, 14, 3)
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(False)
        sl.addWidget(self.status, 1)
        self.page_info = QtWidgets.QLabel("")
        self.page_info.setObjectName("MutedLabel")
        self.preview.nav_info.connect(self.page_info.setText)
        sl.addWidget(self.page_info)
        self.progress = QtWidgets.QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setMaximumHeight(8)
        self.progress.setFixedWidth(220)
        sl.addWidget(self.progress)
        outer.addWidget(sbar)
        self._set_out_dir(app_settings().value("workspace/out_dir", "") or "", save=False)

    # ----------------------------------------------------------- файли --
    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else super().dragEnterEvent(e)

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            self.add_paths([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])
            e.acceptProposedAction()
        else:
            super().dropEvent(e)

    def add_files_dialog(self):
        start = app_settings().value("last_dir", os.path.expanduser("~"))
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Додати файли", str(start), FILTER)
        if paths:
            app_settings().setValue("last_dir", os.path.dirname(paths[0]))
            self.add_paths(paths)

    def add_folder_dialog(self):
        start = app_settings().value("last_dir", os.path.expanduser("~"))
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Додати теку", str(start))
        if d:
            app_settings().setValue("last_dir", d)
            self.add_paths([os.path.join(r, n) for r, _d, ns in os.walk(d) for n in sorted(ns)])

    def append_files(self, paths):  # сумісність зі «Швидкими діями» хаба (Ctrl+O)
        self.add_paths(paths)

    def add_paths(self, paths, origin="added", note=""):
        added = self.model.add_paths(paths, origin, note)
        if len(added) < len([p for p in paths if os.path.isfile(p)]):
            self.status.setText("Частину файлів пропущено: дублікати або непідтримуваний тип.")
        return added

    def open_scan(self):
        from modules.pdf_scan.scan_widget import ScanWidget
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Сканування")
        dlg.resize(1100, 720)
        lay = QtWidgets.QVBoxLayout(dlg)
        w = ScanWidget(workspace_mode=True)
        lay.addWidget(w)

        def got(path):
            added = self.add_paths([path], origin="scan")
            if added:
                self._select_rows([self.model.files.index(added[0])])
            dlg.accept()
        w.pdf_ready.connect(got)
        dlg.exec_()

    def _refresh_list(self):
        keep = {self.model.files[r].path for r in self._selected_rows() if r < len(self.model.files)}
        self.list.blockSignals(True)
        self.list.clear()
        total = 0
        for wf in self.model.files:
            total += wf.size
            info = [human_size(wf.size)]
            if wf.is_pdf:
                info.insert(0, f"{wf.pages} стор.")
            if wf.origin == "scan":
                info.append("скан")
            elif wf.origin == "result":
                info.append("результат" + (f": {wf.note}" if wf.note else ""))
            if wf.error:
                info.append(wf.error)
            item = QtWidgets.QListWidgetItem(f"{wf.name}\n{' · '.join(info)}")
            item.setToolTip(wf.path)
            th = self._thumbs.get(wf.path)
            if th is None:
                th = _thumb(wf)
                self._thumbs[wf.path] = th or QtGui.QPixmap()
            if th is not None and not th.isNull():
                item.setIcon(QtGui.QIcon(th))
            self.list.addItem(item)
            if wf.path in keep:
                item.setSelected(True)
        self.list.blockSignals(False)
        n = len(self.model.files)
        # єдиний файл вибирається сам (його одразу видно); коли файлів побільшає, самовибір знімається,
        # щоб «Об'єднати» тощо діяли на всі файли, як і раніше
        if n == 1 and not self._selected_rows():
            self.list.item(0).setSelected(True)
            self._auto_sel = True
        elif n != 1 and self._auto_sel:
            self.list.clearSelection()
            self._auto_sel = False
        self.summary.setText(f"Файлів: {n} · {human_size(total)}" if n else
                             "Перетягніть файли сюди, додайте кнопкою або скануйте.")
        self._rebuild_tabs()
        self._selection_changed()

    def _rebuild_tabs(self):
        t = self.doc_tabs
        t.blockSignals(True)
        while t.count():
            t.removeTab(0)
        for wf in self.model.files:
            i = t.addTab(wf.name)
            t.setTabToolTip(i, wf.path)
        t.blockSignals(False)
        t.setVisible(t.count() > 0)

    def _sync_tab(self):
        files = self.model.files
        rows = self._selected_rows()
        viewed = next((k for k, f in enumerate(files) if f.path == self._viewed), 0)
        i = rows[-1] if rows else (viewed if files else -1)
        if 0 <= i < self.doc_tabs.count() and self.doc_tabs.currentIndex() != i:
            self.doc_tabs.blockSignals(True)
            self.doc_tabs.setCurrentIndex(i)
            self.doc_tabs.blockSignals(False)

    def _tab_clicked(self, i):
        if not 0 <= i < len(self.model.files):
            return
        if self._selected_rows():
            self._select_rows([i])
        else:                      # нічого не вибрано (дії діють на всі файли): вкладка лише змінює, що видно
            self._viewed = self.model.files[i].path
            self._selection_changed()

    def _tab_menu(self, pos):
        i = self.doc_tabs.tabAt(pos)
        if i < 0:
            return
        m = QtWidgets.QMenu(self)
        a_close = m.addAction("Закрити")
        a_others = m.addAction("Закрити інші")
        a_others.setEnabled(self.doc_tabs.count() > 1)
        m.addSeparator()
        a_all = m.addAction("Усі файли…")
        ch = m.exec_(self.doc_tabs.mapToGlobal(pos))
        if ch is a_close:
            self._tab_closed(i)
        elif ch is a_others:
            self.model.remove([r for r in range(len(self.model.files)) if r != i])
        elif ch is a_all:
            self.ribbon_special["@files"].setChecked(True)

    def _tab_closed(self, i):
        if 0 <= i < len(self.model.files):
            self.model.remove([i])

    def _selected_rows(self):
        return sorted(self.list.row(i) for i in self.list.selectedItems())

    def _select_rows(self, rows):
        """Замінює виділення одним кроком (без проміжного порожнього стану)."""
        self.list.blockSignals(True)
        try:
            self.list.clearSelection()
            for r in rows:
                if 0 <= r < self.list.count():
                    self.list.item(r).setSelected(True)
        finally:
            self.list.blockSignals(False)
        self._selection_changed()

    def _target_files(self):
        """Вибрані файли, а якщо нічого не вибрано - усі."""
        rows = self._selected_rows()
        return [self.model.files[r] for r in rows] if rows else list(self.model.files)

    def _user_selection_changed(self):
        self._auto_sel = False
        self._selection_changed()

    def _selection_changed(self):
        rows = self._selected_rows()
        files = self.model.files
        if rows:
            self._viewed = None
        viewed = next((f for f in files if f.path == self._viewed), None)
        self.preview.show_file(files[rows[-1]] if rows else (viewed or (files[0] if files else None)))
        self._sync_tab()
        self._update_actions()

    def _move(self, delta):
        rows = self.model.move(self._selected_rows(), delta)
        self._select_rows(rows)

    def _remove_selected(self):
        self.model.remove(self._selected_rows())

    # ------------------------------------------------------------ дії --
    def _update_actions(self):
        files = self._target_files()
        for a in self.actions:
            b = self.action_buttons[a.id]
            reason = a.accepts(files)
            b.setEnabled(reason is None and not self._running)
            b.setToolTip(a.hint if reason is None else reason)
        cur = self.current
        # під час виконання кнопки вимкнені - це не привід скидати вибрану дію
        if cur is not None and not self._running and not self._hold and cur.accepts(files) is not None:
            self._select_action(None)
            cur = None
        if cur is not None and hasattr(cur, "refresh"):
            cur.refresh(files)
        self.btn_run.setEnabled(self.current is not None and not self._running)

    def _select_action(self, action):
        if action is not None and action is self.current:
            # повторний клік по вже вибраній дії нічого не скидає (і не знімає позначку)
            self.action_buttons[action.id].setChecked(True)
            return
        while self.options_holder.count():
            w = self.options_holder.takeAt(0).widget()
            if w:
                w.deleteLater()
        if self.current is not None:
            self.current.detach_preview(self.preview)
            self._ribbon_api.clear()
            self.current.ribbon = None
        self.current = action
        if action is not None:
            action.attach_preview(self.preview)
        if action is None:
            for b in self.action_buttons.values():
                b.setChecked(False) if b.isChecked() else None
            self.action_group.setExclusive(False)
            for b in self.action_buttons.values():
                b.setChecked(False)
            self.action_group.setExclusive(True)
            self.hint.setText("")
            self.side_title.setText("")
        else:
            self.hint.setText(action.hint)
            self.hint.setVisible(action.id != "edit")      # довга підказка редактора - у підказці заголовка
            self.side_title.setText(action.title)
            self.side_title.setToolTip(action.hint)
            if action.id == "edit":
                action.ribbon = self._ribbon_api
            tab = self._tab_of.get(action.id)
            if tab is not None:                      # вибір дії гарячою клавішею показує її вкладку
                self.ribbon_tabs[tab].setChecked(True)
                self.ribbon_stack.setCurrentIndex(tab)
            w = action.build_options(self)
            if w is not None:
                self.options_holder.addWidget(w)
            if hasattr(action, "refresh"):
                action.refresh(self._target_files())
        self.btn_run.setEnabled(action is not None and not self._running)
        self._show_side(action is not None)
        QtCore.QTimer.singleShot(0, self._fit_side_width)

    def _fit_side_width(self):
        """Права панель не менша за свій вміст: нічого не обрізається по краю."""
        need = self.actions_box.minimumSizeHint().width() + 6
        self.side.setMinimumWidth(max(330, need))
        if self.side.isVisible() and self.side.width() < need:
            sizes = self._split.sizes()
            self._split.setSizes([sizes[0], max(sizes[1] - (need - sizes[2]), 300), need])

    def _open_dialog(self):
        if getattr(self, "_dlg", None) is not None:
            return
        dlg = _ActionDialog(self)
        dlg.setWindowTitle(self.current.title)
        self.side.takeWidget()
        self.actions_box.setParent(dlg)
        dlg.layout().addWidget(self.actions_box)
        self.actions_box.show()
        dlg.finished.connect(self._dialog_closed)
        self._dlg = dlg
        dlg.show()
        dlg.raise_()

    def _close_dialog(self, notify=True):
        dlg = getattr(self, "_dlg", None)
        if dlg is None:
            return
        self._dlg = None
        try:
            dlg.finished.disconnect(self._dialog_closed)
        except TypeError:
            pass
        dlg.layout().removeWidget(self.actions_box)
        self.actions_box.setParent(None)
        self.side.setWidget(self.actions_box)
        dlg.hide()
        dlg.deleteLater()

    def _dialog_closed(self, *_):
        """Користувач закрив вікно хрестиком/Esc: дія знімається."""
        self._close_dialog()
        if self.current is not None and getattr(self.current, "in_dialog", False):
            self.action_group.setExclusive(False)
            self.action_buttons[self.current.id].setChecked(False)
            self.action_group.setExclusive(True)
            self._select_action(None)

    def _show_side(self, on):
        """Права панель параметрів з'являється лише коли вибрано дію; інакше перегляд займає все вікно."""
        if on and getattr(self.current, "in_dialog", False):
            self.side.setVisible(False)
            self._open_dialog()
            return
        self._close_dialog()
        if on and not self.side.isVisible():
            self.side.setVisible(True)
            sizes = self._split.sizes()
            if sizes[2] < 330:
                total = sum(sizes)
                self._split.setSizes([sizes[0], max(total - sizes[0] - 360, 400), 360])
        elif not on:
            self.side.setVisible(False)

    def select_action_index(self, index):
        """Вибір дії за номером (швидкі клавіші Ctrl+1…8)."""
        if 0 <= index < len(self.actions):
            action = self.actions[index]
            if self.action_buttons[action.id].isEnabled():
                self.action_buttons[action.id].setChecked(True)
                self._select_action(action)

    def _set_out_dir(self, path, save=True):
        self.out_dir = path
        self.out_label.setText(path or "поруч з оригіналом (нові файли з суфіксом)")
        if save:
            app_settings().setValue("workspace/out_dir", path)

    def _choose_out_dir(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Куди зберігати результати", self.out_dir or os.path.expanduser("~"))
        if d:
            self._set_out_dir(d)

    def run_action(self):
        if self._running or self.current is None:
            return
        files = self._target_files()
        reason = self.current.accepts(files)
        if reason:
            QtWidgets.QMessageBox.warning(self, "Дія недоступна", reason)
            return
        try:
            options = self.current.options()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Параметри", str(e))
            return
        if not self.current.prepare(self, options):
            return
        ctx = actions_mod.RunContext(
            files=files, options=options, out_dir=self.out_dir,
            log=self._bridge.log.emit, progress=self._bridge.progress.emit, cancel=self._cancel)
        action = self.current
        self._cancel.clear()
        self._running = True
        self._action_name = action.title
        self.status.setText("")
        self.progress.setRange(0, 0)
        self.btn_run.setVisible(False)
        self.btn_cancel.setVisible(True)
        self.actions_box.setEnabled(True)
        for b in self.action_buttons.values():
            b.setEnabled(False)

        def work():
            try:
                outs = action.run(ctx)
                self._bridge.done.emit(outs or [], "")
            except Exception as e:
                logger.exception("Дія %s", action.id)
                self._bridge.done.emit([], str(e))
        threading.Thread(target=work, daemon=True, name=f"action-{action.id}").start()

    def _on_log(self, msg):
        self.status.setText((self.status.text() + "\n" + msg).strip())

    def _on_progress(self, i, n):
        self.progress.setRange(0, max(n, 1))
        self.progress.setValue(i)

    def _on_done(self, outs, error):
        self._running = False
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.btn_run.setVisible(True)
        self.btn_cancel.setVisible(False)
        if error:
            QtWidgets.QMessageBox.warning(self, self._action_name, error)
            self._on_log(f"[ПОМИЛКА] {error}")
        # поки список перебудовується й виділення тимчасово порожнє, вибрану дію не скидаємо
        self._hold = True
        try:
            added = self.add_paths(outs, origin="result", note=self._action_name.lower()) if outs else []
            if added:
                self._select_rows([self.model.files.index(f) for f in added if f in self.model.files])
                self._on_log(f"Готово: нових файлів {len(added)} — вони вибрані в списку.")
            elif not error:
                self._on_log("Готово (нових файлів немає).")
        finally:
            self._hold = False
        if not error and getattr(self, "_dlg", None) is not None:
            self._select_action(None)              # вікно параметрів зробило своє
        self._update_actions()

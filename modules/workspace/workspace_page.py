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
        self._build()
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
    def _build(self):
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        bar = QtWidgets.QFrame()
        bar.setObjectName("TopBar")
        top = QtWidgets.QHBoxLayout(bar)
        top.setContentsMargins(14, 8, 14, 8)
        self.logo = QtWidgets.QLabel()
        self.logo.setPixmap(create_vector_icon("doc", COLORS["accent"]).pixmap(30, 30))
        top.addWidget(self.logo)
        title = QtWidgets.QLabel("Suviy")
        title.setObjectName("AppTitle")
        top.addWidget(title)
        tagline = QtWidgets.QLabel("  обʼєднання, розділення, OCR, переклад, редагування")
        tagline.setObjectName("AppTagline")
        top.addWidget(tagline)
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
        split = QtWidgets.QSplitter()
        split.setChildrenCollapsible(False)
        body = QtWidgets.QVBoxLayout()
        body.setContentsMargins(16, 10, 16, 14)
        body.addWidget(split, 1)
        outer.addLayout(body, 1)

        # --- ліва панель: файли
        left = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        left.setChildrenCollapsible(False)
        left.setMinimumWidth(540)
        files_w = QtWidgets.QWidget()
        files_w.setMinimumHeight(300)
        self._files_w = files_w
        self._saved_split = None
        ll = QtWidgets.QVBoxLayout(files_w)
        ll.setContentsMargins(0, 0, 8, 0)
        row = QtWidgets.QHBoxLayout()
        for text, slot, name, icon in (("Додати файли…", self.add_files_dialog, "BtnPrimary", "add_file"),
                                       ("Додати теку…", self.add_folder_dialog, "BtnSecondary", "folder"),
                                       ("Сканувати…", self.open_scan, "BtnSecondary", "scan")):
            b = QtWidgets.QPushButton(text)
            b.setObjectName(name)
            set_icon(b, icon, "#FFFFFF" if name == "BtnPrimary" else DARK_ICON)
            b.clicked.connect(slot)
            row.addWidget(b)
        ll.addLayout(row)
        self.list = _FileList()
        self.list.files_dropped.connect(self.add_paths)
        self.list.itemSelectionChanged.connect(self._selection_changed)
        self.list.setMinimumHeight(170)       # щонайменше ~5 файлів видно без прокрутки
        ll.addWidget(self.list, 1)
        tools = QtWidgets.QHBoxLayout()
        for text, slot, name, icon, tip in (("", lambda: self._move(-1), "BtnSecondary", "arrow_up", "Вгору"),
                                            ("", lambda: self._move(1), "BtnSecondary", "arrow_down", "Вниз"),
                                            ("Прибрати", self._remove_selected, "BtnDanger", "trash", "Прибрати вибрані"),
                                            ("Очистити", self.model.clear, "BtnDanger", "clear", "Очистити список")):
            b = QtWidgets.QPushButton(text)
            b.setObjectName(name)
            b.setToolTip(tip)
            set_icon(b, icon, DARK_ICON if name == "BtnSecondary" else "#FFFFFF")
            b.clicked.connect(slot)
            tools.addWidget(b)
        ll.addLayout(tools)
        self.summary = QtWidgets.QLabel("")
        self.summary.setObjectName("MutedLabel")
        ll.addWidget(self.summary)
        left.addWidget(files_w)
        split.addWidget(left)

        # --- права панель: великий перегляд зверху, дії знизу (розмір змінюється тягнучи)
        self.preview = PagePreview()
        self.preview.setMinimumHeight(300)

        self.actions_box = QtWidgets.QGroupBox("Дія")
        al = QtWidgets.QVBoxLayout(self.actions_box)
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self.action_group = QtWidgets.QButtonGroup(self)
        self.action_group.setExclusive(True)
        self.action_buttons = {}
        cols = 3
        row_i = 0
        groups = []
        for a in self.actions:
            if not groups or groups[-1][0] != a.group:
                groups.append((a.group, []))
            groups[-1][1].append(a)
        index = {a.id: i for i, a in enumerate(self.actions)}
        for gname, acts in groups:
            cat = GROUP_CATS.get(gname, "format")
            cap = QtWidgets.QLabel(gname.upper())
            cap.setObjectName("GroupCaption")
            cap.setProperty("cat", cat)
            grid.addWidget(cap, row_i, 0, 1, cols)
            row_i += 1
            for k, a in enumerate(acts):
                b = QtWidgets.QPushButton(a.title)
                b.setCheckable(True)
                b.setObjectName("ActionBtn")
                b.setProperty("cat", cat)
                self._cat_of[a.id] = cat
                if a.icon:
                    b.setIcon(action_icon(a.icon, cat))
                    b.setIconSize(QtCore.QSize(22, 22))
                b.setMinimumHeight(38)
                b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
                i = index[a.id]
                if i < 9:
                    b.setToolTip(f"{a.title} (Ctrl+{i + 1})")
                elif a.id == "print":
                    b.setToolTip(f"{a.title} (Ctrl+P)")
                self.action_group.addButton(b)
                self.action_buttons[a.id] = b
                b.clicked.connect(lambda _=False, act=a: self._select_action(act))
                grid.addWidget(b, row_i, k % cols)
            row_i += 1
        for c in range(cols):
            grid.setColumnStretch(c, 1)
        al.addLayout(grid)
        self.hint = QtWidgets.QLabel("")
        self.hint.setObjectName("MutedLabel")
        self.hint.setWordWrap(True)
        al.addWidget(self.hint)
        self.options_holder = QtWidgets.QVBoxLayout()
        al.addLayout(self.options_holder)
        # куди зберігати
        outrow = QtWidgets.QHBoxLayout()
        outrow.addWidget(QtWidgets.QLabel("Результат:"))
        self.out_label = QtWidgets.QLabel("")
        self.out_label.setObjectName("MutedLabel")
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
        self.progress = QtWidgets.QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setMaximumHeight(8)
        al.addWidget(self.progress)
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        al.addWidget(self.status)
        # нижня панель прокручується, щоб перегляд завжди лишався великим
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setWidget(self.actions_box)
        scroll.setMinimumHeight(200)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        left.addWidget(scroll)
        left.setStretchFactor(0, 3)
        left.setStretchFactor(1, 2)
        left.setSizes([420, 400])
        self._left_split = left
        state = app_settings().value("workspace/left_split")
        if state:
            try:
                left.restoreState(state)
            except TypeError:
                pass
        left.splitterMoved.connect(lambda *_: app_settings().setValue(
            "workspace/left_split", left.saveState()))
        split.addWidget(self.preview)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([600, 800])
        self._set_out_dir(app_settings().value("workspace/out_dir", "") or "", save=False)

    # ----------------------------------------------------------- файли --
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
        self.summary.setText(f"Файлів: {n} · {human_size(total)}" if n else
                             "Перетягніть файли сюди, додайте кнопкою або скануйте.")
        self._selection_changed()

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

    def _selection_changed(self):
        rows = self._selected_rows()
        self.preview.show_file(self.model.files[rows[-1]] if rows else None)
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
        self.current = action
        self._compact_files(bool(action is not None and getattr(action, "compact_files", False)))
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
        else:
            self.hint.setText(action.hint)
            w = action.build_options(self)
            if w is not None:
                self.options_holder.addWidget(w)
            if hasattr(action, "refresh"):
                action.refresh(self._target_files())
        self.btn_run.setEnabled(action is not None and not self._running)

    def _compact_files(self, on):
        """Дії з великою панеллю (редактор) стискають список файлів, щоб було видно всі елементи керування."""
        left = self._left_split
        if on and self._saved_split is None:
            self._saved_split = left.sizes()
            self._files_w.setMinimumHeight(150)
            total = sum(left.sizes())
            left.setSizes([150, max(total - 150, 200)])
        elif not on and self._saved_split is not None:
            self._files_w.setMinimumHeight(300)
            left.setSizes(self._saved_split)
            self._saved_split = None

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
        self._update_actions()

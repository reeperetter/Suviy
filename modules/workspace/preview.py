"""Попередній перегляд вибраного файлу (PDF - посторінково, зображення)."""
import pymupdf
from PyQt5 import QtCore, QtGui, QtWidgets

from modules.workspace.files import KIND_IMAGE


class PagePreview(QtWidgets.QWidget):
    page_changed = QtCore.pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.wf = None
        self.page = 0
        self._doc = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = QtWidgets.QLabel("Виберіть файл у списку,\nщоб побачити його сторінки.")
        self.view.setAlignment(QtCore.Qt.AlignCenter)
        self.view.setObjectName("MutedLabel")
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.view)
        lay.addWidget(self.scroll, 1)
        nav = QtWidgets.QHBoxLayout()
        self.btn_prev = QtWidgets.QPushButton("◀")
        self.btn_next = QtWidgets.QPushButton("▶")
        for b in (self.btn_prev, self.btn_next):
            b.setObjectName("BtnSecondary")
            b.setFixedWidth(44)
        self.label = QtWidgets.QLabel("")
        self.label.setAlignment(QtCore.Qt.AlignCenter)
        self.btn_prev.clicked.connect(lambda: self.goto(self.page - 1))
        self.btn_next.clicked.connect(lambda: self.goto(self.page + 1))
        nav.addStretch()
        nav.addWidget(self.btn_prev)
        nav.addWidget(self.label)
        nav.addWidget(self.btn_next)
        nav.addStretch()
        lay.addLayout(nav)
        self._update_nav()

    def _close_doc(self):
        if self._doc is not None:
            self._doc.close()
            self._doc = None

    def show_file(self, wf):
        if wf is not None and self.wf is not None and wf.path == self.wf.path and self.wf.pages == wf.pages:
            self.wf = wf
            return
        self._close_doc()
        self.wf, self.page = wf, 0
        if wf is not None and wf.is_pdf and not wf.error:
            try:
                self._doc = pymupdf.open(wf.path)
            except Exception:
                self._doc = None
        self._render()

    def goto(self, n):
        count = self._page_count()
        if count and 0 <= n < count:
            self.page = n
            self._render()
            self.page_changed.emit(n)

    def _page_count(self):
        if self._doc is not None:
            return len(self._doc)
        return 1 if self.wf is not None and self.wf.kind == KIND_IMAGE else 0

    def _update_nav(self):
        n = self._page_count()
        self.label.setText(f"Стор. {self.page + 1} / {n}" if n else "")
        self.btn_prev.setEnabled(n > 1 and self.page > 0)
        self.btn_next.setEnabled(n > 1 and self.page < n - 1)

    def _render(self):
        self._update_nav()
        wf = self.wf
        if wf is None:
            self.view.setPixmap(QtGui.QPixmap())
            self.view.setText("Виберіть файл у списку,\nщоб побачити його сторінки.")
            return
        box = self.scroll.viewport().size()
        w, h = max(box.width() - 12, 200), max(box.height() - 12, 200)
        pix = None
        if self._doc is not None:
            page = self._doc[self.page]
            zoom = min(w / page.rect.width, h / page.rect.height)
            zoom = max(0.2, min(zoom, 3.0))
            p = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            img = QtGui.QImage(p.samples, p.width, p.height, p.stride, QtGui.QImage.Format_RGB888)
            pix = QtGui.QPixmap.fromImage(img.copy())
        elif wf.kind == KIND_IMAGE:
            src = QtGui.QPixmap(wf.path)
            if not src.isNull():
                pix = src.scaled(w, h, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        if pix is None:
            self.view.setPixmap(QtGui.QPixmap())
            self.view.setText(wf.error or "Для цього типу файлів попередній\nперегляд недоступний.")
        else:
            self.view.setPixmap(pix)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.wf is not None:
            self._render()

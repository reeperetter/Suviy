"""Попередній перегляд вибраного файлу (PDF - посторінково, зображення)."""
import pymupdf
from PyQt5 import QtCore, QtGui, QtWidgets

from modules.workspace.files import KIND_IMAGE


class _PageLabel(QtWidgets.QLabel):
    """Показує сторінку; у режимі обрізки дозволяє малювати/рухати/змінювати
    рамку. Рамка зберігається в частках розміру сторінки (0..1)."""
    frame_changed = QtCore.pyqtSignal(object)
    HANDLE = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.crop_enabled = False
        self.frame = None        # QRectF у частках
        self._drag = None        # (режим, початкова точка, початкова рамка)

    def set_crop_enabled(self, on):
        self.crop_enabled = on
        self.setCursor(QtCore.Qt.CrossCursor if on else QtCore.Qt.ArrowCursor)
        self.update()

    def set_frame(self, frame, emit=True):
        self.frame = frame
        self.update()
        if emit:
            self.frame_changed.emit(self.frame_tuple())

    def frame_tuple(self):
        f = self.frame
        return None if f is None else (f.left(), f.top(), f.right(), f.bottom())

    def _pix_rect(self):
        pm = self.pixmap()
        if pm is None or pm.isNull():
            return QtCore.QRectF()
        return QtCore.QRectF((self.width() - pm.width()) / 2, (self.height() - pm.height()) / 2,
                             pm.width(), pm.height())

    def _to_px(self, f):
        pr = self._pix_rect()
        return QtCore.QRectF(pr.x() + f.left() * pr.width(), pr.y() + f.top() * pr.height(),
                             f.width() * pr.width(), f.height() * pr.height())

    def _to_frac(self, pos):
        pr = self._pix_rect()
        x = min(max((pos.x() - pr.x()) / pr.width(), 0.0), 1.0)
        y = min(max((pos.y() - pr.y()) / pr.height(), 0.0), 1.0)
        return QtCore.QPointF(x, y)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not (self.crop_enabled and self.frame is not None):
            return
        p = QtGui.QPainter(self)
        fr = self._to_px(self.frame)
        shade = QtGui.QPainterPath()
        shade.addRect(self._pix_rect())
        hole = QtGui.QPainterPath()
        hole.addRect(fr)
        p.fillPath(shade.subtracted(hole), QtGui.QColor(0, 0, 0, 120))
        p.setPen(QtGui.QPen(QtGui.QColor("#d2691e"), 2))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(fr)
        p.setBrush(QtGui.QColor("#d2691e"))
        h = self.HANDLE
        for pt in (fr.topLeft(), fr.topRight(), fr.bottomLeft(), fr.bottomRight()):
            p.drawRect(QtCore.QRectF(pt.x() - h / 2, pt.y() - h / 2, h, h))

    def _hit(self, pos):
        """Який край/кут рамки під курсором: рядок з 'l','r','t','b' або 'move'."""
        if self.frame is None:
            return None
        fr, h = self._to_px(self.frame), self.HANDLE
        mode = ""
        if abs(pos.x() - fr.left()) <= h:
            mode += "l"
        elif abs(pos.x() - fr.right()) <= h:
            mode += "r"
        if abs(pos.y() - fr.top()) <= h:
            mode += "t"
        elif abs(pos.y() - fr.bottom()) <= h:
            mode += "b"
        if mode and fr.adjusted(-h, -h, h, h).contains(pos):
            return mode
        return "move" if fr.contains(pos) else None

    def mousePressEvent(self, e):
        if not self.crop_enabled or e.button() != QtCore.Qt.LeftButton or self._pix_rect().isEmpty():
            return super().mousePressEvent(e)
        pos = QtCore.QPointF(e.pos())
        mode = self._hit(pos)
        if mode is None:
            start = self._to_frac(pos)
            self._drag = ("new", start, QtCore.QRectF(start, start))
            self.frame = QtCore.QRectF(start, start)
        else:
            self._drag = (mode, self._to_frac(pos), QtCore.QRectF(self.frame))

    def mouseMoveEvent(self, e):
        if not self.crop_enabled:
            return super().mouseMoveEvent(e)
        pos = QtCore.QPointF(e.pos())
        if self._drag is None:
            mode = self._hit(pos)
            self.setCursor({"move": QtCore.Qt.SizeAllCursor, "lt": QtCore.Qt.SizeFDiagCursor,
                            "rb": QtCore.Qt.SizeFDiagCursor, "rt": QtCore.Qt.SizeBDiagCursor,
                            "lb": QtCore.Qt.SizeBDiagCursor, "l": QtCore.Qt.SizeHorCursor,
                            "r": QtCore.Qt.SizeHorCursor, "t": QtCore.Qt.SizeVerCursor,
                            "b": QtCore.Qt.SizeVerCursor}.get(mode or "", QtCore.Qt.CrossCursor))
            return
        mode, start, orig = self._drag
        cur = self._to_frac(pos)
        if mode == "new":
            self.frame = QtCore.QRectF(start, cur).normalized()
        elif mode == "move":
            dx, dy = cur.x() - start.x(), cur.y() - start.y()
            dx = min(max(dx, -orig.left()), 1 - orig.right())
            dy = min(max(dy, -orig.top()), 1 - orig.bottom())
            self.frame = orig.translated(dx, dy)
        else:
            r = QtCore.QRectF(orig)
            if "l" in mode:
                r.setLeft(cur.x())
            if "r" in mode:
                r.setRight(cur.x())
            if "t" in mode:
                r.setTop(cur.y())
            if "b" in mode:
                r.setBottom(cur.y())
            self.frame = r.normalized()
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag is None:
            return super().mouseReleaseEvent(e)
        self._drag = None
        f = self.frame
        if f is not None and (f.width() < 0.02 or f.height() < 0.02):
            self.frame = None  # випадковий клік без рамки
        self.update()
        self.frame_changed.emit(self.frame_tuple())


class PagePreview(QtWidgets.QWidget):
    page_changed = QtCore.pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.wf = None
        self.page = 0
        self._doc = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.rotation = 0
        self.view = _PageLabel("Виберіть файл у списку,\nщоб побачити його сторінки.")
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

    # --- інструменти поверх перегляду -----------------------------------
    def set_rotation(self, degrees):
        """Показати сторінку повернутою (попередній перегляд дії «Повернути»)."""
        self.rotation = degrees % 360
        self._render()

    def set_crop_mode(self, on):
        self.view.set_crop_enabled(on)
        if not on:
            self.view.set_frame(None, emit=False)

    def crop_frame(self):
        return self.view.frame_tuple()

    def clear_crop(self):
        self.view.set_frame(None)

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
        w, h = max(box.width() - 16, 200), max(box.height() - 16, 200)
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
        if pix is not None and self.rotation:
            pix = pix.transformed(QtGui.QTransform().rotate(self.rotation), QtCore.Qt.SmoothTransformation)
        if pix is None:
            self.view.setPixmap(QtGui.QPixmap())
            self.view.setText(wf.error or "Для цього типу файлів попередній\nперегляд недоступний.")
        else:
            self.view.setPixmap(pix)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_render()

    def showEvent(self, event):
        super().showEvent(event)
        self._schedule_render()

    def _schedule_render(self):
        """Розмір області перегляду остаточно відомий лише після розкладки."""
        if self.wf is not None:
            QtCore.QTimer.singleShot(0, self._render)

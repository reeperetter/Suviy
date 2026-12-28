"""Попередній перегляд вибраного файлу (PDF - посторінково, зображення)."""
import atexit
import os
import time
import shutil
import tempfile
import threading

import pymupdf
from PyQt5 import QtCore, QtGui, QtWidgets

from modules.common.crashlog import logger
from modules.workspace import ops
from modules.workspace.files import KIND_IMAGE, KIND_OFFICE, KIND_TEXT
from ui_icons import set_icon


class _ConvertBridge(QtCore.QObject):
    done = QtCore.pyqtSignal(object, str, str)   # ключ кешу, шлях PDF або "", помилка


def convert_for_preview(path, out_pdf):
    """Тимчасова PDF-копія документа для показу (Word/Excel/PowerPoint/текст)."""
    from modules.pdf_convert import converters as cv
    if os.path.splitext(path)[1].lower() in (".txt", ".md"):
        cv.txt_to_pdf(path, out_pdf)
    else:
        cv.office_to_pdf(path, out_pdf, fit="width")


class _InlineEdit(QtWidgets.QPlainTextEdit):
    """Редактор тексту прямо на сторінці: Ctrl+Enter - застосувати, Esc - закрити."""
    committed = QtCore.pyqtSignal()
    cancelled = QtCore.pyqtSignal()

    def event(self, e):
        if e.type() == QtCore.QEvent.ShortcutOverride:      # клавіші належать редактору, а не гарячим клавішам дії
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        if e.key() == QtCore.Qt.Key_Escape:
            self.cancelled.emit()
            return e.accept()
        if e.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and e.modifiers() & QtCore.Qt.ControlModifier:
            self.committed.emit()
            return e.accept()
        super().keyPressEvent(e)


class _PageLabel(QtWidgets.QLabel):
    """Показує сторінку; у режимі обрізки дозволяє малювати/рухати/змінювати
    рамку. Рамка зберігається в частках розміру сторінки (0..1)."""
    frame_changed = QtCore.pyqtSignal(object)
    panned = QtCore.pyqtSignal(int, int)        # зсув у пікселях (dx, dy)
    double_clicked = QtCore.pyqtSignal()
    region_clicked = QtCore.pyqtSignal(int)     # індекс вибраної текстової області або -1
    object_activated = QtCore.pyqtSignal(int)   # подвійний клік на об'єкті-правці
    inline_committed = QtCore.pyqtSignal()
    inline_cancelled = QtCore.pyqtSignal()
    object_clicked = QtCore.pyqtSignal(int)     # індекс вибраного об'єкта (правки)
    object_changed = QtCore.pyqtSignal(int, object)   # індекс, нова рамка (частки сторінки: l, t, r, b)
    place_clicked = QtCore.pyqtSignal(float, float)   # клік у режимі розміщення (частки сторінки)
    shape_drawn = QtCore.pyqtSignal(str, object)      # інструмент, список точок (частки сторінки)
    text_selecting = QtCore.pyqtSignal(object, object)  # початок і поточна точка виділення (частки сторінки)
    selection_cleared = QtCore.pyqtSignal()
    context_requested = QtCore.pyqtSignal(object)       # глобальна позиція для контекстного меню
    copy_requested = QtCore.pyqtSignal()
    context_action = QtCore.pyqtSignal(str)             # дія з плаваючої панелі вибраного об'єкта
    HANDLE = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.crop_enabled = False
        self.frame = None        # QRectF у частках
        self._drag = None        # (режим, початкова точка, початкова рамка)
        self._pan_last = None    # глобальна позиція під час пересування
        self.pick_enabled = False
        self.regions = []        # список QRectF у частках сторінки
        self.region_sel = -1
        self._hover = -1
        self._press_pos = None
        self._moved = 0
        self.objects = []        # QRectF у частках: об'єкти-правки, які можна рухати/змінювати
        self.obj_sel = -1
        self._obj_drag = None    # (режим, початкова точка, початкова рамка, індекс)
        self.obj_live = None     # рамка об'єкта під час перетягування
        self.place_enabled = False
        self.draw_tool = None            # pen|marker|line|arrow|rect|ellipse або None
        self.draw_style = (QtGui.QColor("#e00000"), 2.0, None, 1.0)   # колір, товщина (pt), заливка, прозорість
        self.px_per_pt = 1.0
        self._drawing = None             # [(x, y) у частках] під час малювання
        self.found = []                  # QRectF у частках: знайдені фрагменти тексту (пошук)
        self.found_cur = -1
        self.outlines = []               # чи малювати пунктирну рамку об'єкта
        self._ctx_caps = []              # які кнопки показує панель біля вибраного об'єкта
        self._ctx_bar = None
        self.sel_rects = []              # QRectF у частках: виділений текст
        self._sel_start = None           # точка початку виділення (частки сторінки)
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)

    def set_crop_enabled(self, on):
        self.crop_enabled = on
        self.setCursor(QtCore.Qt.CrossCursor if on else QtCore.Qt.IBeamCursor)
        self.update()

    def set_pick(self, on):
        self.pick_enabled = on
        if not on:
            self.regions, self.region_sel, self._hover = [], -1, -1
        self.update()

    def set_objects(self, objects, selected=-1, outlines=None):
        self.objects, self.obj_sel, self.obj_live, self._obj_drag = list(objects), selected, None, None
        self.outlines = list(outlines) if outlines is not None else [True] * len(self.objects)
        self.update()
        self._place_context()

    def set_found(self, rects, current=-1):
        self.found, self.found_cur = list(rects), current
        self.update()

    def _paint_found(self):
        p = QtGui.QPainter(self)
        for i, f in enumerate(self.found):
            r = self._to_px(f).adjusted(-1, -1, 1, 1)
            cur = i == self.found_cur
            p.setPen(QtGui.QPen(QtGui.QColor(230, 120, 0), 2) if cur else QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(255, 140, 0, 120) if cur else QtGui.QColor(255, 225, 0, 110))
            p.drawRect(r)

    CTX_LABELS = {"color": "Колір", "thinner": "−", "thicker": "+", "duplicate": "Дублювати", "delete": "Видалити"}
    CTX_TIPS = {"color": "Колір лінії", "thinner": "Тонше", "thicker": "Товщі",
                "duplicate": "Дублювати (Ctrl+D)", "delete": "Видалити (Delete)"}

    def set_context(self, caps):
        """Показує невелику панель над вибраним об'єктом із зазначеними діями (порожній список - сховати)."""
        self._ctx_caps = list(caps)
        self._place_context()

    def _build_context(self):
        bar = QtWidgets.QFrame(self)
        bar.setObjectName("ContextBar")
        bar.setStyleSheet("QFrame#ContextBar { background: #FFFFFF; border: 1px solid #B0652A; border-radius: 4px; }"
                          "QToolButton { color: #2C2621; background: transparent; padding: 2px 8px; border: none; }"
                          "QToolButton:hover { background: #F2E3D6; }")
        lay = QtWidgets.QHBoxLayout(bar)
        lay.setContentsMargins(3, 2, 3, 2)
        lay.setSpacing(2)
        bar.btns = {}
        for name in ("color", "thinner", "thicker", "duplicate", "delete"):
            b = QtWidgets.QToolButton()
            b.setText(self.CTX_LABELS[name])
            b.setToolTip(self.CTX_TIPS[name])
            b.setFocusPolicy(QtCore.Qt.NoFocus)
            b.clicked.connect(lambda _=False, n=name: self.context_action.emit(n))
            lay.addWidget(b)
            bar.btns[name] = b
        return bar

    def _place_context(self):
        show = bool(self._ctx_caps) and self.pick_enabled and 0 <= self.obj_sel < len(self.objects) \
            and self.obj_live is None and not self.inline_active() and not self._pix_rect().isEmpty()
        if not show:
            if self._ctx_bar is not None:
                self._ctx_bar.hide()
            return
        if self._ctx_bar is None:
            self._ctx_bar = self._build_context()
        bar = self._ctx_bar
        for name, b in bar.btns.items():
            b.setVisible(name in self._ctx_caps)
        bar.adjustSize()
        r = self._to_px(self.objects[self.obj_sel])
        x = int(min(max(r.left(), 2), max(self.width() - bar.width() - 2, 2)))
        y = int(r.top() - bar.height() - 4)
        if y < 2:
            y = int(r.bottom() + 4)
        bar.move(x, min(y, max(self.height() - bar.height() - 2, 2)))
        bar.show()
        bar.raise_()

    def set_selection(self, rects):
        self.sel_rects = list(rects)
        self.update()

    def _paint_selection(self):
        p = QtGui.QPainter(self)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(60, 130, 230, 100))
        for f in self.sel_rects:
            p.drawRect(self._to_px(f).adjusted(-1, -1, 1, 1))

    def set_draw_tool(self, tool):
        self.draw_tool = tool
        self._drawing = None
        self.setCursor(QtCore.Qt.CrossCursor if tool else QtCore.Qt.IBeamCursor)
        self.update()

    def _paint_drawing(self):
        pts = [self._to_px(QtCore.QRectF(x, y, 0, 0)).topLeft() for x, y in self._drawing]
        color, width, fill, opacity = self.draw_style
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        c = QtGui.QColor(color)
        c.setAlphaF(opacity)
        pen = QtGui.QPen(c, max(1.0, width * self.px_per_pt), QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
        p.setPen(pen)
        tool = self.draw_tool
        if tool in ("pen", "marker", "erase"):
            p.drawPolyline(QtGui.QPolygonF(pts))
        elif tool in ("line", "arrow") and len(pts) >= 2:
            p.drawLine(pts[0], pts[-1])
        elif tool in ("rect", "ellipse", "highlight", "note") and len(pts) >= 2:
            if tool not in ("rect", "ellipse"):
                pen.setStyle(QtCore.Qt.DashLine)
                pen.setWidthF(1.5)
                p.setPen(pen)
                fill = QtGui.QColor(255, 255, 255, 90)
                if tool == "highlight":
                    fill = QtGui.QColor(255, 230, 0, 110)
                opacity = 1.0
            if fill is not None:
                f = QtGui.QColor(fill)
                f.setAlphaF(opacity)
                p.setBrush(f)
            r = QtCore.QRectF(pts[0], pts[-1]).normalized()
            (p.drawEllipse if tool == "ellipse" else p.drawRect)(r)

    def _obj_px(self, i):
        f = self.obj_live if (self._obj_drag and self._obj_drag[3] == i and self.obj_live is not None) \
            else self.objects[i]
        return self._to_px(f)

    def _obj_hit(self, pos):
        """(індекс, режим) об'єкта під курсором; режим: 'move' або комбінація l/r/t/b."""
        h = self.HANDLE
        order = ([self.obj_sel] if 0 <= self.obj_sel < len(self.objects) else []) + \
            [i for i in range(len(self.objects) - 1, -1, -1) if i != self.obj_sel]
        for i in order:
            fr = self._obj_px(i)
            if i == self.obj_sel:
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
                    return i, mode
            if fr.contains(pos):
                return i, "move"
        return -1, None

    def _paint_objects(self):
        p = QtGui.QPainter(self)
        for i in range(len(self.objects)):
            fr = self._obj_px(i)
            if i != self.obj_sel and not self.outlines[i]:
                continue
            if i == self.obj_sel:
                p.setPen(QtGui.QPen(QtGui.QColor("#d2691e"), 2))
                p.setBrush(QtGui.QColor(210, 105, 30, 35))
                p.drawRect(fr)
                p.setBrush(QtGui.QColor("#d2691e"))
                h = self.HANDLE
                for pt in (fr.topLeft(), fr.topRight(), fr.bottomLeft(), fr.bottomRight(),
                           QtCore.QPointF(fr.center().x(), fr.top()), QtCore.QPointF(fr.center().x(), fr.bottom()),
                           QtCore.QPointF(fr.left(), fr.center().y()), QtCore.QPointF(fr.right(), fr.center().y())):
                    p.drawRect(QtCore.QRectF(pt.x() - h / 2, pt.y() - h / 2, h, h))
            else:
                p.setPen(QtGui.QPen(QtGui.QColor("#3c9d5d"), 1, QtCore.Qt.DashLine))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawRect(fr)

    def set_regions(self, regions, selected=-1):
        self.regions, self.region_sel, self._hover = list(regions), selected, -1
        self.update()

    def _region_at(self, pos):
        pr = self._pix_rect()
        if pr.isEmpty():
            return -1
        best, best_area = -1, None
        for i, r in enumerate(self.regions):
            px = QtCore.QRectF(pr.x() + r.left() * pr.width(), pr.y() + r.top() * pr.height(),
                               r.width() * pr.width(), r.height() * pr.height())
            if px.adjusted(-2, -2, 2, 2).contains(QtCore.QPointF(pos)):
                area = px.width() * px.height()
                if best_area is None or area < best_area:
                    best, best_area = i, area
        return best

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

    def _paint_regions(self):
        p = QtGui.QPainter(self)
        pr = self._pix_rect()
        for i, r in enumerate(self.regions):
            px = QtCore.QRectF(pr.x() + r.left() * pr.width(), pr.y() + r.top() * pr.height(),
                               r.width() * pr.width(), r.height() * pr.height())
            if i == self.region_sel:
                p.setPen(QtGui.QPen(QtGui.QColor("#d2691e"), 2))
                p.setBrush(QtGui.QColor(210, 105, 30, 60))
            elif i == self._hover:
                p.setPen(QtGui.QPen(QtGui.QColor("#2d7dd2"), 2))
                p.setBrush(QtGui.QColor(45, 125, 210, 50))
            else:
                p.setPen(QtGui.QPen(QtGui.QColor(45, 125, 210, 110), 1))
                p.setBrush(QtCore.Qt.NoBrush)
            p.drawRect(px)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.found:
            self._paint_found()
        if self.sel_rects:
            self._paint_selection()
        if self.pick_enabled and self.regions:
            self._paint_regions()
        if self.pick_enabled and self.objects:
            self._paint_objects()
        if self._drawing:
            self._paint_drawing()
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

    def _wants_pan(self, e):
        """Пересувати сторінку - лише середньою кнопкою миші; ліва виділяє текст."""
        return e.button() == QtCore.Qt.MiddleButton

    # --- редагування тексту прямо на сторінці -------------------------------------
    def show_inline(self, frac, font, color, document, floating=False):
        """frac - QRectF у частках сторінки; font - QFont (піксельний розмір уже під масштаб)."""
        self.hide_inline()
        ed = _InlineEdit(self)
        ed.setDocument(document)
        ed.document().setDocumentMargin(1)
        ed.textChanged.connect(self._place_inline)
        ed.setFont(font)
        ed.setFrameShape(QtWidgets.QFrame.NoFrame)
        ed.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        ed.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        ed.committed.connect(self.inline_committed.emit)
        ed.cancelled.connect(self.inline_cancelled.emit)
        self._inline, self._inline_frac, self._inline_color = ed, QtCore.QRectF(frac), QtGui.QColor(color)
        self._inline_floating = floating
        self._place_inline()
        self._place_context()
        ed.show()
        ed.setFocus()
        ed.selectAll() if document.isEmpty() or document.toPlainText() == "Новий текст" else None

    def hide_inline(self):
        ed = getattr(self, "_inline", None)
        if ed is not None:
            ed.hide()
            own = QtGui.QTextDocument(ed)                # відчіпляємося від спільного документа
            own.setDocumentLayout(QtWidgets.QPlainTextDocumentLayout(own))
            ed.setDocument(own)
            ed.deleteLater()
        self._inline = None

    def inline_active(self):
        return getattr(self, "_inline", None) is not None

    def update_inline_font(self, font, color):
        ed = getattr(self, "_inline", None)
        if ed is not None:
            ed.setFont(font)
            self._inline_color = QtGui.QColor(color)
            self._place_inline()

    def _place_inline(self):
        ed = getattr(self, "_inline", None)
        if ed is None:
            return
        r = self._to_px(self._inline_frac)
        if getattr(self, "_inline_floating", False):
            return self._place_floating(ed, r)
        pm = self.pixmap()
        bg = QtGui.QColor("white")
        if pm is not None and not pm.isNull():
            pr = self._pix_rect()
            x = int(min(max(r.left() + 3 - pr.x(), 0), pm.width() - 1))
            y = int(min(max(r.top() + 3 - pr.y(), 0), pm.height() - 1))
            bg = QtGui.QColor(pm.toImage().pixel(x, y))
        c = self._inline_color
        ed.setStyleSheet(f"QPlainTextEdit {{ background: {bg.name()}; color: {c.name()}; "
                         f"border: 1px solid #B0652A; selection-background-color: #B0652A; }}")
        h = max(r.height(), ed.fontMetrics().lineSpacing() + 4)
        fm = ed.fontMetrics()
        longest = max((fm.horizontalAdvance(t) for t in ed.toPlainText().split("\n")), default=0)
        w = max(int(r.width()) + 2, longest + 30, 60)       # шрифт Qt може бути ширшим за шрифт PDF
        w = min(w, max(self.width() - int(r.left()) - 2, 60))
        ed.setGeometry(int(r.left()) - 1, int(r.top()) - 1, w, int(h) + 2)
        doc_h = ed.document().size().height()
        if doc_h > ed.height():
            ed.setFixedHeight(int(doc_h) + 6)

    def _place_floating(self, ed, r):
        """Повернутий текст чи сторінка: горизонтальне поле по центру фрагмента, з непрозорим тлом."""
        c = self._inline_color
        ed.setStyleSheet(f"QPlainTextEdit {{ background: white; color: {c.name() if c.lightness() < 200 else '#000'}; "
                         f"border: 2px solid #B0652A; selection-background-color: #B0652A; }}")
        fm = ed.fontMetrics()
        longest = max((fm.horizontalAdvance(t) for t in ed.toPlainText().split("\n")), default=0)
        w = min(max(longest + 36, 180), max(self.width() - 8, 60))
        h = int(max(ed.document().size().height(), fm.lineSpacing())) + 10
        x = int(min(max(r.center().x() - w / 2, 4), max(self.width() - w - 4, 4)))
        y = int(min(max(r.center().y() - h / 2, 4), max(self.height() - h - 4, 4)))
        ed.setGeometry(x, y, int(w), h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_inline()
        self._place_context()

    def mouseDoubleClickEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton and self.objects and not self.draw_tool:
            idx, _mode = self._obj_hit(e.pos())
            if idx >= 0:
                self.object_activated.emit(idx)
                return
        if e.button() == QtCore.Qt.LeftButton and not self.crop_enabled and not self.pick_enabled:
            self.double_clicked.emit()
        else:
            super().mouseDoubleClickEvent(e)

    def contextMenuEvent(self, e):
        e.accept()
        self.context_requested.emit(e.globalPos())

    def keyPressEvent(self, e):
        if e.matches(QtGui.QKeySequence.Copy) and self.sel_rects:
            return self.copy_requested.emit()
        super().keyPressEvent(e)

    def set_place(self, on):
        self.place_enabled = on
        self.setCursor(QtCore.Qt.CrossCursor if on else QtCore.Qt.IBeamCursor)

    def mousePressEvent(self, e):
        if self.draw_tool and e.button() == QtCore.Qt.LeftButton and not self._pix_rect().isEmpty():
            pt = self._to_frac(QtCore.QPointF(e.pos()))
            self._drawing = [(pt.x(), pt.y())]
            self.update()
            return
        if self.place_enabled and e.button() == QtCore.Qt.LeftButton and not self._pix_rect().isEmpty():
            pt = self._to_frac(QtCore.QPointF(e.pos()))
            self.place_clicked.emit(pt.x(), pt.y())
            return
        if self.pick_enabled and e.button() == QtCore.Qt.LeftButton and self.objects \
                and not self._pix_rect().isEmpty():
            idx, mode = self._obj_hit(QtCore.QPointF(e.pos()))
            if idx >= 0:
                self.setFocus()
                if idx != self.obj_sel:
                    self.obj_sel = idx
                    self.object_clicked.emit(idx)
                self._obj_drag = (mode, self._to_frac(QtCore.QPointF(e.pos())), QtCore.QRectF(self.objects[idx]), idx)
                self._press_pos, self._moved = e.pos(), 0
                self.obj_live = None
                if self._ctx_bar is not None:
                    self._ctx_bar.hide()
                self.update()
                return
        if self._wants_pan(e) and not self._pix_rect().isEmpty():
            self._pan_last = e.globalPos()
            self._press_pos, self._moved = e.pos(), 0
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            return
        if not self.crop_enabled and e.button() == QtCore.Qt.LeftButton and not self._pix_rect().isEmpty():
            self.setFocus()
            pt = self._to_frac(QtCore.QPointF(e.pos()))
            self._sel_start = (pt.x(), pt.y())
            self._press_pos, self._moved = e.pos(), 0
            return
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
        if self._drawing is not None:
            pt = self._to_frac(QtCore.QPointF(e.pos()))
            pt = (min(max(pt.x(), 0.0), 1.0), min(max(pt.y(), 0.0), 1.0))
            if self.draw_tool in ("pen", "marker", "erase"):
                lx, ly = self._drawing[-1]
                if abs(pt[0] - lx) + abs(pt[1] - ly) > 0.0015:
                    self._drawing.append(pt)
            else:
                self._drawing = [self._drawing[0], pt]
            self.update()
            return
        if self._obj_drag is not None:
            mode, start, orig, _idx = self._obj_drag
            cur = self._to_frac(QtCore.QPointF(e.pos()))
            self._moved = abs(e.pos().x() - self._press_pos.x()) + abs(e.pos().y() - self._press_pos.y())
            if mode == "move":
                dx, dy = cur.x() - start.x(), cur.y() - start.y()
                dx = min(max(dx, -orig.left()), 1 - orig.right())
                dy = min(max(dy, -orig.top()), 1 - orig.bottom())
                self.obj_live = orig.translated(dx, dy)
            else:
                rr = QtCore.QRectF(orig)
                if "l" in mode:
                    rr.setLeft(cur.x())
                if "r" in mode:
                    rr.setRight(cur.x())
                if "t" in mode:
                    rr.setTop(cur.y())
                if "b" in mode:
                    rr.setBottom(cur.y())
                self.obj_live = rr.normalized()
            self.update()
            return
        if self._pan_last is not None:
            d = e.globalPos() - self._pan_last
            self._pan_last = e.globalPos()
            self._moved += abs(d.x()) + abs(d.y())
            self.panned.emit(d.x(), d.y())
            return
        if self._sel_start is not None:
            self._moved = abs(e.pos().x() - self._press_pos.x()) + abs(e.pos().y() - self._press_pos.y())
            if self._moved >= 4:
                pt = self._to_frac(QtCore.QPointF(e.pos()))
                self.text_selecting.emit(self._sel_start, (pt.x(), pt.y()))
            return
        if self.pick_enabled and self.objects:
            idx, mode = self._obj_hit(QtCore.QPointF(e.pos()))
            if idx >= 0:
                self.setCursor({"move": QtCore.Qt.SizeAllCursor, "lt": QtCore.Qt.SizeFDiagCursor,
                                "rb": QtCore.Qt.SizeFDiagCursor, "rt": QtCore.Qt.SizeBDiagCursor,
                                "lb": QtCore.Qt.SizeBDiagCursor, "l": QtCore.Qt.SizeHorCursor,
                                "r": QtCore.Qt.SizeHorCursor, "t": QtCore.Qt.SizeVerCursor,
                                "b": QtCore.Qt.SizeVerCursor}.get(mode, QtCore.Qt.SizeAllCursor))
                if self._hover != -1:
                    self._hover = -1
                    self.update()
                return
        if self.pick_enabled:
            h = self._region_at(e.pos())
            if h != self._hover:
                self._hover = h
                self.update()
            self.setCursor(QtCore.Qt.PointingHandCursor if h >= 0 else QtCore.Qt.IBeamCursor)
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
        if self._drawing is not None and e.button() == QtCore.Qt.LeftButton:
            pts, self._drawing = self._drawing, None
            self.update()
            span = max((abs(x - pts[0][0]) + abs(y - pts[0][1]) for x, y in pts), default=0)
            if self.draw_tool == "note" and pts:            # нотатка ставиться простим клацанням
                self.shape_drawn.emit("note", [pts[0], pts[0]])
            elif self.draw_tool == "erase" and pts:           # одиночний клік гумкою стирає пляму розміром із пензель
                self.shape_drawn.emit(self.draw_tool, pts if len(pts) >= 2 else [pts[0], pts[0]])
            elif len(pts) >= 2 and span > 0.003:
                self.shape_drawn.emit(self.draw_tool, pts)
            return
        if self._obj_drag is not None and e.button() == QtCore.Qt.LeftButton:
            idx, live, moved = self._obj_drag[3], self.obj_live, self._moved
            self._obj_drag, self.obj_live = None, None
            if live is not None and moved >= 4 and live.width() > 0.004 and live.height() > 0.004:
                self.objects[idx] = live
                self.object_changed.emit(idx, (live.left(), live.top(), live.right(), live.bottom()))
            self.update()
            self._place_context()
            return
        if self._pan_last is not None and e.button() == QtCore.Qt.MiddleButton:
            self._pan_last = None
            self.setCursor(QtCore.Qt.CrossCursor if self.crop_enabled else QtCore.Qt.IBeamCursor)
            return
        if self._sel_start is not None and e.button() == QtCore.Qt.LeftButton:
            self._sel_start = None
            if self._moved < 4:                 # клік без перетягування
                if self.sel_rects:
                    self.selection_cleared.emit()
                if self.pick_enabled:
                    self.region_clicked.emit(self._region_at(e.pos()))
            return
        if self._drag is None:
            return super().mouseReleaseEvent(e)
        self._drag = None
        f = self.frame
        if f is not None and (f.width() < 0.02 or f.height() < 0.02):
            self.frame = None  # випадковий клік без рамки
        self.update()
        self.frame_changed.emit(self.frame_tuple())


class _PageSlot(QtWidgets.QLabel):
    """Неактивна сторінка у безперервному режимі: просто картинка; клацання робить її активною."""
    activated = QtCore.pyqtSignal(int)

    def __init__(self, index, parent=None):
        super().__init__(parent)
        self.index = index
        self.key = None
        self.found, self.found_cur, self.sel = [], -1, []
        self.setStyleSheet("background: white;")

    def set_overlays(self, found, found_cur, sel):
        if (found, found_cur, sel) != (self.found, self.found_cur, self.sel):
            self.found, self.found_cur, self.sel = list(found), found_cur, list(sel)
            self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        if not (self.found or self.sel):
            return
        p = QtGui.QPainter(self)
        w, h = self.width(), self.height()

        def px(f):
            return QtCore.QRectF(f.x() * w, f.y() * h, f.width() * w, f.height() * h).adjusted(-1, -1, 1, 1)
        for i, f in enumerate(self.found):
            cur = i == self.found_cur
            p.setPen(QtGui.QPen(QtGui.QColor(230, 120, 0), 2) if cur else QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(255, 140, 0, 120) if cur else QtGui.QColor(255, 225, 0, 110))
            p.drawRect(px(f))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(60, 130, 230, 100))
        for f in self.sel:
            p.drawRect(px(f))

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            self.activated.emit(self.index)
        else:
            super().mousePressEvent(e)


class _Scroll(QtWidgets.QScrollArea):
    """Колесо миші масштабує (як у переглядачах PDF); пересування - перетягуванням."""
    zoom_requested = QtCore.pyqtSignal(int, QtCore.QPoint)   # delta, позиція у viewport

    page_step = QtCore.pyqtSignal(int)                       # -1 / +1: колесо на краю сторінки
    page_jump = QtCore.pyqtSignal(int)                       # 0 - на першу, 1 - на останню сторінку

    def keyPressEvent(self, e):
        key = e.key()
        if key in (QtCore.Qt.Key_PageDown, QtCore.Qt.Key_PageUp) and not e.modifiers():
            bar = self.verticalScrollBar()
            down = key == QtCore.Qt.Key_PageDown
            if bar.maximum() == bar.minimum() or (bar.value() >= bar.maximum() if down else bar.value() <= bar.minimum()):
                self.page_step.emit(1 if down else -1)            # на краю сторінки - до сусідньої
                return e.accept()
        elif key in (QtCore.Qt.Key_Home, QtCore.Qt.Key_End) and not (e.modifiers() & ~QtCore.Qt.ControlModifier):
            self.page_jump.emit(0 if key == QtCore.Qt.Key_Home else 1)
            return e.accept()
        super().keyPressEvent(e)

    def wheelEvent(self, e):
        delta = e.angleDelta().y()
        if not delta:
            return e.accept()
        if e.modifiers() & QtCore.Qt.ControlModifier:
            self.zoom_requested.emit(delta, self.viewport().mapFrom(self, e.pos()))
            return e.accept()
        bar = self.verticalScrollBar()
        going_up = delta > 0
        at_edge = bar.maximum() == bar.minimum() or (bar.value() <= bar.minimum() if going_up
                                                      else bar.value() >= bar.maximum())
        if at_edge:
            self.page_step.emit(-1 if going_up else 1)
            return e.accept()
        super().wheelEvent(e)


class PagePreview(QtWidgets.QWidget):
    page_changed = QtCore.pyqtSignal(int)
    nav_info = QtCore.pyqtSignal(str)            # «123% · Стор. 1 / 5» для рядка стану
    region_picked = QtCore.pyqtSignal(int)
    object_selected = QtCore.pyqtSignal(int)
    object_activated = QtCore.pyqtSignal(int)    # подвійний клік на об'єкті-правці
    inline_committed = QtCore.pyqtSignal()
    inline_cancelled = QtCore.pyqtSignal()
    object_moved = QtCore.pyqtSignal(int, object)
    place_requested = QtCore.pyqtSignal(float, float)
    shape_finished = QtCore.pyqtSignal(str, object)
    MIN_SCALE, MAX_SCALE = 0.1, 8.0
    MAX_PIXELS = 16_000_000          # обмеження пам'яті при великому збільшенні
    PDF_UNIT = 96 / 72               # «100%» = розмір на екрані при 96 dpi

    def __init__(self, parent=None):
        super().__init__(parent)
        self.wf = None
        self.page = 0
        self._doc = None
        self._rcache = {}            # (сторінка, масштаб, поворот) -> QPixmap; скидається зі зміною документа
        self._resize_timer = QtCore.QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(40)
        self._resize_timer.timeout.connect(self._render)
        self.rotation = 0
        self._note = ""
        self.fit = True              # підганяти сторінку під вікно
        self.scale = 1.0             # пікселів на одиницю сторінки (pt для PDF)
        self._cache = {}             # (шлях, mtime, розмір) -> PDF-копія для перегляду
        self._cache_dir = None
        self._pending = set()
        self._bridge = _ConvertBridge(self)
        self._bridge.done.connect(self._on_converted)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self._top = QtWidgets.QVBoxLayout()          # смуга над сторінкою (пошук тощо), її наповнює дія
        self._top.setSpacing(0)
        lay.addLayout(self._top)
        self._build_search_bar()
        lay.addWidget(self.search_bar)
        self.view = _PageLabel("Виберіть файл у списку,\nщоб побачити його сторінки.")
        self.view.setAlignment(QtCore.Qt.AlignCenter)
        self.view.setObjectName("MutedLabel")
        self.view.panned.connect(self._pan)
        self.view.double_clicked.connect(self.toggle_fit)
        self.view.region_clicked.connect(self.region_picked.emit)
        self.view.object_clicked.connect(self.object_selected.emit)
        self.view.object_activated.connect(self.object_activated.emit)
        self.view.inline_committed.connect(self.inline_committed.emit)
        self.view.inline_cancelled.connect(self.inline_cancelled.emit)
        self.view.object_changed.connect(self.object_moved.emit)
        self.view.place_clicked.connect(self.place_requested.emit)
        self.view.shape_drawn.connect(self.shape_finished.emit)
        self.view.text_selecting.connect(self._on_text_selecting)
        self.view.selection_cleared.connect(self.clear_text_selection)
        self.view.context_requested.connect(self._context_menu)
        self.view.copy_requested.connect(self._copy_selection)
        self._sel_text = ""
        self._step_stamp = 0.0
        self._ext_doc = False        # документ належить дії (не закривати тут)
        self.scroll = _Scroll()
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(QtCore.Qt.AlignCenter)
        self.holder = QtWidgets.QWidget()          # контейнер: одна сторінка або стрічка всіх сторінок
        self.view.setParent(self.holder)
        self.scroll.setWidget(self.holder)
        self._slots = []
        self._layout = []                          # (x, y, w, h) кожної сторінки у безперервному режимі
        self._view_key = None
        from modules.common.settings import app_settings
        self.continuous = str(app_settings().value("view/continuous", "true")).lower() == "true"
        self._scroll_timer = QtCore.QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(30)
        self._scroll_timer.timeout.connect(self._on_scrolled)
        self.scroll.verticalScrollBar().valueChanged.connect(lambda *_: self._scroll_timer.start())
        self.scroll.zoom_requested.connect(self._wheel_zoom)
        self.scroll.page_step.connect(self._page_step)
        self.scroll.page_jump.connect(self._page_jump)
        self.thumbs = QtWidgets.QListWidget()          # смуга мініатюр сторінок
        self.thumbs.setViewMode(QtWidgets.QListView.ListMode)
        self.thumbs.setIconSize(QtCore.QSize(88, 120))
        self.thumbs.setSpacing(3)
        self.thumbs.setFixedWidth(124)
        self.thumbs.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.thumbs.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.thumbs.setUniformItemSizes(True)
        self.thumbs.setFocusPolicy(QtCore.Qt.NoFocus)
        self.thumbs.hide()
        self.thumbs.currentRowChanged.connect(self._thumb_clicked)
        self.thumbs.verticalScrollBar().valueChanged.connect(lambda *_: self._thumb_timer.start())
        self._thumb_timer = QtCore.QTimer(self)
        self._thumb_timer.setSingleShot(True)
        self._thumb_timer.setInterval(120)
        self._thumb_timer.timeout.connect(self._fill_thumbs)
        self._thumb_pm = {}                            # (сторінка, поворот) -> QPixmap
        self._thumb_count = 0
        body = QtWidgets.QHBoxLayout()
        body.setSpacing(6)
        body.addWidget(self.thumbs)
        body.addWidget(self.scroll, 1)
        lay.addLayout(body, 1)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(6)

        def small(text, tip, slot, width=36, icon=None):
            b = QtWidgets.QPushButton(text)
            b.setObjectName("BtnSecondary")
            b.setToolTip(tip)
            b.setFixedWidth(width)
            b.clicked.connect(slot)
            if icon:
                set_icon(b, icon)
            return b

        self.btn_out = small("", "Зменшити (Ctrl + колесо миші)", lambda: self.zoom_by(1 / 1.25), 40, "zoom_out")
        self.zoom_label = QtWidgets.QLabel("")
        self.zoom_label.setMinimumWidth(48)
        self.zoom_label.setAlignment(QtCore.Qt.AlignCenter)
        self.btn_in = small("", "Збільшити (Ctrl + колесо миші)", lambda: self.zoom_by(1.25), 40, "zoom_in")
        self.btn_fit = small("По вікну", "Показати сторінку цілком (подвійний клік)", self.fit_to_window, 104, "fit")
        self.btn_100 = small("100%", "Реальний розмір", self.actual_size, 78, "actual")
        self.btn_mode = small("", "Показувати всі сторінки підряд (як у Word) або по одній", lambda: self.set_continuous(), 44,
                              "view_scroll")
        self.btn_mode.setCheckable(True)
        self.btn_mode.setChecked(self.continuous)
        self.btn_thumbs = small("", "Показати або сховати смугу мініатюр сторінок", lambda: self.set_thumbs(), 44,
                                "view_thumbs")
        self.btn_thumbs.setCheckable(True)
        from modules.common.settings import app_settings as _as
        self.btn_thumbs.setChecked(str(_as().value("view/thumbs", "true")).lower() == "true")
        self.btn_prev = small("", "Попередня сторінка", lambda: self.goto(self.page - 1), 44, "chevron_left")
        self.btn_next = small("", "Наступна сторінка", lambda: self.goto(self.page + 1), 44, "chevron_right")
        self.label = QtWidgets.QLabel("")
        self.label.setAlignment(QtCore.Qt.AlignCenter)
        self.label.setMinimumWidth(90)
        for w in (self.btn_out, self.zoom_label, self.btn_in, self.btn_fit, self.btn_100, self.btn_mode, self.btn_thumbs):
            bar.addWidget(w)
        bar.addStretch()
        for w in (self.btn_prev, self.label, self.btn_next):
            bar.addWidget(w)
        # нижня панель масштабу не показується: усе те саме є на вкладці «Перегляд» стрічки
        self.bar_widget = QtWidgets.QWidget()
        self.bar_widget.setLayout(bar)
        self.bar_widget.setVisible(False)
        lay.addWidget(self.bar_widget)
        self._icon_names = {self.btn_out: "zoom_out", self.btn_in: "zoom_in", self.btn_fit: "fit",
                            self.btn_100: "actual", self.btn_prev: "chevron_left", self.btn_next: "chevron_right"}
        self._recolor_icons()
        from theme import on_theme_changed
        on_theme_changed(self._recolor_icons)
        self._update_nav()

    def _recolor_icons(self):
        """Іконки панелі мають колір тексту поточної теми (білі на світлих кнопках не видно)."""
        from theme import COLORS
        c = COLORS["text"]
        for b, name in getattr(self, "_icon_names", {}).items():
            set_icon(b, name, c)
        set_icon(self.btn_mode, "view_scroll" if self.continuous else "view_single", c)
        set_icon(self.btn_thumbs, "view_thumbs", c)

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

    # --- масштаб і пересування ------------------------------------------
    def _unit(self):
        return self.PDF_UNIT if self._doc is not None else 1.0

    def _base_size(self):
        """Розмір сторінки (з урахуванням повороту перегляду) в одиницях сторінки."""
        w = h = 0.0
        if self._doc is not None:
            r = self._doc[self.page].rect
            w, h = r.width, r.height
        elif self.wf is not None and self.wf.kind == KIND_IMAGE:
            pm = QtGui.QPixmap(self.wf.path)
            w, h = pm.width(), pm.height()
        if self.rotation in (90, 270):
            w, h = h, w
        return w, h

    def _clamp_scale(self, scale, bw, bh):
        if bw and bh:
            scale = min(scale, (self.MAX_PIXELS / (bw * bh)) ** 0.5)
        return max(self.MIN_SCALE, min(scale, self.MAX_SCALE))

    def zoom_by(self, factor, anchor=None):
        if not self._page_count():
            return
        bw, bh = self._base_size()
        self._zoom_to(self._clamp_scale(self.scale * factor, bw, bh), anchor)

    def _zoom_to(self, scale, anchor=None):
        vp = self.scroll.viewport()
        anchor = anchor if anchor is not None else QtCore.QPoint(vp.width() // 2, vp.height() // 2)
        old = self.holder.size()
        p = self.holder.mapFrom(vp, anchor)
        fx = p.x() / max(old.width(), 1)
        fy = p.y() / max(old.height(), 1)
        self.fit, self.scale = False, scale
        self._render()
        new = self.holder.size()
        self.scroll.horizontalScrollBar().setValue(round(fx * new.width() - anchor.x()))
        self.scroll.verticalScrollBar().setValue(round(fy * new.height() - anchor.y()))

    def _wheel_zoom(self, delta, pos):
        self.zoom_by(1.15 ** (delta / 120), pos)

    def fit_to_window(self):
        self.fit = True
        self._render()

    def actual_size(self):
        if self._page_count():
            self._zoom_to(self._unit())

    def toggle_fit(self):
        if self.fit:
            self.actual_size()
        else:
            self.fit_to_window()

    def _pan(self, dx, dy):
        h, v = self.scroll.horizontalScrollBar(), self.scroll.verticalScrollBar()
        h.setValue(h.value() - dx)
        v.setValue(v.value() - dy)

    # --- файл і сторінки --------------------------------------------------
    def _close_doc(self):
        if self._doc is not None and not self._ext_doc:
            self._doc.close()
        self._doc, self._ext_doc = None, False
        self._rcache = {}
        self._thumb_pm = {}
        self._view_key = None
        for sl in self._slots:
            sl.key = None
        self._sel_text = ""
        self._sel_pages = {}
        self.view.set_selection([])

    # --- вибір текстових областей (редагування тексту) ----------------------
    def set_pick_mode(self, on):
        self.view.set_pick(on)

    def set_pick_regions(self, rects, selected=-1):
        """rects - прямокутники у координатах поточної (повернутої) сторінки."""
        if self._doc is None or not len(self._doc):
            return self.view.set_regions([], -1)
        r = self._doc[self.page].rect
        w, h = max(r.width, 1e-6), max(r.height, 1e-6)
        self.view.set_regions([QtCore.QRectF((x0 - r.x0) / w, (y0 - r.y0) / h,
                                             (x1 - x0) / w, (y1 - y0) / h)
                               for (x0, y0, x1, y1) in rects], selected)

    def set_draw_tool(self, tool, style=None):
        if style is not None:
            self.view.draw_style = style
        self.view.set_draw_tool(tool)

    def set_objects(self, rects, selected=-1, outlines=None):
        """rects - прямокутники об'єктів-правок у координатах поточної (повернутої) сторінки."""
        if self._doc is None or not len(self._doc):
            return self.view.set_objects([], -1)
        r = self._doc[self.page].rect
        w, h = max(r.width, 1e-6), max(r.height, 1e-6)
        self.view.set_objects([QtCore.QRectF((x0 - r.x0) / w, (y0 - r.y0) / h, (x1 - x0) / w, (y1 - y0) / h)
                               for (x0, y0, x1, y1) in rects], selected, outlines)

    def show_inline_editor(self, rect, size_pt, font, color, document, floating=False):
        """Редактор тексту поверх сторінки. rect - у координатах поточної (повернутої) сторінки;
        size_pt - кегль у пунктах (для масштабу), font - QFont, color - колір тексту."""
        r = self._doc[self.page].rect
        w, h = max(r.width, 1e-6), max(r.height, 1e-6)
        x0, y0, x1, y1 = rect
        f = QtGui.QFont(font)
        f.setPixelSize(max(6, round(size_pt * self.view.px_per_pt)))
        self._inline_pt, self._inline_font, self._inline_color = size_pt, font, color
        self.view.show_inline(QtCore.QRectF((x0 - r.x0) / w, (y0 - r.y0) / h, (x1 - x0) / w, (y1 - y0) / h),
                              f, color, document, floating)

    def set_context_caps(self, caps):
        self.view.set_context(caps)

    def hide_inline_editor(self):
        self.view.hide_inline()
        self.view._place_context()

    def inline_editor_active(self):
        return self.view.inline_active()

    def update_inline_editor(self, size_pt, font, color):
        f = QtGui.QFont(font)
        f.setPixelSize(max(6, round(size_pt * self.view.px_per_pt)))
        self._inline_pt, self._inline_font, self._inline_color = size_pt, font, color
        self.view.update_inline_font(f, color)

    def set_found(self, rects, current=-1):
        """rects - прямокутники знайденого тексту у координатах поточної (повернутої) сторінки."""
        self.set_found_pages({self.page: (rects, current)} if rects else {})

    def set_found_pages(self, per_page):
        """per_page: {сторінка: (прямокутники у координатах повернутої сторінки, індекс поточного)}."""
        self._found_pages = {}
        if self._doc is not None and len(self._doc):
            for pno, (rects, cur) in per_page.items():
                if not (0 <= pno < len(self._doc)):
                    continue
                r = self._doc[pno].rect
                w, h = max(r.width, 1e-6), max(r.height, 1e-6)
                self._found_pages[pno] = ([QtCore.QRectF((x0 - r.x0) / w, (y0 - r.y0) / h, (x1 - x0) / w, (y1 - y0) / h)
                                           for (x0, y0, x1, y1) in rects], cur)
        self._refresh_overlays()

    def frac_to_page(self, frac):
        """Частки перегляду (l, t, r, b) -> координати поточної (повернутої) сторінки."""
        r = self._doc[self.page].rect
        l, t, rr, b = frac
        return (r.x0 + l * r.width, r.y0 + t * r.height, r.x0 + rr * r.width, r.y0 + b * r.height)

    def set_place_mode(self, on):
        self.view.set_place(on)

    def select_object(self, index):
        self.view.obj_sel = index
        self.view.update()

    def select_region(self, index):
        self.view.region_sel = index
        self.view.update()

    # --- пошук (працює для будь-якого PDF у перегляді, незалежно від дії) ----------------
    def _build_search_bar(self):
        bar = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(bar)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        self.search_edit = QtWidgets.QLineEdit()
        self.search_edit.setPlaceholderText("Пошук у документі (Enter - далі, Esc - закрити)")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.search_run)
        self.search_edit.returnPressed.connect(lambda: self.search_step(1))
        self.search_case = QtWidgets.QPushButton("Aa")
        self.search_case.setObjectName("BtnSecondary")
        self.search_case.setCheckable(True)
        self.search_case.setFixedWidth(40)
        self.search_case.setToolTip("Враховувати регістр літер")
        self.search_case.toggled.connect(self.search_run)
        self.btn_find_prev = QtWidgets.QPushButton("")
        self.btn_find_next = QtWidgets.QPushButton("")
        for b, ic, tip, d in ((self.btn_find_prev, "arrow_up", "Попередній збіг (Shift+F3)", -1),
                              (self.btn_find_next, "arrow_down", "Наступний збіг (F3 або Enter)", 1)):
            b.setObjectName("BtnSecondary")
            b.setFixedWidth(40)
            set_icon(b, ic, size=14)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, dd=d: self.search_step(dd))
        self.search_label = QtWidgets.QLabel("")
        self.search_label.setObjectName("MutedLabel")
        self.search_label.setMinimumWidth(96)
        self.btn_find_close = QtWidgets.QPushButton("")
        self.btn_find_close.setObjectName("BtnSecondary")
        self.btn_find_close.setFixedWidth(40)
        set_icon(self.btn_find_close, "clear", size=14)
        self.btn_find_close.setToolTip("Закрити пошук (Esc)")
        self.btn_find_close.clicked.connect(self.hide_search)
        for w in (self.search_edit,):
            h.addWidget(w, 1)
        for w in (self.search_case, self.btn_find_prev, self.btn_find_next, self.search_label, self.btn_find_close):
            h.addWidget(w)
        sc = QtWidgets.QShortcut(QtGui.QKeySequence("Esc"), bar)
        sc.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        sc.activated.connect(self.hide_search)
        self.search_bar = bar
        self.matches, self.match_idx = [], -1
        self._search_doc = None
        bar.setVisible(False)

    def show_search(self):
        """Показує смугу пошуку над сторінкою й ставить у неї курсор."""
        if self._doc is None:
            return
        self.search_bar.setVisible(True)
        self.search_edit.setFocus()
        self.search_edit.selectAll()
        if self.search_edit.text():
            self.search_run()

    def hide_search(self):
        self.search_bar.setVisible(False)
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.matches, self.match_idx = [], -1
        self.search_label.setText("")
        self._search_doc = None
        self.set_found_pages({})
        self.view.setFocus()

    def search_is_open(self):
        return not self.search_bar.isHidden()

    def search_run(self, *_):
        """Шукає в усьому документі; перший збіг - найближчий до поточної сторінки."""
        self._search_doc = id(self._doc)
        q = self.search_edit.text()
        self.matches = []
        if q and self._doc is not None:
            for pno, page in enumerate(self._doc):
                self.matches.extend((pno, r) for r in ops.search_page(page, q, self.search_case.isChecked()))
                if len(self.matches) > 5000:
                    break
        cur = self.page
        self.match_idx = next((i for i, (p, _r) in enumerate(self.matches) if p >= cur), 0) if self.matches else -1
        self._search_show(goto=bool(self.matches))

    def _has_text(self):
        return self._doc is not None and any(p.get_text("text").strip() for p in self._doc)

    def search_step(self, d):
        if not self.search_is_open():
            return self.show_search()
        if not self.search_edit.text():
            self.search_edit.setFocus()
            return
        if self._search_doc != id(self._doc):
            return self.search_run()
        if not self.matches:
            return
        self.match_idx = (self.match_idx + d) % len(self.matches)
        self._search_show(goto=True)

    def _search_show(self, goto=False):
        n = len(self.matches)
        if not self.search_edit.text():
            label = ""
        elif n:
            label = f"{self.match_idx + 1} / {n}"
        else:
            label = "немає" if self._has_text() else "немає тексту (OCR)"
        self.search_label.setText(label)
        self.search_label.setToolTip("У документі немає текстового шару: розпізнайте його дією «Розпізнати текст»"
                                     if label.startswith("немає тексту") else "")
        if goto and 0 <= self.match_idx < n:
            pno = self.matches[self.match_idx][0]
            if pno != self.page:
                self.goto(pno)                    # goto сам оновить підсвітку через refresh_search
                return
        self._search_paint()

    def _search_paint(self):
        if self._doc is None or not len(self._doc):
            return self.set_found_pages({})
        per = {}
        for i, (p, r) in enumerate(self.matches):
            if p >= len(self._doc):
                continue
            rects, cur = per.setdefault(p, ([], -1))
            if i == self.match_idx:
                per[p] = (rects, len(rects))
            rects.append(tuple(pymupdf.Rect(r) * self._doc[p].rotation_matrix))
        if not self._cont():                         # одна сторінка - підсвічуємо лише поточну
            per = {p: v for p, v in per.items() if p == self.page}
        self.set_found_pages(per)

    def refresh_search(self):
        """Документ або сторінка змінилися: оновлює збіги, якщо пошук відкритий."""
        if not self.search_is_open() or not self.search_edit.text():
            return
        if self._search_doc != id(self._doc):
            keep = self.match_idx
            self.search_run()
            if self.matches:
                self.match_idx = min(max(keep, 0), len(self.matches) - 1)
                self._search_show()
        else:
            self._search_paint()

    def set_top_bar(self, widget):
        """Показує віджет дії над сторінкою (None - прибрати); сам віджет лишається за дією."""
        while self._top.count():
            it = self._top.takeAt(0)
            if it.widget() is not None:
                it.widget().setParent(None)
        if widget is not None:
            self._top.addWidget(widget)
            widget.show()

    def use_document(self, doc):
        """Показує документ, яким керує дія (наприклад, з незбереженими правками).
        None - повернутися до файлу зі списку."""
        self._close_doc()
        if doc is not None:
            self._doc, self._ext_doc = doc, True
            self.page = min(self.page, max(len(doc) - 1, 0))
        else:
            self._open_current()
        self._render()
        self.page_changed.emit(self.page)
        self.refresh_search()

    def _open_current(self):
        wf = self.wf
        if wf is not None and wf.is_pdf and not wf.error:
            try:
                self._doc = pymupdf.open(wf.path)
            except Exception:
                self._doc = None
        elif wf is not None and wf.kind in (KIND_OFFICE, KIND_TEXT) and not wf.error:
            self._open_converted(wf)

    def show_file(self, wf):
        if wf is not None and self.wf is not None and wf.path == self.wf.path and self.wf.pages == wf.pages:
            self.wf = wf
            return
        self._close_doc()
        self.wf, self.page = wf, 0
        self.fit = True
        self._note = ""
        self._open_current()
        self._render()
        if self.search_is_open():
            self.hide_search() if self._doc is None else self.refresh_search()

    # --- перегляд документів Office/тексту через PDF-копію ---------------------
    @staticmethod
    def _key(wf):
        try:
            st = os.stat(wf.path)
            return (wf.path, st.st_mtime_ns, st.st_size)
        except OSError:
            return (wf.path, 0, 0)

    def _open_converted(self, wf):
        key = self._key(wf)
        pdf = self._cache.get(key)
        if pdf and os.path.isfile(pdf):
            try:
                self._doc = pymupdf.open(pdf)
                return
            except Exception:
                self._cache.pop(key, None)
        self._note = "Готую перегляд…\n(документ перетворюється на PDF)"
        if key in self._pending:
            return
        if self._cache_dir is None:
            self._cache_dir = tempfile.mkdtemp(prefix="pdfm_preview_")
            atexit.register(shutil.rmtree, self._cache_dir, True)
        out = os.path.join(self._cache_dir, f"{len(self._cache) + len(self._pending)}.pdf")
        self._pending.add(key)

        def work():
            try:
                convert_for_preview(wf.path, out)
                self._bridge.done.emit(key, out, "")
            except Exception as e:
                logger.warning("Перегляд %s: %s", wf.path, e)
                self._bridge.done.emit(key, "", str(e).strip().splitlines()[-1] if str(e).strip() else "помилка")

        threading.Thread(target=work, daemon=True).start()

    def _on_converted(self, key, pdf, error):
        self._pending.discard(key)
        if pdf:
            self._cache[key] = pdf
        if self.wf is None or key != self._key(self.wf):
            return                      # користувач уже вибрав інший файл
        if pdf:
            self._close_doc()
            try:
                self._doc = pymupdf.open(pdf)
            except Exception as e:
                error = str(e)
        if self._doc is None:
            self._note = f"Не вдалося підготувати перегляд.\n{error}"[:300]
        self._render()
        self.refresh_search()

    def goto(self, n):
        count = self._page_count()
        if count and 0 <= n < count:
            self.page = n
            self.clear_text_selection()
            self._render()
            if self._cont():
                self._scroll_to_page(n)
            self.page_changed.emit(n)
            self.refresh_search()

    def _page_step(self, d):
        """Колесо на краю сторінки гортає до сусідньої (не частіше, ніж раз на чверть секунди)."""
        import time
        if self._cont():
            return
        now = time.monotonic()
        n = self.page + d
        if now - self._step_stamp < 0.25 or not (0 <= n < self._page_count()):
            return
        self._step_stamp = now
        self.goto(n)
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum() if d < 0 else bar.minimum())

    def _page_jump(self, which):
        """Home / End: на першу чи останню сторінку (у стрічці - прокручує до неї)."""
        n = self._page_count()
        if n:
            self.goto(0 if which == 0 else n - 1)
            if not self._cont():
                bar = self.scroll.verticalScrollBar()
                bar.setValue(bar.minimum() if which == 0 else bar.maximum())

    # --- виділення й копіювання тексту -------------------------------------------
    def _page_words(self, i):
        if self._doc is None or not (0 <= i < len(self._doc)):
            return [], None
        page = self._doc[i]
        mat = page.rotation_matrix
        words = []
        for w in page.get_text("words"):
            words.append((pymupdf.Rect(w[:4]) * mat, w[4], (w[5], w[6])))
        return words, page

    def _words(self):
        return self._page_words(self.page)

    @staticmethod
    def _nearest_word(words, pt):
        best, bd = 0, 1e18
        for i, (r, _t, _k) in enumerate(words):
            dx = max(r.x0 - pt.x, 0, pt.x - r.x1)
            dy = max(r.y0 - pt.y, 0, pt.y - r.y1)
            d = dy * 4 + dx                       # слово в тому ж рядку ближче, ніж у сусідньому
            if d < bd:
                best, bd = i, d
        return best

    def _page_under(self, cur):
        """У безперервному режимі: яка сторінка під точкою cur (частки активної сторінки) і де на ній."""
        v = self.view
        gx, gy = v.x() + cur[0] * v.width(), v.y() + cur[1] * v.height()
        n = len(self._layout)
        idx = n - 1
        for i, (_x, y, _w, h) in enumerate(self._layout):
            if gy < y + h + self.GAP / 2:
                idx = i
                break
        x, y, w, h = self._layout[idx]
        return idx, ((gx - x) / max(w, 1), (gy - y) / max(h, 1))

    def _autoscroll(self):
        """Під час виділення курсор за межами вікна підкручує стрічку."""
        vp = self.scroll.viewport()
        y = vp.mapFromGlobal(QtGui.QCursor.pos()).y()
        bar = self.scroll.verticalScrollBar()
        if y < 0:
            bar.setValue(bar.value() + y // 3 - 8)
        elif y > vp.height():
            bar.setValue(bar.value() + (y - vp.height()) // 3 + 8)

    def _on_text_selecting(self, start, cur):
        a_page = self.page
        b_page, cur_b = a_page, cur
        if self._cont():
            self._autoscroll()
            b_page, cur_b = self._page_under(cur)
        pages = {}
        words_a, page_a = self._page_words(a_page)
        words_b, page_b = (words_a, page_a) if b_page == a_page else self._page_words(b_page)
        if page_a is None or page_b is None:
            return

        def to_page(page, pt):
            pr = page.rect
            return pymupdf.Point(pr.x0 + pt[0] * pr.width, pr.y0 + pt[1] * pr.height)
        ia = self._nearest_word(words_a, to_page(page_a, start)) if words_a else 0
        ib = self._nearest_word(words_b, to_page(page_b, cur_b)) if words_b else 0
        if a_page == b_page:
            lo, hi = min(ia, ib), max(ia, ib)
            pages[a_page] = (words_a, lo, hi)
        else:
            first, last = (a_page, b_page) if a_page < b_page else (b_page, a_page)
            i_first, i_last = (ia, ib) if a_page < b_page else (ib, ia)
            for pno in range(first, last + 1):
                w, _pg = self._page_words(pno)
                if pno == first:
                    pages[pno] = (w, i_first, len(w) - 1)
                elif pno == last:
                    pages[pno] = (w, 0, i_last)
                else:
                    pages[pno] = (w, 0, len(w) - 1)
        texts, rects_by_page = [], {}
        for pno in sorted(pages):
            words, lo, hi = pages[pno]
            if not words or hi < lo:
                continue
            lines, rects, last_key = [], [], None
            for r, t, key in words[lo:hi + 1]:
                if key != last_key:
                    lines.append([t])
                    rects.append(pymupdf.Rect(r))
                else:
                    lines[-1].append(t)
                    rects[-1] |= r
                last_key = key
            texts.append("\n".join(" ".join(x) for x in lines))
            pr = self._doc[pno].rect
            w_, h_ = max(pr.width, 1e-6), max(pr.height, 1e-6)
            rects_by_page[pno] = [QtCore.QRectF((r.x0 - pr.x0) / w_, (r.y0 - pr.y0) / h_, r.width / w_, r.height / h_)
                                  for r in rects]
        self._sel_text = "\n\n".join(texts)
        self._sel_pages = rects_by_page
        self._refresh_overlays()

    def _refresh_overlays(self):
        """Підсвітка знайденого й виділеного: активна сторінка - у view, решта - у слотах."""
        sel = getattr(self, "_sel_pages", {})
        found = getattr(self, "_found_pages", {})
        self.view.set_selection(sel.get(self.page, []))
        fr, fc = found.get(self.page, ([], -1))
        self.view.set_found(fr, fc)
        for i, sl in enumerate(self._slots):
            f, c = found.get(i, ([], -1))
            sl.set_overlays(f, c, sel.get(i, []))

    def clear_text_selection(self):
        self._sel_text = ""
        self._sel_pages = {}
        self._refresh_overlays()

    def selected_text(self):
        return self._sel_text

    def _copy_selection(self):
        if self._sel_text:
            QtWidgets.QApplication.clipboard().setText(self._sel_text)
            return True
        return False

    def select_all_text(self):
        words, page = self._words()
        if not words:
            return
        self._on_text_selecting((0.0, 0.0), (1.0, 1.0))

    def _context_menu(self, gpos):
        menu = QtWidgets.QMenu(self)
        act_copy = menu.addAction("Копіювати")
        act_copy.setEnabled(bool(self._sel_text))
        act_all = menu.addAction("Вибрати весь текст сторінки")
        menu.addSeparator()
        act_find = menu.addAction("Знайти…\tCtrl+F")
        act_find.setEnabled(self._doc is not None)
        chosen = menu.exec_(gpos)
        if chosen is act_find:
            self.show_search()
        elif chosen is act_copy:
            self._copy_selection()
        elif chosen is act_all:
            self.select_all_text()

    def _page_count(self):
        if self._doc is not None:
            return len(self._doc)
        return 1 if self.wf is not None and self.wf.kind == KIND_IMAGE else 0

    def _update_nav(self):
        n = self._page_count()
        self.label.setText(f"Стор. {self.page + 1} / {n}" if n else "")
        self.btn_prev.setEnabled(n > 1 and self.page > 0)
        self.btn_next.setEnabled(n > 1 and self.page < n - 1)
        for b in (self.btn_in, self.btn_out, self.btn_fit, self.btn_100):
            b.setEnabled(bool(n))
        self.btn_mode.setEnabled(self._doc is not None and n > 1)
        self.btn_thumbs.setEnabled(self._doc is not None and n > 1)
        self._sync_thumbs()
        self.zoom_label.setText(f"{round(self.scale / self._unit() * 100)}%" if n else "")
        self.nav_info.emit(f"{self.zoom_label.text()} · {self.label.text()}" if n else "")

    def _show_text(self, text):
        self._hide_slots()
        self.view.setPixmap(QtGui.QPixmap())
        self.view.setText(text)
        self.view.setFixedSize(self.scroll.viewport().size())
        self._sync_holder()

    def _sync_holder(self):
        """В одностор. режимі контейнер має розмір сторінки (як раніше сама сторінка була вмістом)."""
        self.view.move(0, 0)
        self.view.show()
        self.holder.setFixedSize(self.view.size())

    # --- безперервний режим: усі сторінки підряд -----------------------------------
    MARGIN, GAP = 12, 12

    def _cont(self):
        return bool(self.continuous and self._doc is not None and len(self._doc) > 0)

    def set_continuous(self, on=None):
        on = self.btn_mode.isChecked() if on is None else bool(on)
        self.continuous = on
        self.btn_mode.setChecked(on)
        self._recolor_icons()
        from modules.common.settings import app_settings
        app_settings().setValue("view/continuous", "true" if on else "false")
        self._view_key = None
        self._render()
        if on and self._cont():
            self._scroll_to_page(self.page)

    # --- смуга мініатюр -----------------------------------------------------------
    def set_thumbs(self, on=None):
        on = self.btn_thumbs.isChecked() if on is None else bool(on)
        self.btn_thumbs.setChecked(on)
        from modules.common.settings import app_settings
        app_settings().setValue("view/thumbs", "true" if on else "false")
        self._sync_thumbs()

    def _sync_thumbs(self):
        """Показує смугу, коли вона увімкнена й документ має кілька сторінок; наповнює її ліниво."""
        n = len(self._doc) if self._doc is not None else 0
        want = self.btn_thumbs.isChecked() and n > 1
        self.thumbs.setVisible(want)
        if not want:
            return
        if self._thumb_count != n:
            self.thumbs.blockSignals(True)
            self.thumbs.clear()
            for i in range(n):
                it = QtWidgets.QListWidgetItem()
                self.thumbs.addItem(it)
            self.thumbs.blockSignals(False)
            self._thumb_count = n
        self._select_thumb()
        self._thumb_timer.start()

    def _select_thumb(self):
        if not self.thumbs.isHidden() and 0 <= self.page < self.thumbs.count() and self.thumbs.currentRow() != self.page:
            self.thumbs.blockSignals(True)
            self.thumbs.setCurrentRow(self.page)
            self.thumbs.blockSignals(False)
            self.thumbs.scrollToItem(self.thumbs.item(self.page))

    def _thumb_clicked(self, row):
        if 0 <= row < self._page_count() and row != self.page:
            self.goto(row)

    def _fill_thumbs(self):
        if self.thumbs.isHidden() or self._doc is None:
            return
        vp = self.thumbs.viewport().rect()
        first = self.thumbs.indexAt(vp.topLeft()).row()
        last = self.thumbs.indexAt(vp.bottomLeft() - QtCore.QPoint(0, 1)).row()
        first = max(first, 0)
        last = self.thumbs.count() - 1 if last < 0 else last
        t0 = time.perf_counter()
        rng = sorted(range(max(first - 1, 0), min(last + 2, self.thumbs.count())), key=lambda i: abs(i - self.page))
        for i in rng:
            key = (i, self.rotation)
            pm = self._thumb_pm.get(key)
            if pm is None and i < len(self._doc):
                if time.perf_counter() - t0 > 0.03:      # не більше ~30 мс за раз: інтерфейс не підвисає,
                    self._thumb_timer.start(5)             # решту мініатюр домальовуємо наступними тактами
                    return
                r = self._doc[i].rect
                k = 112 / max(r.height, r.width, 1)
                m = pymupdf.Matrix(k, k).prerotate(self.rotation)
                p = self._doc[i].get_pixmap(matrix=m, alpha=False)
                img = QtGui.QImage(p.samples, p.width, p.height, p.stride, QtGui.QImage.Format_RGB888)
                pm = QtGui.QPixmap.fromImage(img.copy())
                painter = QtGui.QPainter(pm)                     # номер сторінки на мініатюрі
                painter.setPen(QtGui.QColor(60, 60, 60))
                f = painter.font()
                f.setPointSize(8)
                f.setBold(True)
                painter.setFont(f)
                label = str(i + 1)
                tw = painter.fontMetrics().horizontalAdvance(label) + 8
                painter.fillRect(QtCore.QRect(pm.width() - tw, pm.height() - 16, tw, 16), QtGui.QColor(255, 255, 255, 215))
                painter.drawText(QtCore.QRect(pm.width() - tw, pm.height() - 16, tw, 16), QtCore.Qt.AlignCenter, label)
                painter.end()
                self._thumb_pm[key] = pm
            if pm is not None:
                self.thumbs.item(i).setIcon(QtGui.QIcon(pm))

    def _hide_slots(self):
        for sl in self._slots:
            sl.hide()
            sl.clear()
            sl.key = None

    def _page_size(self, i):
        r = self._doc[i].rect
        w, h = r.width, r.height
        return (h, w) if self.rotation in (90, 270) else (w, h)

    def _page_pix(self, i, scale):
        key = (i, round(scale, 4), self.rotation)
        pix = self._rcache.get(key)
        if pix is None:
            m = pymupdf.Matrix(scale, scale).prerotate(self.rotation)
            p = self._doc[i].get_pixmap(matrix=m, alpha=False)
            img = QtGui.QImage(p.samples, p.width, p.height, p.stride, QtGui.QImage.Format_RGB888)
            pix = QtGui.QPixmap.fromImage(img.copy())
            if len(self._rcache) >= (10 if self._cont() else 4):
                self._rcache.pop(next(iter(self._rcache)))
            self._rcache[key] = pix
        return key, pix

    def _render_cont(self):
        n = len(self._doc)
        sizes = [self._page_size(i) for i in range(n)]
        maxw, maxh = max(w for w, _ in sizes), max(h for _, h in sizes)
        box = self.scroll.viewport().size()
        if self.fit:                                   # «по вікну» у стрічці = за шириною сторінки
            sb = self.scroll.verticalScrollBar().sizeHint().width()     # місце під вертикальну смугу
            fit = min(max(box.width() - 2 * self.MARGIN - sb - 4, 100) / maxw,
                      max(box.height() - 2 * self.MARGIN - 4, 100) / maxh)     # сторінка цілком
            self.scale = self._clamp_scale(fit, maxw, maxh)
        scale = self._clamp_scale(self.scale, maxw, maxh)
        self.scale = scale
        self.view.px_per_pt = scale
        W = round(maxw * scale) + 2 * self.MARGIN
        y = self.MARGIN
        self._layout = []
        for w, h in sizes:
            pw, ph = round(w * scale), round(h * scale)
            self._layout.append(((W - pw) // 2, y, pw, ph))
            y += ph + self.GAP
        self.holder.setFixedSize(W, y - self.GAP + self.MARGIN)
        if len(self._slots) != n:
            for sl in self._slots:
                sl.deleteLater()
            self._slots = []
            for i in range(n):
                sl = _PageSlot(i, self.holder)
                sl.activated.connect(self._activate)
                self._slots.append(sl)
        self.page = min(max(self.page, 0), n - 1)
        self.view.setText("")
        self._place_pages()
        self._update_nav()
        self._paint_visible()
        self._refresh_overlays()
        if self.view.inline_active():
            self.update_inline_editor(self._inline_pt, self._inline_font, self._inline_color)

    def _place_pages(self):
        for i, (x, y, w, h) in enumerate(self._layout):
            if i == self.page:
                self._slots[i].hide()
                self.view.setFixedSize(w, h)            # у одностор. режимі розмір був зафіксований
                self.view.move(x, y)
                self.view.show()
                self.view.raise_()
            else:
                self._slots[i].setGeometry(x, y, w, h)
                self._slots[i].show()

    def _visible_range(self):
        vp = self.scroll.viewport()
        top = self.scroll.verticalScrollBar().value() - vp.height() // 2     # запас у пів екрана
        bottom = self.scroll.verticalScrollBar().value() + vp.height() + vp.height() // 2
        return [i for i, (_x, y, _w, h) in enumerate(self._layout) if y + h >= top and y <= bottom]

    def _paint_visible(self):
        if not self._cont() or len(self._layout) != len(self._slots):
            return
        vis = set(self._visible_range())
        for i, sl in enumerate(self._slots):
            if i == self.page:
                if i in vis or self.view.pixmap() is None or self.view.pixmap().isNull():
                    key, pix = self._page_pix(i, self.scale)
                    if self._view_key != key:
                        self.view.setPixmap(pix)
                        self._view_key = key
                continue
            if i in vis:
                key, pix = self._page_pix(i, self.scale)
                if sl.key != key:
                    sl.setPixmap(pix)
                    sl.key = key
            elif sl.key is not None:
                sl.clear()
                sl.key = None

    def _scroll_to_page(self, n):
        if 0 <= n < len(self._layout):
            self.scroll.verticalScrollBar().setValue(max(self._layout[n][1] - self.MARGIN, 0))

    def _on_scrolled(self):
        if not self._cont():
            return
        self._paint_visible()
        bar = self.scroll.verticalScrollBar()
        mid = bar.value() + self.scroll.viewport().height() // 2
        target = None
        for i, (_x, y, _w, h) in enumerate(self._layout):
            if mid < y + h + self.GAP // 2:
                target = i
                break
        if target is None:
            target = len(self._layout) - 1
        busy = (self.view.inline_active() or self.view._drawing is not None or self.view._obj_drag is not None
                or self.view._sel_start is not None)
        if target is not None and target != self.page and not busy:
            self._activate(target)

    def _activate(self, n):
        """Робить сторінку активною (на ній працюють інструменти редактора)."""
        if not self._cont() or n == self.page or not (0 <= n < len(self._layout)):
            return
        self.page = n
        self.view.setPixmap(QtGui.QPixmap())
        self._view_key = None
        self._place_pages()
        self._refresh_overlays()
        self._paint_visible()
        self._update_nav()
        self.page_changed.emit(n)

    def _render(self):
        wf = self.wf
        if wf is None:
            self._update_nav()
            return self._show_text("Виберіть файл у списку,\nщоб побачити його сторінки.")
        if self._cont():
            return self._render_cont()
        self._hide_slots()
        bw, bh = self._base_size()
        if not (bw and bh):
            self._update_nav()
            return self._show_text(wf.error or self._note or "Для цього типу файлів попередній\nперегляд недоступний.")
        box = self.scroll.viewport().size()
        if self.fit:
            fit = min(max(box.width() - 8, 100) / bw, max(box.height() - 8, 100) / bh)
            self.scale = self._clamp_scale(fit, bw, bh)
        scale = self._clamp_scale(self.scale, bw, bh)
        self.scale = scale
        self.view.px_per_pt = scale
        pix = None
        if self._doc is not None:
            key = (self.page, round(scale, 4), self.rotation)
            pix = self._rcache.get(key)
            if pix is None:
                m = pymupdf.Matrix(scale, scale).prerotate(self.rotation)
                p = self._doc[self.page].get_pixmap(matrix=m, alpha=False)
                img = QtGui.QImage(p.samples, p.width, p.height, p.stride, QtGui.QImage.Format_RGB888)
                pix = QtGui.QPixmap.fromImage(img.copy())
                if len(self._rcache) >= 4:
                    self._rcache.pop(next(iter(self._rcache)))
                self._rcache[key] = pix
        else:
            src = QtGui.QPixmap(wf.path)
            if self.rotation:
                src = src.transformed(QtGui.QTransform().rotate(self.rotation))
            if not src.isNull():
                pix = src.scaled(round(bw * scale), round(bh * scale), QtCore.Qt.IgnoreAspectRatio,
                                 QtCore.Qt.SmoothTransformation)
        self._update_nav()
        if pix is None:
            return self._show_text(wf.error or "Не вдалося показати файл.")
        self.view.setText("")
        self.view.setPixmap(pix)
        self.view.setFixedSize(pix.size())
        self._sync_holder()
        if self.view.inline_active():                  # масштаб змінився - перераховуємо шрифт редактора
            self.update_inline_editor(self._inline_pt, self._inline_font, self._inline_color)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.wf is None or self.fit:
            self._resize_timer.start()          # під час перетягування вікна малюємо один раз, а не на кожен піксель

    def showEvent(self, event):
        super().showEvent(event)
        self._schedule_render()

    def _schedule_render(self):
        """Розмір області перегляду остаточно відомий лише після розкладки."""
        if self.wf is None or self.fit:
            QtCore.QTimer.singleShot(0, self._render)

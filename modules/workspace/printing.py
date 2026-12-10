"""Друк PDF і зображень через системні принтери (QPrinter).

print_files() не показує діалогів і не залежить від робочого простору, тож його
можна перевірити на «принтері» у файл PDF. Діалог вибору принтера - у дії «Друк».
"""
import pymupdf
from PyQt5 import QtCore, QtGui, QtPrintSupport

from modules.pdf_split.split_core import parse_ranges

FIT, ACTUAL = "fit", "actual"
MIN_DPI, MAX_DPI = 150, 400          # межі роздільності рендеру сторінки (пам'ять!)


def page_numbers(text, n_pages):
    """Номери сторінок (з 0) за діапазоном "1-3, 5"; порожній текст - усі."""
    if not (text or "").strip():
        return list(range(n_pages))
    out = []
    for a, b in parse_ranges(text, n_pages):
        out.extend(range(a - 1, b))
    return out


def render_image(page, dpi):
    """Сторінка PyMuPDF -> QImage (RGB)."""
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    img = QtGui.QImage(pix.samples, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888)
    return img.copy()                # відв'язуємо від буфера pix


def target_rect(page_pt, area, res, mode=FIT, rotated=False):
    """Куди малювати сторінку на аркуші: area - QRectF області друку (у пікселях
    принтера), res - роздільність принтера. Повертає QRectF по центру області."""
    w_pt, h_pt = page_pt
    if rotated:
        w_pt, h_pt = h_pt, w_pt
    w, h = w_pt * res / 72.0, h_pt * res / 72.0
    k = 1.0 if mode == ACTUAL else min(area.width() / w, area.height() / h)
    w, h = w * k, h * k
    return QtCore.QRectF(area.x() + (area.width() - w) / 2, area.y() + (area.height() - h) / 2, w, h)


def print_files(printer, paths, pages_text="", mode=FIT, auto_rotate=True,
                progress=None, cancelled=lambda: False):
    """Друкує файли одним завданням. Повертає кількість надрукованих сторінок.
    progress(done, total) - за бажанням; cancelled() - перервати друк."""
    docs = []
    try:
        plan = []
        for path in paths:
            doc = pymupdf.open(path)
            docs.append(doc)
            nums = page_numbers(pages_text, len(doc)) if doc.is_pdf else list(range(len(doc)))
            plan.extend((doc, n) for n in nums)
        if not plan:
            return 0
        reps = 1 if printer.supportsMultipleCopies() else max(1, printer.copyCount())
        total = len(plan) * reps
        res = printer.resolution() or 300
        dpi = max(MIN_DPI, min(MAX_DPI, res))
        painter = QtGui.QPainter()
        if not painter.begin(printer):
            raise RuntimeError("Не вдалося розпочати друк (принтер недоступний?).")
        done = 0
        try:
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            first = True
            for _ in range(reps):
                for doc, n in plan:
                    if cancelled():
                        printer.abort()
                        return done
                    if not first and not printer.newPage():
                        raise RuntimeError("Принтер перервав друк.")
                    first = False
                    page = doc[n]
                    r = page.rect
                    area = printer.pageRect(QtPrintSupport.QPrinter.DevicePixel)
                    area = QtCore.QRectF(0, 0, area.width(), area.height())
                    rotated = auto_rotate and (r.width > r.height) != (area.width() > area.height())
                    img = render_image(page, dpi)
                    if rotated:
                        img = img.transformed(QtGui.QTransform().rotate(90))
                    painter.drawImage(target_rect((r.width, r.height), area, res, mode, rotated), img)
                    done += 1
                    if progress:
                        progress(done, total)
        finally:
            painter.end()
        return done
    finally:
        for d in docs:
            d.close()

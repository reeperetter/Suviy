"""Модель робочого простору: єдиний список файлів, з яким працюють усі дії."""
import os
from dataclasses import dataclass

import pymupdf
from PyQt5 import QtCore

PDF_EXT = {".pdf"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".gif"}
OFFICE_EXT = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".rtf"}
TEXT_EXT = {".txt", ".md", ".html", ".htm", ".csv"}
ALL_EXT = PDF_EXT | IMAGE_EXT | OFFICE_EXT | TEXT_EXT

KIND_PDF, KIND_IMAGE, KIND_OFFICE, KIND_TEXT, KIND_OTHER = "pdf", "image", "office", "text", "other"


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in PDF_EXT:
        return KIND_PDF
    if ext in IMAGE_EXT:
        return KIND_IMAGE
    if ext in OFFICE_EXT:
        return KIND_OFFICE
    if ext in TEXT_EXT:
        return KIND_TEXT
    return KIND_OTHER


@dataclass
class WorkFile:
    path: str
    kind: str
    size: int = 0
    pages: int = 0            # лише для PDF
    origin: str = "added"     # added | scan | result
    note: str = ""            # напр. "стиснення"
    error: str = ""

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def is_pdf(self):
        return self.kind == KIND_PDF


def probe(path, origin="added", note=""):
    """Відкриває файл настільки, щоб знати тип, розмір і кількість сторінок."""
    wf = WorkFile(path=os.path.abspath(path), kind=kind_of(path), origin=origin, note=note)
    try:
        wf.size = os.path.getsize(path)
        if wf.is_pdf:
            with pymupdf.open(path) as doc:
                if doc.needs_pass:
                    wf.error = "Файл захищено паролем"
                wf.pages = len(doc)
    except Exception as e:
        wf.error = f"Не вдалося відкрити: {e}"
    return wf


class WorkspaceModel(QtCore.QObject):
    """Список файлів. Будь-яка зміна сповіщається сигналом changed."""
    changed = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.files = []

    def paths(self):
        return [f.path for f in self.files]

    def add_paths(self, paths, origin="added", note=""):
        """Додає файли; дублікати й непідтримувані типи пропускає.
        -> список справді доданих WorkFile."""
        have = set(os.path.normcase(p) for p in self.paths())
        added = []
        for p in paths:
            if not p or not os.path.isfile(p):
                continue
            if os.path.splitext(p)[1].lower() not in ALL_EXT:
                continue
            if os.path.normcase(os.path.abspath(p)) in have:
                continue
            wf = probe(p, origin, note)
            self.files.append(wf)
            have.add(os.path.normcase(wf.path))
            added.append(wf)
        if added:
            self.changed.emit()
        return added

    def add_folder(self, folder):
        found = []
        for root, _dirs, names in os.walk(folder):
            for n in sorted(names):
                found.append(os.path.join(root, n))
        return self.add_paths(found)

    def remove(self, rows):
        for r in sorted(set(rows), reverse=True):
            if 0 <= r < len(self.files):
                del self.files[r]
        self.changed.emit()

    def move(self, rows, delta):
        rows = sorted(rows)
        if not rows or (delta < 0 and rows[0] == 0) or (delta > 0 and rows[-1] == len(self.files) - 1):
            return [r for r in rows]
        for r in (reversed(rows) if delta > 0 else rows):
            self.files[r], self.files[r + delta] = self.files[r + delta], self.files[r]
        self.changed.emit()
        return [r + delta for r in rows]

    def clear(self):
        self.files.clear()
        self.changed.emit()

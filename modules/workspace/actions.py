"""Дії над файлами робочого простору.

Кожна дія знає, до яких файлів вона застосовна (accepts), має власну панель
параметрів і метод run(), що створює НОВІ файли поруч з оригіналами.
"""
import logging
import os
import time
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Callable

import pymupdf
from PyQt5 import QtCore, QtGui, QtWidgets

from modules.common.crashlog import logger
from modules.common.outputs import resolve_output_path
from modules.pdf_compressor.compressor_core import (
    COMPRESSION_PRESETS, DEFAULT_PRESET_KEY, compress_pdf_file, format_size)
from modules.pdf_merge.merge_core import merge_pdfs
from modules.pdf_split.split_core import (
    MODE_BOOKMARKS, MODE_EACH, MODE_EVERY_N, MODE_RANGES, parse_ranges, split_pdf)
from modules.pdf_convert import converters as cv
from modules.pdf_translator.images_pdf import images_to_pdf
from modules.workspace.files import KIND_IMAGE, KIND_OFFICE, KIND_PDF, KIND_TEXT
from modules.workspace import fonts, ops, printing
from modules.workspace.editor_model import EditSession, is_global, is_shape, is_text, kind_of
from ui_icons import action_icon, set_icon
from modules.workspace.ops import crop_pdf, rotate_pdf


@dataclass
class RunContext:
    files: list                       # [WorkFile]
    options: dict
    out_dir: str = ""                 # "" = поруч з оригіналом
    log: Callable = lambda msg: None
    progress: Callable = lambda i, n: None
    cancel: threading.Event = field(default_factory=threading.Event)
    used: set = field(default_factory=set)

    def target_dir(self, src):
        d = self.out_dir or os.path.dirname(src)
        os.makedirs(d, exist_ok=True)
        return d

    def out_path(self, src, suffix, ext=None):
        name = os.path.basename(src)
        if ext is not None:
            name = os.path.splitext(name)[0] + ext
        return resolve_output_path(self.target_dir(src), name, suffix, self.used, False)


class Action:
    id = ""
    title = ""
    group = ""
    icon = ""
    hint = ""
    suffix = ""

    def accepts(self, files):
        """None - підходить; інакше текст причини, чому ні."""
        return None

    def attach_preview(self, preview):
        """Дія вибрана: може підключитись до перегляду (рамка, поворот)."""

    def detach_preview(self, preview):
        """Дію знято: прибрати все, що вона додала до перегляду."""

    def build_options(self, parent):
        return None

    def options(self):
        return {}

    def prepare(self, parent, options):
        """Виконується в потоці інтерфейсу ПЕРЕД запуском (діалоги встановлення
        компонентів тощо). False - запуск скасовано."""
        return True

    def run(self, ctx):
        raise NotImplementedError


def _only_pdf(files, minimum=1):
    if not files:
        return "Немає файлів"
    if any(not f.is_pdf for f in files):
        return "Потрібні лише PDF"
    if any(f.error for f in files):
        return "Є файли з помилкою (пароль або пошкодження)"
    if len(files) < minimum:
        return f"Потрібно щонайменше {minimum} PDF"
    return None


class CompressAction(Action):
    id = "compress"
    title = "Стиснути"
    group = "Вигляд і формат"
    icon = "compress"
    hint = "Зменшує розмір PDF перекодуванням зображень (скани, фото)."
    suffix = "_compressed"

    def accepts(self, files):
        return _only_pdf(files)

    def build_options(self, parent):
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QFormLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.combo = QtWidgets.QComboBox()
        for key, p in COMPRESSION_PRESETS.items():
            self.combo.addItem(p["label"], key)
        self.combo.setCurrentIndex(max(self.combo.findData(DEFAULT_PRESET_KEY), 0))
        lay.addRow("Рівень стиснення:", self.combo)
        return w

    def options(self):
        return {"preset": self.combo.currentData()}

    def run(self, ctx):
        p = COMPRESSION_PRESETS[ctx.options["preset"]]
        outs = []
        for i, f in enumerate(ctx.files, 1):
            if ctx.cancel.is_set():
                break
            out = ctx.out_path(f.path, self.suffix)
            try:
                before, after = compress_pdf_file(
                    f.path, out, max_dpi=p["max_dpi"], jpeg_quality=p["jpeg_quality"])
                saved = (1 - after / before) * 100 if before else 0
                ctx.log(f"{f.name}: {format_size(before)} → {format_size(after)} (−{saved:.0f}%)")
                outs.append(out)
            except Exception as e:
                ctx.log(f"[ПОМИЛКА] {f.name}: {e}")
            ctx.progress(i, len(ctx.files))
        return outs


class MergeAction(Action):
    id = "merge"
    title = "Об'єднати"
    group = "Сторінки"
    icon = "merge"
    hint = "Склеює вибрані PDF в один у порядку списку (порядок можна змінити стрілками)."
    suffix = "_merged"

    def accepts(self, files):
        return _only_pdf(files, 2)

    def build_options(self, parent):
        self.chk = QtWidgets.QCheckBox("Додати закладки з назвами файлів")
        self.chk.setChecked(True)
        return self.chk

    def options(self):
        return {"bookmarks": self.chk.isChecked()}

    def run(self, ctx):
        out = ctx.out_path(ctx.files[0].path, self.suffix)
        pages = merge_pdfs([f.path for f in ctx.files], out,
                           bookmarks=ctx.options["bookmarks"],
                           progress_cb=ctx.progress, cancel_event=ctx.cancel)
        ctx.log(f"Об'єднано {len(ctx.files)} файлів, {pages} стор. → {os.path.basename(out)}")
        return [out]


class SplitAction(Action):
    id = "split"
    title = "Розділити"
    group = "Сторінки"
    icon = "split"
    hint = "Розбиває PDF на частини: по сторінках, по N, за діапазонами чи закладками."
    suffix = ""

    def accepts(self, files):
        return _only_pdf(files)

    def build_options(self, parent):
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QFormLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.mode = QtWidgets.QComboBox()
        for title, key in (("Кожна сторінка окремо", MODE_EACH), ("По N сторінок", MODE_EVERY_N),
                           ("За діапазонами", MODE_RANGES), ("За закладками верхнього рівня", MODE_BOOKMARKS)):
            self.mode.addItem(title, key)
        self.n = QtWidgets.QSpinBox()
        self.n.setRange(1, 10000)
        self.n.setValue(10)
        self.ranges = QtWidgets.QLineEdit()
        self.ranges.setPlaceholderText("1-3, 5, 7-9")
        lay.addRow("Режим:", self.mode)
        lay.addRow("N:", self.n)
        lay.addRow("Діапазони:", self.ranges)

        def sync():
            m = self.mode.currentData()
            self.n.setEnabled(m == MODE_EVERY_N)
            self.ranges.setEnabled(m == MODE_RANGES)
        self.mode.currentIndexChanged.connect(sync)
        sync()
        return w

    def options(self):
        m = self.mode.currentData()
        param = self.n.value() if m == MODE_EVERY_N else self.ranges.text() if m == MODE_RANGES else None
        if m == MODE_RANGES and not (param or "").strip():
            raise ValueError("Вкажіть діапазони, наприклад: 1-3, 5.")
        return {"mode": m, "param": param}

    def run(self, ctx):
        outs = []
        for i, f in enumerate(ctx.files, 1):
            if ctx.cancel.is_set():
                break
            stem = os.path.splitext(f.name)[0]
            out_dir = os.path.join(ctx.out_dir or os.path.dirname(f.path), f"{stem}_частини")
            try:
                os.makedirs(out_dir, exist_ok=True)
                created, skipped = split_pdf(f.path, out_dir, ctx.options["mode"], ctx.options["param"],
                                             skip_existing=False, cancel_event=ctx.cancel)
                ctx.log(f"{f.name} → {len(created)} файл(ів) у «{os.path.basename(out_dir)}»")
                outs.extend(created)
            except Exception as e:
                ctx.log(f"[ПОМИЛКА] {f.name}: {e}")
            ctx.progress(i, len(ctx.files))
        return outs


class RotateAction(Action):
    id = "rotate"
    title = "Повернути"
    group = "Сторінки"
    icon = "rotate"
    hint = "Повертає сторінки; результат одразу видно на перегляді."
    suffix = "_rotated"

    def accepts(self, files):
        return _only_pdf(files)

    def attach_preview(self, preview):
        self._preview = preview

    def detach_preview(self, preview):
        preview.set_rotation(0)
        self._preview = None

    def build_options(self, parent):
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QFormLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.angle = QtWidgets.QComboBox()
        for title, deg in (("90° за годинниковою", 90), ("180°", 180), ("90° проти годинникової", 270)):
            self.angle.addItem(title, deg)
        self.scope = QtWidgets.QComboBox()
        for title, key in (("Усі сторінки", "all"), ("Непарні сторінки", "odd"),
                           ("Парні сторінки", "even"), ("Діапазон", "range")):
            self.scope.addItem(title, key)
        self.range = QtWidgets.QLineEdit()
        self.range.setPlaceholderText("1-3, 5")
        lay.addRow("Кут:", self.angle)
        lay.addRow("Сторінки:", self.scope)
        lay.addRow("Діапазон:", self.range)

        def sync(*_):
            self.range.setEnabled(self.scope.currentData() == "range")
            if getattr(self, "_preview", None) is not None:
                self._preview.set_rotation(self.angle.currentData())
        self.angle.currentIndexChanged.connect(sync)
        self.scope.currentIndexChanged.connect(sync)
        sync()
        return w

    def options(self):
        scope = self.scope.currentData()
        text = self.range.text()
        if scope == "range" and not text.strip():
            raise ValueError("Вкажіть діапазон сторінок, наприклад: 1-3, 5.")
        return {"angle": self.angle.currentData(), "scope": scope, "range": text}

    def run(self, ctx):
        outs = []
        o = ctx.options
        for i, f in enumerate(ctx.files, 1):
            if ctx.cancel.is_set():
                break
            out = ctx.out_path(f.path, self.suffix)
            try:
                if o["scope"] == "all":
                    pages = None
                elif o["scope"] == "odd":
                    pages = set(range(0, f.pages, 2))
                elif o["scope"] == "even":
                    pages = set(range(1, f.pages, 2))
                else:
                    pages = {n - 1 for a, b in parse_ranges(o["range"], f.pages) for n in range(a, b + 1)}
                n = rotate_pdf(f.path, out, o["angle"], pages)
                ctx.log(f"{f.name}: повернуто сторінок {n} → {os.path.basename(out)}")
                outs.append(out)
            except Exception as e:
                ctx.log(f"[ПОМИЛКА] {f.name}: {e}")
            ctx.progress(i, len(ctx.files))
        return outs


class CropAction(Action):
    id = "crop"
    title = "Обрізати"
    group = "Вигляд і формат"
    icon = "crop"
    hint = ("Намалюйте рамку на перегляді (її можна рухати й тягнути за кути та краї). "
            "Усе поза рамкою буде обрізано на всіх сторінках вибраних файлів.")
    suffix = "_cropped"

    def accepts(self, files):
        return _only_pdf(files)

    def attach_preview(self, preview):
        self._preview = preview
        preview.set_crop_mode(True)

    def detach_preview(self, preview):
        preview.set_crop_mode(False)
        self._preview = None

    def build_options(self, parent):
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.info = QtWidgets.QLabel("Рамку ще не задано.")
        reset = QtWidgets.QPushButton("Скинути рамку")
        reset.setObjectName("BtnSecondary")
        set_icon(reset, "clear")
        reset.clicked.connect(lambda: self._preview.clear_crop())
        lay.addWidget(self.info, 1)
        lay.addWidget(reset)

        def changed(frame):
            if frame is None:
                self.info.setText("Рамку ще не задано.")
            else:
                x0, y0, x1, y1 = frame
                self.info.setText(f"Зберігається {(x1 - x0) * 100:.0f}% ширини і {(y1 - y0) * 100:.0f}% висоти сторінки.")
        self._preview.view.frame_changed.connect(changed)
        return w

    def options(self):
        frame = self._preview.crop_frame() if getattr(self, "_preview", None) else None
        if frame is None:
            raise ValueError("Спочатку намалюйте рамку обрізки на перегляді сторінки.")
        return {"frame": frame}

    def run(self, ctx):
        outs = []
        for i, f in enumerate(ctx.files, 1):
            if ctx.cancel.is_set():
                break
            out = ctx.out_path(f.path, self.suffix)
            try:
                crop_pdf(f.path, out, ctx.options["frame"])
                ctx.log(f"{f.name}: обрізано → {os.path.basename(out)}")
                outs.append(out)
            except Exception as e:
                ctx.log(f"[ПОМИЛКА] {f.name}: {e}")
            ctx.progress(i, len(ctx.files))
        return outs


# Цільовий формат -> (підпис, розширення результату)
CONVERT_TARGETS = {
    "pdf": ("PDF", ".pdf"),
    "docx": ("Word (DOCX)", ".docx"),
    "pptx": ("PowerPoint (PPTX)", ".pptx"),
    "xlsx": ("Excel (XLSX)", ".xlsx"),
    "txt": ("Текст (TXT)", ".txt"),
    "png": ("Зображення PNG (кожна сторінка)", ""),
    "jpg": ("Зображення JPG (кожна сторінка)", ""),
}
_IMAGE_TARGETS = ("png", "jpg")


def convert_targets_for(wf):
    """Формати, у які можна перетворити файл."""
    if wf.kind == KIND_PDF:
        return ["docx", "pptx", "xlsx", "txt", "png", "jpg"]
    ext = os.path.splitext(wf.path)[1].lower()
    if wf.kind in (KIND_IMAGE, KIND_OFFICE):
        return ["pdf"]
    if wf.kind == KIND_TEXT and ext in (".txt", ".md", ".csv"):
        return ["pdf"]
    return []


class ConvertAction(Action):
    id = "convert"
    title = "Конвертувати"
    group = "Вигляд і формат"
    icon = "convert"
    hint = ("PDF ↔ Word/PowerPoint/Excel/текст/зображення; зображення, документи Office "
            "і текст → PDF.")

    def __init__(self):
        self._targets = []

    def accepts(self, files):
        if not files:
            return "Немає файлів"
        if any(f.error for f in files):
            return "Є файли з помилкою (пароль або пошкодження)"
        if not self.common_targets(files):
            return "Для цих файлів немає спільного формату (або тип не підтримується)"
        return None

    @staticmethod
    def common_targets(files):
        common = None
        for f in files:
            t = convert_targets_for(f)
            common = t if common is None else [x for x in common if x in t]
        return common or []

    def build_options(self, parent):
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QFormLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.target_combo = QtWidgets.QComboBox()
        self.dpi_combo = QtWidgets.QComboBox()
        for v, t in ((100, "100 (чернетка)"), (150, "150 (екран)"), (200, "200 (добра)"), (300, "300 (друк)")):
            self.dpi_combo.addItem(t, v)
        self.dpi_combo.setCurrentIndex(2)
        self.combine = QtWidgets.QCheckBox("Усі зображення в один PDF (порядок зі списку)")
        self.combine.setChecked(True)
        self.fit_combo = QtWidgets.QComboBox()
        for key, text in (("width", "Вписати по ширині (рекомендовано)"), ("height", "Вписати по висоті"),
                          ("page", "Вписати на одну сторінку"), ("none", "Як у файлі (може різати по стовпцях)")):
            self.fit_combo.addItem(text, key)
        self.orient_combo = QtWidgets.QComboBox()
        for key, text in (("auto", "Як у файлі"), ("portrait", "Книжкова"), ("landscape", "Альбомна")):
            self.orient_combo.addItem(text, key)
        self.target_combo.currentIndexChanged.connect(self._sync_visibility)
        lay.addRow("Конвертувати в:", self.target_combo)
        self.dpi_label = QtWidgets.QLabel("Якість (DPI):")
        lay.addRow(self.dpi_label, self.dpi_combo)
        lay.addRow("", self.combine)
        self.fit_label = QtWidgets.QLabel("Таблиця на сторінці:")
        self.orient_label = QtWidgets.QLabel("Орієнтація сторінки:")
        lay.addRow(self.fit_label, self.fit_combo)
        lay.addRow(self.orient_label, self.orient_combo)
        self._form = lay
        self._files = []
        return w

    def refresh(self, files):
        """Список формату залежить від вибраних файлів."""
        if not hasattr(self, "target_combo"):
            return
        self._files = files
        keep = self.target_combo.currentData()
        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        for key in self.common_targets(files):
            self.target_combo.addItem(CONVERT_TARGETS[key][0], key)
        self.target_combo.setCurrentIndex(max(self.target_combo.findData(keep), 0))
        self.target_combo.blockSignals(False)
        self._sync_visibility()

    def _sync_visibility(self):
        t = self.target_combo.currentData()
        show_dpi = t in _IMAGE_TARGETS or t == "pptx"
        self.dpi_combo.setVisible(show_dpi)
        self.dpi_label.setVisible(show_dpi)
        many_images = t == "pdf" and sum(f.kind == KIND_IMAGE for f in self._files) > 1 \
            and all(f.kind == KIND_IMAGE for f in self._files)
        self.combine.setVisible(many_images)
        sheets = t == "pdf" and any(os.path.splitext(f.path)[1].lower() in cv.SHEET_EXT for f in self._files)
        for w in (self.fit_label, self.fit_combo, self.orient_label, self.orient_combo):
            w.setVisible(sheets)

    def options(self):
        t = self.target_combo.currentData()
        if not t:
            raise ValueError("Немає доступного формату для вибраних файлів.")
        return {"target": t, "dpi": self.dpi_combo.currentData(),
                "combine": not self.combine.isHidden() and self.combine.isChecked(),
                "fit": self.fit_combo.currentData(), "orientation": self.orient_combo.currentData()}

    @staticmethod
    def convert_one(f, target, out, dpi, fit="width", orientation="auto"):
        """Одна конвертація; повертає список створених файлів."""
        if target == "pdf":
            ext = os.path.splitext(f.path)[1].lower()
            if f.kind == KIND_IMAGE:
                images_to_pdf([f.path], out)
                return [out]
            if f.kind == KIND_TEXT and ext in (".txt", ".md"):
                return cv.txt_to_pdf(f.path, out)
            return cv.office_to_pdf(f.path, out, fit=fit, orientation=orientation)
        if target == "docx":
            return cv.pdf_to_docx(f.path, out)
        if target == "xlsx":
            return cv.pdf_to_xlsx(f.path, out)
        if target == "pptx":
            return cv.pdf_to_pptx(f.path, out, dpi=dpi)
        if target == "txt":
            return cv.pdf_to_txt(f.path, out)
        return cv.pdf_to_images(f.path, out, fmt=target, dpi=dpi)

    def run(self, ctx):
        target, dpi = ctx.options["target"], ctx.options["dpi"]
        ext = CONVERT_TARGETS[target][1]
        outs = []
        if target == "pdf" and ctx.options.get("combine") and len(ctx.files) > 1:
            out = ctx.out_path(ctx.files[0].path, "_зібране", ".pdf")
            try:
                images_to_pdf([f.path for f in ctx.files], out, log_fn=None,
                              progress_fn=ctx.progress, cancel_event=ctx.cancel)
                ctx.log(f"{len(ctx.files)} зображень → {os.path.basename(out)}")
                outs.append(out)
            except Exception as e:
                ctx.log(f"[ПОМИЛКА] {e}")
            return outs
        for i, f in enumerate(ctx.files, 1):
            if ctx.cancel.is_set():
                break
            try:
                if target in _IMAGE_TARGETS:
                    folder = ctx.out_path(f.path, "_зображення", "")
                    os.makedirs(folder, exist_ok=True)
                    out = os.path.join(folder, os.path.splitext(f.name)[0])
                else:
                    out = ctx.out_path(f.path, "", ext)
                made = self.convert_one(f, target, out, dpi, ctx.options.get("fit", "width"),
                                        ctx.options.get("orientation", "auto"))
                ctx.log(f"{f.name}: створено {len(made)} файл(ів)"
                        + (f" → {os.path.basename(made[0])}" if len(made) == 1 else ""))
                outs.extend(made)
            except Exception as e:
                ctx.log(f"[ПОМИЛКА] {f.name}: {e}")
            ctx.progress(i, len(ctx.files))
        return outs


def run_pdf_pipeline(ctx, make_searchable, translate_targets, lang, dewarp, text_formats,
                     original_text, max_dpi, glossary=None):
    """Спільний цикл OCR/перекладу: обробляє кожен PDF у тимчасовій теці, а
    результати переносить під унікальними іменами через ctx.out_path."""
    from modules.pdf_translator.pdf_pipeline import ProcessingCancelled, process_pdf
    total_pages = sum(max(f.pages, 1) for f in ctx.files)
    done_pages = 0
    outs = []
    for f in ctx.files:
        if ctx.cancel.is_set():
            break
        n_file = max(f.pages, 1)
        tmp = tempfile.mkdtemp(prefix="pdfm_proc_")

        def page_cb(page_num, _n, base=done_pages):
            ctx.progress(base + page_num, total_pages)

        try:
            logger.info("Обробка %s", f.name)
            saved, _low = process_pdf(
                f.path, tmp, max_dpi, make_searchable, list(translate_targets), None,
                ctx.log, ctx.cancel, export_text_formats=text_formats,
                export_original_text=original_text, page_progress_fn=page_cb,
                source_lang=lang, dewarp=dewarp, glossary=glossary or set())
            stem = os.path.splitext(f.name)[0]
            for s in saved:
                s_stem, ext = os.path.splitext(os.path.basename(s))
                suffix = s_stem[len(stem):] if s_stem.startswith(stem) else "_" + s_stem
                dest = ctx.out_path(f.path, suffix, ext)
                shutil.move(s, dest)
                outs.append(dest)
            ctx.log(f"{f.name}: готово")
        except ProcessingCancelled:
            ctx.log("Скасовано.")
            break
        except Exception as e:
            ctx.log(f"[ПОМИЛКА] {f.name}: {e}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        done_pages += n_file
        ctx.progress(done_pages, total_pages)
    return outs


class OcrAction(Action):
    id = "ocr"
    title = "Розпізнати текст"
    group = "Текст"
    icon = "ocr"
    hint = ("OCR: робить зі скану PDF із виділюваним текстом (текстовий шар). "
            "За бажанням додатково зберігає текст у DOCX/TXT.")
    suffix = "_searchable"
    MAX_DPI = 600

    def accepts(self, files):
        return _only_pdf(files)

    def build_options(self, parent):
        from modules.pdf_translator.languages import LANGUAGES
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QFormLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.lang = QtWidgets.QComboBox()
        self.lang.addItem("Автовизначення", "auto")
        self.lang.addItem("Українська + Англійська (змішаний)", "ukr+eng")
        for lang in LANGUAGES:
            self.lang.addItem(lang.name, lang.tess)
        lay.addRow("Мова оригіналу:", self.lang)
        self.dewarp = QtWidgets.QCheckBox("Виправляти викривлення сторінки")
        lay.addRow("", self.dewarp)
        row = QtWidgets.QHBoxLayout()
        self.chk_docx = QtWidgets.QCheckBox("DOCX")
        self.chk_txt = QtWidgets.QCheckBox("TXT")
        row.addWidget(self.chk_docx)
        row.addWidget(self.chk_txt)
        row.addStretch()
        lay.addRow("Текст окремо:", row)
        return w

    def options(self):
        formats = set()
        if self.chk_docx.isChecked():
            formats.add("docx")
        if self.chk_txt.isChecked():
            formats.add("txt")
        return {"lang": self.lang.currentData(), "dewarp": self.dewarp.isChecked(),
                "text_formats": formats}

    def prepare(self, parent, options):
        from modules.pdf_translator.dewarp import _lazy_import_cv2
        from modules.pdf_translator.tesseract_installer import (
            ensure_language_data, ensure_tesseract_available)
        if not ensure_tesseract_available(parent):
            return False
        if not ensure_language_data(parent, options["lang"]):
            return False
        if options["dewarp"]:
            try:
                _lazy_import_cv2()
            except Exception:
                options["dewarp"] = False
                ans = QtWidgets.QMessageBox.warning(
                    parent, "Випрямлення недоступне",
                    "Не вдалося увімкнути випрямлення сторінки.\n\nПродовжити без нього?",
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel)
                return ans == QtWidgets.QMessageBox.Yes
        return True

    def run(self, ctx):
        o = ctx.options
        return run_pdf_pipeline(
            ctx, make_searchable=True, translate_targets=[], lang=o["lang"], dewarp=o["dewarp"],
            text_formats=o["text_formats"], original_text=True, max_dpi=self.MAX_DPI)


class TranslateAction(Action):
    id = "translate"
    title = "Перекласти"
    group = "Текст"
    icon = "translate"
    hint = ("Офлайн-переклад PDF зі збереженням макета (скан розпізнається автоматично). "
            "Один результат на кожну мову: <ім'я>_<мова>.pdf.")
    MAX_DPI = 600

    def accepts(self, files):
        return _only_pdf(files)

    def build_options(self, parent):
        from modules.common.settings import app_settings
        from modules.pdf_translator.languages import BY_ISO, LANGUAGES
        st = app_settings()
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QFormLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.src = QtWidgets.QComboBox()
        self.src.addItem("Автовизначення", "auto")
        self.src.addItem("Українська + Англійська (змішаний)", "ukr+eng")
        for lang in LANGUAGES:
            self.src.addItem(lang.name, lang.tess)
        lay.addRow("Мова оригіналу:", self.src)
        row = QtWidgets.QHBoxLayout()
        self.chk = {}
        for iso, label, default in (("uk", "Українська", True), ("ru", "Російська", False),
                                    ("en", "Англійська", False)):
            c = QtWidgets.QCheckBox(label)
            c.setChecked(st.value(f"workspace/translate/{iso}", default, type=bool))
            self.chk[iso] = c
            row.addWidget(c)
        row.addStretch()
        lay.addRow("Перекласти на:", row)
        saved = str(st.value("workspace/translate/extra", "") or "")
        self.extra = [c for c in saved.split(",") if c in BY_ISO]
        self.btn_extra = QtWidgets.QPushButton()
        self.btn_extra.setObjectName("BtnSecondary")
        set_icon(self.btn_extra, "translate")
        self.btn_extra.clicked.connect(self._choose_extra)
        self.btn_glossary = QtWidgets.QPushButton("Глосарій (не перекладати)…")
        self.btn_glossary.setObjectName("BtnSecondary")
        set_icon(self.btn_glossary, "doc")
        self.btn_glossary.clicked.connect(self._edit_glossary)
        brow = QtWidgets.QHBoxLayout()
        brow.addWidget(self.btn_extra)
        brow.addWidget(self.btn_glossary)
        brow.addStretch()
        lay.addRow("", brow)
        self._update_extra_button()
        trow = QtWidgets.QHBoxLayout()
        self.chk_docx = QtWidgets.QCheckBox("DOCX")
        self.chk_txt = QtWidgets.QCheckBox("TXT")
        trow.addWidget(self.chk_docx)
        trow.addWidget(self.chk_txt)
        trow.addStretch()
        lay.addRow("Текст окремо:", trow)
        return w

    def _update_extra_button(self):
        n = len(self.extra)
        self.btn_extra.setText("Інші мови…" if not n else f"Інші мови: {n}…")

    def _choose_extra(self):
        from PyQt5 import QtCore
        from modules.pdf_translator.languages import LANGUAGES, MAIN_TARGETS
        dlg = QtWidgets.QDialog(self.btn_extra)
        dlg.setWindowTitle("Інші мови перекладу")
        lay = QtWidgets.QVBoxLayout(dlg)
        lst = QtWidgets.QListWidget()
        for lang in LANGUAGES:
            if lang.iso in MAIN_TARGETS:
                continue
            item = QtWidgets.QListWidgetItem(lang.name)
            item.setData(QtCore.Qt.UserRole, lang.iso)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if lang.iso in self.extra else QtCore.Qt.Unchecked)
            lst.addItem(item)
        lay.addWidget(lst)
        box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        lay.addWidget(box)
        dlg.resize(300, 420)
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            self.extra = [lst.item(i).data(QtCore.Qt.UserRole) for i in range(lst.count())
                          if lst.item(i).checkState() == QtCore.Qt.Checked]
            self._update_extra_button()

    @staticmethod
    def glossary_terms():
        from modules.common.settings import app_settings
        text = str(app_settings().value("glossary_terms", "") or "")
        return {t.strip().lower() for t in text.splitlines() if t.strip()}

    def _edit_glossary(self):
        from modules.common.settings import app_settings
        dlg = QtWidgets.QDialog(self.btn_glossary)
        dlg.setWindowTitle("Глосарій - терміни, які не перекладати")
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.addWidget(QtWidgets.QLabel("По одному терміну на рядок (без урахування регістру)."))
        edit = QtWidgets.QPlainTextEdit()
        edit.setPlainText("\n".join(sorted(self.glossary_terms())))
        lay.addWidget(edit)
        box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        lay.addWidget(box)
        dlg.resize(400, 300)
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            terms = sorted({ln.strip().lower() for ln in edit.toPlainText().splitlines() if ln.strip()})
            app_settings().setValue("glossary_terms", "\n".join(terms))

    def options(self):
        from modules.common.settings import app_settings
        targets = [iso for iso, c in self.chk.items() if c.isChecked()]
        targets += [c for c in self.extra if c not in targets]
        if not targets:
            raise ValueError("Виберіть хоча б одну мову перекладу.")
        st = app_settings()
        for iso, c in self.chk.items():
            st.setValue(f"workspace/translate/{iso}", c.isChecked())
        st.setValue("workspace/translate/extra", ",".join(self.extra))
        formats = {fmt for fmt, c in (("docx", self.chk_docx), ("txt", self.chk_txt)) if c.isChecked()}
        return {"targets": targets, "lang": self.src.currentData(), "text_formats": formats}

    def prepare(self, parent, options):
        from modules.pdf_translator.nllb_installer import ensure_translation_model
        from modules.pdf_translator.tesseract_installer import (
            ensure_language_data, ensure_tesseract_available)
        return (ensure_tesseract_available(parent)
                and ensure_language_data(parent, options["lang"])
                and ensure_translation_model(parent))

    def run(self, ctx):
        o = ctx.options
        return run_pdf_pipeline(
            ctx, make_searchable=False, translate_targets=o["targets"], lang=o["lang"],
            dewarp=False, text_formats=o["text_formats"], original_text=False,
            max_dpi=self.MAX_DPI, glossary=self.glossary_terms())


class EditTextAction(Action):
    id = "edit"
    title = "Редактор PDF"
    group = "Текст"
    icon = "edit"
    hint = ("Клацніть на текст у перегляді, виправте його праворуч і натисніть «Застосувати» - "
            "правка одразу видна. Виправлений текст можна перетягувати й змінювати йому розмір "
            "рамкою; Ctrl+Z / Ctrl+Y - скасувати й повторити. «Виконати» збереже новий PDF. "
            "Шрифт підбирається найближчий до оригіналу.")
    suffix = "_ред"

    def __init__(self):
        self.preview = None
        self.src = None
        self.work = None
        self.session = EditSession()
        self.regions = []
        self.sel = -1
        self.sel_edit = -1        # індекс вибраної правки (об'єкта) у session.edits
        self.obj_map = []         # індекси правок поточної сторінки в порядку рамок на перегляді
        self._keep_object = False  # під час перебудови зберігати вибраний об'єкт
        self._shortcuts = []
        self._tmp_dir = None
        self.matches = []
        self.match_idx = -1

    @property
    def edits(self):
        return self.session.edits

    def accepts(self, files):
        reason = _only_pdf(files)
        if reason:
            return reason
        if len(files) != 1:
            return "Для редагування тексту виберіть один PDF"
        return None

    # --- життєвий цикл перегляду -------------------------------------------
    def attach_preview(self, preview):
        self.preview = preview
        self._ensure_search_bar()
        preview.set_top_bar(self.search_bar)
        preview.set_pick_mode(True)
        preview.region_picked.connect(self._picked)
        preview.object_selected.connect(self._object_selected)
        preview.object_activated.connect(self._object_activated)
        preview.inline_committed.connect(self.apply_edit)
        preview.inline_cancelled.connect(self._hide_inline)
        preview.object_moved.connect(self._object_moved)
        preview.place_requested.connect(self._place_text)
        preview.shape_finished.connect(self._shape_drawn)
        preview.view.context_action.connect(self._context_action)
        preview.page_changed.connect(self._reload_regions)
        self._shortcuts = []
        for seq, slot in (("Ctrl+Z", self.undo_last), ("Ctrl+Y", self.redo_last),
                          ("Ctrl+Shift+Z", self.redo_last), ("Delete", self.delete_selected),
                          ("Ctrl+F", self.focus_search), ("F3", lambda: self.search_step(1)),
                          ("Shift+F3", lambda: self.search_step(-1)),
                          ("Ctrl+C", self.copy_selected), ("Ctrl+X", self.cut_selected),
                          ("Ctrl+V", self.paste_clipboard), ("Ctrl+D", self.duplicate_selected)):
            sc = QtWidgets.QShortcut(QtGui.QKeySequence(seq), preview)
            sc.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)
            self._shortcuts.append(sc)

    def detach_preview(self, preview):
        try:
            preview.region_picked.disconnect(self._picked)
            preview.object_selected.disconnect(self._object_selected)
            preview.object_activated.disconnect(self._object_activated)
            preview.inline_committed.disconnect(self.apply_edit)
            preview.inline_cancelled.disconnect(self._hide_inline)
            preview.object_moved.disconnect(self._object_moved)
            preview.place_requested.disconnect(self._place_text)
            preview.shape_finished.disconnect(self._shape_drawn)
            preview.page_changed.disconnect(self._reload_regions)
            preview.view.context_action.disconnect(self._context_action)
        except TypeError:
            pass
        preview.set_context_caps([])
        preview.set_place_mode(False)
        preview.set_draw_tool(None)
        preview.set_found([], -1)
        preview.set_top_bar(None)
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.matches, self.match_idx = [], -1
        self.search_label.setText("")
        preview.hide_inline_editor()
        for sc in self._shortcuts:
            sc.setEnabled(False)
            sc.deleteLater()
        self._shortcuts = []
        preview.set_pick_mode(False)
        preview.set_objects([], -1)
        preview.use_document(None)
        self._close_work()
        self.src, self.session, self.regions, self.sel, self.sel_edit = None, EditSession(), [], -1, -1
        self.obj_map = []
        self.preview = None
        if self._tmp_dir:
            shutil.rmtree(self._tmp_dir, ignore_errors=True)
            self._tmp_dir = None

    def _close_work(self):
        if self.work is not None:
            self.work.close()
            self.work = None

    def refresh(self, files):
        """Викликається при зміні вибору: завантажуємо вибраний PDF у робочий документ."""
        if not hasattr(self, "text_edit") or self.preview is None:
            return
        wf = files[0] if len(files) == 1 else None
        path = wf.path if wf is not None and wf.is_pdf and not wf.error else None
        if path == self.src:
            return
        self.session = EditSession()
        self.sel_edit = -1
        self.src = path
        old = self.work
        self.work = None
        if path:
            try:
                self.work = pymupdf.open(path)
            except Exception as e:
                self.status.setText(f"Не вдалося відкрити файл: {e}")
        self._import_annots()
        self.preview.use_document(self.work) if self.work is not None else self.preview.use_document(None)
        if old is not None:
            old.close()
        self._after_edits_changed()

    def _import_annots(self):
        """Виділення, підкреслення й нотатки з оригіналу стають звичайними об'єктами: їх можна вибрати,
        перемістити, перефарбувати чи видалити. Саму цю дію в історію не пишемо."""
        if self.work is None:
            return
        try:
            found = ops.read_annots(self.work)
        except Exception:
            return
        if not found:
            return
        marker = {"kind": "annotimport", "page": -1, "bbox": (0.0, 0.0, 0.0, 0.0), "src": None}
        self.session.add_many([marker] + found)
        self.session.reset_history()
        try:
            doc = pymupdf.open(self.src)
            ops.apply_text_edits(doc, self.session.edits)
        except Exception:
            self.session.edits = []
            return
        self.work.close()
        self.work = doc

    # --- інтерфейс -----------------------------------------------------------
    @staticmethod
    def _caption(text, cat):
        cap = QtWidgets.QLabel(text.upper())
        cap.setObjectName("GroupCaption")
        cap.setProperty("cat", cat)
        return cap

    def _place(self, lay, caption, cat, grid):
        """Група кнопок іде у стрічку (self.ribbon), а без неї - в бічну панель під підписом."""
        ribbon = getattr(self, "ribbon", None)
        if ribbon is not None:
            w = QtWidgets.QWidget()
            w.setLayout(grid)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(3)
            ribbon.add_group(caption, w)
        else:
            lay.addSpacing(4)
            lay.addWidget(self._caption(caption, cat))
            lay.addLayout(grid)

    @property
    def _btn_name(self):
        return "RibbonSmall" if getattr(self, "ribbon", None) is not None else "BtnSecondary"

    @staticmethod
    def _grid(buttons, cols):
        """Кнопки рівними колонками однакової ширини."""
        g = QtWidgets.QGridLayout()
        g.setSpacing(6)
        for i, b in enumerate(buttons):
            g.addWidget(b, i // cols, i % cols)
        for c in range(cols):
            g.setColumnStretch(c, 1)
        return g

    @staticmethod
    def _button(text, tip="", icon=None, name="BtnSecondary", size=16, cat="format"):
        b = QtWidgets.QPushButton(text)
        b.setObjectName(name)
        if icon and name == "RibbonSmall":       # у світлій стрічці іконки кольорові, як у великих кнопок
            b.setIcon(action_icon(icon, cat))
            b.setIconSize(QtCore.QSize(size, size))
        elif icon:
            set_icon(b, icon, size=size)
        if tip:
            b.setToolTip(tip)
        b.setMinimumWidth(0)
        return b

    def _ensure_search_bar(self):
        """Смуга пошуку живе над сторінкою (її вставляє attach_preview), а не в бічній панелі."""
        if getattr(self, "search_bar", None) is not None:
            return
        bar = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(bar)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        self.search_edit = QtWidgets.QLineEdit()
        self.search_edit.setPlaceholderText("Пошук у документі (Ctrl+F)")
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
        h.addWidget(self.search_edit, 1)
        h.addWidget(self.search_case)
        h.addWidget(self.btn_find_prev)
        h.addWidget(self.btn_find_next)
        h.addWidget(self.search_label)
        self.search_bar = bar

    def build_options(self, parent):
        self._ensure_search_bar()
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        btn = self._button

        # --- текст ------------------------------------------------------------
        lay.addWidget(self._caption("Текст на сторінці", "text"))
        self.info = QtWidgets.QLabel("Клацніть на текст у перегляді.")
        self.info.setObjectName("MutedLabel")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Що вибирати:"))
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("Рядок", "line")
        self.mode.addItem("Абзац (текст переформатується)", "block")
        self.mode.currentIndexChanged.connect(lambda _=0: self._reload_regions())
        row.addWidget(self.mode, 1)
        lay.addLayout(row)
        self.text_edit = QtWidgets.QPlainTextEdit()
        self.text_edit.setFixedHeight(64)
        self.text_edit.setEnabled(False)
        lay.addWidget(self.text_edit)

        self.font_combo = QtWidgets.QComboBox()
        self._fill_fonts()
        self.font_combo.activated.connect(self._font_activated)
        self.font_combo.currentIndexChanged.connect(self._refresh_inline)
        self.color = (0.0, 0.0, 0.0)
        self.color_btn = btn("Колір…", "Колір тексту")
        self.color_btn.clicked.connect(self._pick_color)
        self._paint_color()
        self.size_spin = QtWidgets.QDoubleSpinBox()
        self.size_spin.setRange(4.0, 200.0)
        self.size_spin.setSingleStep(0.5)
        self.size_spin.setSuffix(" pt")
        self.size_spin.setToolTip("Розмір шрифту")
        self.size_spin.valueChanged.connect(self._refresh_inline)
        self.bold, self.italic = QtWidgets.QPushButton("Ж"), QtWidgets.QPushButton("К")
        self.underline, self.strike = QtWidgets.QPushButton("П"), QtWidgets.QPushButton("З")
        for cb, tip, setup in ((self.bold, "Жирний", lambda f: f.setBold(True)),
                               (self.italic, "Курсив", lambda f: f.setItalic(True)),
                               (self.underline, "Підкреслений", lambda f: f.setUnderline(True)),
                               (self.strike, "Закреслений", lambda f: f.setStrikeOut(True))):
            cb.setObjectName("BtnSecondary")
            cb.setCheckable(True)
            cb.setFixedWidth(36)
            f = cb.font()
            setup(f)
            cb.setFont(f)
            cb.setToolTip(tip)
            cb.toggled.connect(self._refresh_inline)
        self.align = QtWidgets.QComboBox()
        for v, t in ((0, "Ліворуч"), (1, "По центру"), (2, "Праворуч")):
            self.align.addItem(t, v)
        self.align.setToolTip("Вирівнювання тексту")
        for cb in (self.font_combo, self.align, self.mode):
            cb.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
        frow = QtWidgets.QHBoxLayout()
        frow.addWidget(self.font_combo, 1)
        frow.addWidget(self.size_spin)
        lay.addLayout(frow)
        frow2 = QtWidgets.QHBoxLayout()
        frow2.addWidget(self.color_btn)
        for cb in (self.bold, self.italic, self.underline, self.strike):
            frow2.addWidget(cb)
        frow2.addWidget(self.align, 1)
        lay.addLayout(frow2)
        for wdg in (self.font_combo, self.size_spin, self.color_btn, self.bold, self.italic,
                    self.underline, self.strike, self.align):
            wdg.setEnabled(False)

        brow2 = QtWidgets.QHBoxLayout()
        brow2.addWidget(QtWidgets.QLabel("Розмиття:"))
        self.blur_spin = QtWidgets.QDoubleSpinBox()
        self.blur_spin.setRange(0.0, 6.0)
        self.blur_spin.setSingleStep(0.1)
        self.blur_spin.setDecimals(1)
        self.blur_spin.setSuffix(" pt")
        self.blur_spin.setSpecialValueText("немає")
        self.blur_spin.setToolTip("Розмиває новий текст, щоб він не вирізнявся чіткістю на тлі розмитого оригіналу. "
                                  "Текст у файлі лишається текстом (його можна шукати й виділяти).")
        self.btn_blur_auto = btn("Авто", "Підібрати розмиття за виглядом оригінального тексту")
        self.btn_blur_auto.clicked.connect(self._auto_blur)
        brow2.addWidget(self.blur_spin)
        brow2.addWidget(self.btn_blur_auto)
        brow2.addStretch()
        lay.addLayout(brow2)
        for wdg in (self.blur_spin, self.btn_blur_auto):
            wdg.setEnabled(False)

        self.btn_apply = btn("Застосувати", "Внести зміни в текст на сторінці (Enter на сторінці)", "check", "BtnPrimary")
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self.apply_edit)
        self.btn_new = btn("Додати текст", "Клацніть на сторінці, де має бути новий текст", "add_file")
        self.btn_new.setCheckable(True)
        self.btn_new.toggled.connect(self._toggle_place)
        self.btn_delete = btn("Видалити", "Прибрати вибраний текст зі сторінки (Delete)", "trash", "BtnDanger")
        self.btn_delete.clicked.connect(self.delete_selected)
        lay.addLayout(self._grid([self.btn_apply, self.btn_new, self.btn_delete], 3))

        # --- малювання ---------------------------------------------------------
        lay.addSpacing(4)
        if getattr(self, "ribbon", None) is None:
            lay.addWidget(self._caption("Малювання", "format"))
        self._build_draw_tools(lay)

        # --- вставити ----------------------------------------------------------
        def rbtn(text, tip="", icon=None, cat="pages"):
            return btn(text, tip, icon, name=self._btn_name, cat=cat)
        self.btn_image = rbtn("Зображення…", "Вставити картинку на поточну сторінку", "ed_image")
        self.btn_image.clicked.connect(self.insert_image)
        self.btn_sign = rbtn("Підпис…", "Вставити підпис із фото чи скану: світле тло стане прозорим", "ed_signature")
        self.btn_sign.clicked.connect(self.insert_signature)
        self.btn_wm = rbtn("Водяний знак…", "Діагональний напівпрозорий напис на всіх сторінках", "ed_watermark")
        self.btn_wm.clicked.connect(lambda: self.edit_global("watermark"))
        self.btn_num = rbtn("Нумерація…", "Номери сторінок: позиція, формат, початковий номер", "ed_pagenum")
        self.btn_num.clicked.connect(lambda: self.edit_global("pagenum"))
        self._place(lay, "Вставлення", "pages", self._grid([self.btn_image, self.btn_sign, self.btn_wm, self.btn_num], 2))

        # --- правки ------------------------------------------------------------
        self.clip_buttons = {}
        clip = []
        for key, label, tip, slot in (
                ("copy", "Копіювати", "Ctrl+C", self.copy_selected),
                ("cut", "Вирізати", "Ctrl+X", self.cut_selected),
                ("paste", "Вставити", "Ctrl+V - об'єкт, картинку чи текст із буфера", self.paste_clipboard),
                ("dup", "Дублювати", "Ctrl+D", self.duplicate_selected)):
            b = rbtn(label, tip, "ed_" + {"dup": "duplicate"}.get(key, key), "output")
            b.clicked.connect(slot)
            clip.append(b)
            self.clip_buttons[key] = b
        self._place(lay, "Буфер", "output", self._grid(clip, 2))
        self.btn_undo = rbtn("Скасувати", "Скасувати останню дію (Ctrl+Z)", "undo", "output")
        self.btn_undo.clicked.connect(self.undo_last)
        self.btn_redo = rbtn("Повторити", "Повторити скасовану дію (Ctrl+Y)", "redo", "output")
        self.btn_redo.clicked.connect(self.redo_last)
        self.btn_revert = rbtn("Повернути оригінал", "Прибрати правку вибраного об'єкта: на сторінці знову старий текст",
                              "ed_revert", "output")
        self.btn_revert.clicked.connect(self.revert_selected)
        self.btn_reset = rbtn("Скинути все", "Прибрати всі правки документа", "clear", "output")
        self.btn_reset.clicked.connect(self.reset_edits)
        self._place(lay, "Правки", "output", self._grid([self.btn_undo, self.btn_redo, self.btn_revert, self.btn_reset], 2))
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        lay.addStretch(1)                # зайве місце не розтягує підписи
        self._after_edits_changed()
        return w

    # --- шрифти, колір, новий текст -------------------------------------------
    def _fill_fonts(self, select=None):
        from modules.common.settings import app_settings
        self._settings = app_settings()
        reg = fonts.registry(self._settings, wait=False)
        if not fonts.system_registry_ready():
            self._warm_fonts(select)
        fonts.set_active_registry(reg)
        cb = self.font_combo
        cb.blockSignals(True)
        cur = select or cb.currentData() or "auto"
        cb.clear()
        for key, label in ops.FONT_CHOICES:
            cb.addItem(label, key)
        cb.insertSeparator(cb.count())
        for fam in sorted(reg, key=str.lower):
            cb.addItem(fam, fonts.SYS_PREFIX + fam)
        cb.insertSeparator(cb.count())
        cb.addItem("Додати шрифт із файлу…", "__add__")
        cb.setCurrentIndex(max(cb.findData(cur), 0))
        cb.blockSignals(False)
        self._font_last = cb.currentIndex()

    def _warm_fonts(self, select):
        """Системні шрифти скануються у фоні; коли готово - список оновлюється."""
        if getattr(self, "_fonts_warming", False):
            return
        self._fonts_warming = True
        owner = self

        class _Relay(QtCore.QObject):
            done = QtCore.pyqtSignal()

            @QtCore.pyqtSlot()
            def fire(self):
                owner._fonts_warming = False
                if getattr(owner, "font_combo", None) is not None:
                    try:
                        owner._fill_fonts(select)
                    except RuntimeError:        # панель уже закрито
                        pass
        relay = _Relay()
        relay.done.connect(relay.fire)
        self._font_relay = relay
        fonts.warm_system_registry(relay.done.emit)

    def _font_activated(self, i):
        if self.font_combo.itemData(i) != "__add__":
            self._font_last = i
            return
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self.font_combo, "Додати шрифти", "", "Шрифти (*.ttf *.otf);;Усі файли (*)")
        last = None
        for p in paths:
            fam = fonts.remember_user_font(self._settings, p)
            if fam is None:
                QtWidgets.QMessageBox.warning(self.font_combo, "Шрифт", f"Файл не схожий на шрифт TrueType/OpenType: {p}")
            else:
                last = fam
        if last:
            self._fill_fonts(fonts.SYS_PREFIX + last)
        else:
            self.font_combo.setCurrentIndex(self._font_last)

    def _pick_color(self):
        c = QtGui.QColor.fromRgbF(*self.color)
        c = QtWidgets.QColorDialog.getColor(c, self.color_btn, "Колір тексту")
        if c.isValid():
            self.color = (c.redF(), c.greenF(), c.blueF())
            self._paint_color()

    def _paint_color(self):
        r, g, b = (round(v * 255) for v in self.color)
        self.color_btn.setToolTip(f"Колір тексту (#{r:02X}{g:02X}{b:02X})")
        self._refresh_inline()

    # --- редагування прямо на сторінці ------------------------------------------
    def _inline_font(self):
        f = QtGui.QFont()
        fam = self.font_combo.currentData()
        if isinstance(fam, str) and fam.startswith(fonts.SYS_PREFIX):
            f.setFamily(fam[len(fonts.SYS_PREFIX):])
        f.setBold(self.bold.isChecked())
        f.setItalic(self.italic.isChecked())
        f.setUnderline(self.underline.isChecked())
        f.setStrikeOut(self.strike.isChecked())
        return f

    def _show_inline(self, bbox, rotate):
        """Поле редагування поверх тексту на сторінці (повернутий текст чи сторінка - плаваюче поле по центру)."""
        if self.preview is None or self.work is None or not len(self.work):
            return
        page = self.work[min(self._page_no(), len(self.work) - 1)]
        # горизонтальний текст на неповернутій сторінці редагується просто на місці, решта - у плаваючому полі
        floating = bool(page.rotation % 360 or rotate % 360)
        rect = tuple(pymupdf.Rect(bbox) * page.rotation_matrix)
        self.preview.show_inline_editor(rect, float(self.size_spin.value()), self._inline_font(),
                                        QtGui.QColor.fromRgbF(*self.color), self.text_edit.document(), floating)

    def _hide_inline(self):
        if self.preview is not None:
            self.preview.hide_inline_editor()

    def _refresh_inline(self, *_):
        if getattr(self, "preview", None) is not None and self.preview.inline_editor_active():
            self.preview.update_inline_editor(float(self.size_spin.value()), self._inline_font(),
                                              QtGui.QColor.fromRgbF(*self.color))

    def _object_activated(self, k):
        """Подвійний клік на виправленому тексті: редагуємо його прямо на сторінці."""
        self._object_selected(k)
        if 0 <= self.sel_edit < len(self.edits) and is_text(self.edits[self.sel_edit]):
            e = self.edits[self.sel_edit]
            self._show_inline(e["bbox"], e.get("rotate", 0))
        elif 0 <= self.sel_edit < len(self.edits) and kind_of(self.edits[self.sel_edit]) == "note":
            self._edit_note_text(self.sel_edit)

    def _edit_note_text(self, idx):
        """Змінює текст уже створеної нотатки (подвійний клік по ній)."""
        old = self.edits[idx].get("text", "")
        text, ok = QtWidgets.QInputDialog.getMultiLineText(self.btn_note_dummy(), "Нотатка", "Текст нотатки:", old)
        if not ok or not text.strip() or text.strip() == old:
            return
        before = self.session.snapshot()
        self.session.update(idx, text=text.strip())
        self._commit_or_rollback(before, idx)

    def _toggle_place(self, on):
        if self.preview is not None:
            self.preview.set_place_mode(on)
            if on:
                self.tool_buttons["select"].setChecked(True)

    # --- малювання -------------------------------------------------------------
    TOOLS = (("select", "Вибір"), ("pen", "Олівець"), ("line", "Лінія"), ("arrow", "Стрілка"),
             ("rect", "Прямокутник"), ("ellipse", "Еліпс"), ("marker", "Маркер"), ("erase", "Гумка"),
             ("note", "Нотатка"))
    DEFAULT_STYLE = {"marker": ((1.0, 0.86, 0.0), 14.0), "erase": ((0.88, 0.0, 0.0), 14.0),
                     "highlight": ((1.0, 0.9, 0.0), 1.0), "underline": ((0.88, 0.0, 0.0), 1.0),
                     "strike": ((0.88, 0.0, 0.0), 1.0), "note": ((1.0, 0.85, 0.2), 1.0)}
    CLIP_MIME = "application/x-suviy-edits"

    def _build_draw_tools(self, lay):
        self.tool = "select"
        self._loading = False
        self.stroke = (0.88, 0.0, 0.0)
        self.fill = (0.8, 0.9, 1.0)
        self._tool_style = {}
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        cols = 5 if getattr(self, "ribbon", None) is not None else 3      # у стрічці - 2 рядки, у панелі - 3
        for c in range(cols):
            grid.setColumnStretch(c, 1)
        self.tool_group = QtWidgets.QButtonGroup(lay.parentWidget())
        self.tool_buttons = {}
        for i, (key, label) in enumerate(self.TOOLS):
            b = QtWidgets.QPushButton(label)
            b.setObjectName(self._btn_name)
            b.setCheckable(True)
            if getattr(self, "ribbon", None) is not None:
                b.setIcon(action_icon("tool_" + key, "format"))
                b.setIconSize(QtCore.QSize(16, 16))
            else:
                set_icon(b, "tool_" + key, size=16)
            b.setToolTip({"select": "Вибір і редагування тексту",
                          "erase": "Гумка: проведіть мишею, як пензлем (товщина - поле «pt» нижче). Текст, "
                                   "картинки й лінії під слідом зникнуть. Місце зафарбується кольором фону "
                                   "довкола (або вашим, якщо ввімкнено «Заливка»).",
                          "highlight": "Обведіть текст - він буде виділений кольором (справжня анотація PDF)",
                          "note": "Клацніть там, де має бути нотатка, і введіть її текст"
                          }.get(key, "Малювання: потягніть мишею по сторінці"))
            self.tool_group.addButton(b)
            self.tool_buttons[key] = b
            b.clicked.connect(lambda _=False, k=key: self._set_tool(k))
            grid.addWidget(b, i // cols, i % cols)
        self.tool_buttons["select"].setChecked(True)
        self._place(lay, "Малювання", "format", grid)
        if getattr(self, "ribbon", None) is not None:
            lay.addWidget(self._caption("Лінія й заливка", "format"))
        self.stroke_btn = QtWidgets.QPushButton("Колір…")
        self.stroke_btn.setObjectName("BtnSecondary")
        self.stroke_btn.setToolTip("Колір лінії")
        self.stroke_btn.clicked.connect(lambda: self._pick_shape_color("stroke"))
        self.width_spin = QtWidgets.QDoubleSpinBox()
        self.width_spin.setRange(0.5, 60.0)
        self.width_spin.setSingleStep(0.5)
        self.width_spin.setValue(2.0)
        self.width_spin.setSuffix(" pt")
        self.width_spin.setToolTip("Товщина лінії")
        self.width_spin.valueChanged.connect(self._style_changed)
        self.fill_check = QtWidgets.QCheckBox("Заливка")
        self.fill_check.setToolTip("Зафарбувати прямокутник і еліпс")
        self.fill_check.toggled.connect(self._style_changed)
        self.fill_btn = QtWidgets.QPushButton("Колір…")
        self.fill_btn.setObjectName("BtnSecondary")
        self.fill_btn.setToolTip("Колір заливки (прямокутник, еліпс)")
        self.fill_btn.clicked.connect(lambda: self._pick_shape_color("fill"))
        style = QtWidgets.QGridLayout()
        style.setSpacing(6)
        style.addWidget(QtWidgets.QLabel("Лінія"), 0, 0)
        style.addWidget(self.stroke_btn, 0, 1)
        style.addWidget(self.width_spin, 0, 2)
        style.addWidget(self.fill_check, 1, 0)
        style.addWidget(self.fill_btn, 1, 1)
        style.setColumnStretch(1, 1)
        style.setColumnStretch(2, 1)
        style.setColumnMinimumWidth(0, 64)
        lay.addLayout(style)
        self._paint_swatch(self.stroke_btn, self.stroke)
        self._paint_swatch(self.fill_btn, self.fill)

    @staticmethod
    def _paint_swatch(btn, rgb):
        r, g, b = (round(v * 255) for v in rgb)
        btn.setToolTip(f"{btn.toolTip().split(' (#')[0]} (#{r:02X}{g:02X}{b:02X})")

    def _opacity(self, tool=None):
        return 0.35 if (tool or self.tool) == "marker" else 1.0

    def _style_tuple(self):
        fill = QtGui.QColor.fromRgbF(*self.fill) if self.fill_check.isChecked() and self.tool in ("rect", "ellipse") else None
        if self.tool == "erase":
            return (QtGui.QColor(224, 60, 60), float(self.width_spin.value()), None, 0.45)
        if self.tool in ("highlight", "note"):
            return (QtGui.QColor(*(round(v * 255) for v in self.stroke)), 1.0, None, 1.0)
        return (QtGui.QColor.fromRgbF(*self.stroke), float(self.width_spin.value()), fill, self._opacity())

    def _set_tool(self, key):
        if key == self.tool:
            return
        self._tool_style[self.tool] = (self.stroke, self.width_spin.value())
        if key != "select":
            self._hide_inline()
        self.tool = key
        if key != "select":
            stroke, width = self._tool_style.get(key) or self.DEFAULT_STYLE.get(key) or (self.stroke, self.width_spin.value())
            self.stroke = stroke
            self._loading = True
            self.width_spin.setValue(width)
            self._loading = False
            self._paint_swatch(self.stroke_btn, self.stroke)
            self.btn_new.setChecked(False)
            self.sel_edit = -1                       # малюємо нове, вибрану фігуру не чіпаємо
            if self.preview is not None:
                self.preview.select_object(-1)
        if self.preview is not None:
            self.preview.set_draw_tool(None if key == "select" else key, self._style_tuple())
        self._after_edits_changed()

    def _pick_shape_color(self, which):
        cur = self.stroke if which == "stroke" else self.fill
        c = QtWidgets.QColorDialog.getColor(QtGui.QColor.fromRgbF(*cur), self.stroke_btn, "Колір")
        if not c.isValid():
            return
        rgb = (c.redF(), c.greenF(), c.blueF())
        if which == "stroke":
            self.stroke = rgb
            self._paint_swatch(self.stroke_btn, rgb)
        else:
            self.fill = rgb
            self._paint_swatch(self.fill_btn, rgb)
            self.fill_check.setChecked(True)
        self._style_changed()

    def _style_changed(self, *_):
        """Змінили колір/товщину/заливку: оновлюємо стиль малювання або вибрану фігуру."""
        if self._loading:
            return
        if self.preview is not None and self.tool != "select":
            self.preview.set_draw_tool(self.tool, self._style_tuple())
        if self.tool == "select" and self.work is not None and 0 <= self.sel_edit < len(self.edits) \
                and kind_of(self.edits[self.sel_edit]) in ("markup", "note"):
            before = self.session.snapshot()
            idx = self.sel_edit
            self.session.update(idx, color=tuple(self.stroke))
            self._commit_or_rollback(before, idx)
            return
        if self.tool != "select" or self.work is None or self.sel_edit < 0 \
                or not is_shape(self.session.edits[self.sel_edit]):
            return
        e = self.session.edits[self.sel_edit]
        before = self.session.snapshot()
        has_fill = e["shape"] in ("rect", "ellipse")
        self.session.update(self.sel_edit, color=tuple(self.stroke), width=float(self.width_spin.value()),
                            fill=tuple(self.fill) if (has_fill and self.fill_check.isChecked()) else None)
        idx = self.sel_edit
        if e["shape"] in ("pen", "marker", "line", "arrow"):
            ne = self.session.edits[idx]
            ne["bbox"] = ops.shape_bbox(ne["points"], ne["width"])
        self._commit_or_rollback(before, idx)

    def _shape_drawn(self, tool, pts):
        """Користувач намалював фігуру: pts - точки в частках сторінки."""
        if self.work is None:
            return
        pno = min(self._page_no(), len(self.work) - 1)
        page = self.work[pno]
        pg = []
        for x, y in pts:
            vx, vy = self.preview.frac_to_page((x, y, x, y))[:2]
            pg.append(tuple(pymupdf.Point(vx, vy) * page.derotation_matrix))
        if tool in ("highlight", "note"):
            xs, ys = [p[0] for p in (pg[0], pg[-1])], [p[1] for p in (pg[0], pg[-1])]
            if tool == "note":
                text, ok = QtWidgets.QInputDialog.getMultiLineText(self.btn_note_dummy(), "Нотатка", "Текст нотатки:")
                if not ok or not text.strip():
                    return
                e = {"kind": "note", "page": pno, "src": None, "color": tuple(self.stroke), "text": text.strip(),
                     "bbox": (xs[0], ys[0], xs[0] + 22.0, ys[0] + 22.0)}
            else:
                e = {"kind": "markup", "style": tool, "page": pno, "src": None, "color": tuple(self.stroke),
                     "bbox": (min(xs), min(ys), max(xs), max(ys))}
            before = self.session.snapshot()
            idx = self.session.add(e)
            if self._commit_or_rollback(before, idx) and idx in self.obj_map:
                self.sel_edit = idx
                self.preview.select_object(self.obj_map.index(idx))
                self._after_edits_changed()
            return
        if tool == "erase":
            width = float(self.width_spin.value())
            if len(pg) > 400:
                step = len(pg) / 400.0
                pg = [pg[int(i * step)] for i in range(400)] + [pg[-1]]
            e = {"kind": "erase", "page": pno, "src": None, "points": pg, "width": width,
                 "bbox": ops.shape_bbox(pg, width),
                 "color": tuple(self.fill) if self.fill_check.isChecked() else None}
            before = self.session.snapshot()
            idx = self.session.add(e)
            if self._commit_or_rollback(before, idx) and idx in self.obj_map:
                self.sel_edit = idx
                self.preview.select_object(self.obj_map.index(idx))
                self._after_edits_changed()
            return
        width = float(self.width_spin.value())
        e = {"kind": "shape", "shape": tool, "page": pno, "src": None, "color": tuple(self.stroke),
             "width": width, "fill": None, "opacity": self._opacity(tool)}
        if tool in ("rect", "ellipse"):
            xs, ys = [p[0] for p in (pg[0], pg[-1])], [p[1] for p in (pg[0], pg[-1])]
            e["bbox"] = (min(xs), min(ys), max(xs), max(ys))
            if self.fill_check.isChecked():
                e["fill"] = tuple(self.fill)
        else:
            if tool in ("line", "arrow"):
                pg = [pg[0], pg[-1]]
            elif len(pg) > 400:
                step = len(pg) / 400.0
                pg = [pg[int(i * step)] for i in range(400)] + [pg[-1]]
            e["points"] = pg
            e["bbox"] = ops.shape_bbox(pg, width)
        before = self.session.snapshot()
        idx = self.session.add(e)
        if self._commit_or_rollback(before, idx) and idx in self.obj_map:
            self.sel_edit = idx
            self.preview.select_object(self.obj_map.index(idx))
            self._after_edits_changed()

    def _place_text(self, fx, fy):
        """Клік у режимі «Додати текст»: створює порожній текстовий блок у цій точці."""
        self.btn_new.setChecked(False)
        if self.work is None:
            return
        pno = min(self._page_no(), len(self.work) - 1)
        page = self.work[pno]
        size = float(self.size_spin.value()) if self.size_spin.value() >= 4 else 14.0
        r = page.rect
        x, y = r.x0 + fx * r.width, r.y0 + fy * r.height
        w = min(240.0, r.width * 0.5)
        view = pymupdf.Rect(x, y, min(x + w, r.x1 - 4), y + size * 1.6) & r
        if view.is_empty or view.width < 10:
            view = pymupdf.Rect(max(r.x0, r.x1 - 14 - w), y, r.x1 - 4, y + size * 1.6)
        fam = self.font_combo.currentData()
        if fam in ("auto", "__add__", None):
            fam = "sans"
        e = {"page": pno, "bbox": tuple(view * page.derotation_matrix), "src": None, "text": "Новий текст",
             "size": size, "family": fam, "bold": self.bold.isChecked(), "italic": self.italic.isChecked(),
             "underline": self.underline.isChecked(), "strike": self.strike.isChecked(),
             "blur": float(self.blur_spin.value()),
             "color": tuple(self.color), "align": self.align.currentData() or 0, "rotate": page.rotation % 360}
        before = self.session.snapshot()
        idx = self.session.add(e)
        if self._commit_or_rollback(before, idx):
            self._object_selected(self.obj_map.index(idx)) if idx in self.obj_map else None
            self.text_edit.setFocus()
            self.text_edit.selectAll()
            self._show_inline(e["bbox"], e.get("rotate", 0))

    # --- зображення, підпис, буфер обміну ----------------------------------------
    def _tmp(self, name):
        if not self._tmp_dir:
            self._tmp_dir = tempfile.mkdtemp(prefix="suviy_edit_")
        return os.path.join(self._tmp_dir, name)

    def _add_image_edit(self, path, px_w, px_h, pno=None):
        """Додає зображення по центру поточної сторінки (не ширше 40% сторінки)."""
        if self.work is None or px_w <= 0 or px_h <= 0:
            return False
        pno = min(self._page_no() if pno is None else pno, len(self.work) - 1)
        page = self.work[pno]
        r = page.rect * page.derotation_matrix            # неповернуті координати
        w = min(px_w * 0.75, r.width * 0.4)
        h = w * px_h / px_w
        if h > r.height * 0.6:
            h = r.height * 0.6
            w = h * px_w / px_h
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        e = {"kind": "image", "page": pno, "src": None, "path": path,
             "bbox": (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)}
        before = self.session.snapshot()
        idx = self.session.add(e)
        if self._commit_or_rollback(before, idx) and idx in self.obj_map:
            self._object_selected(self.obj_map.index(idx))
            self.preview.select_object(self.obj_map.index(idx))
            return True
        return False

    def _import_image(self, src, name, signature=False):
        from PIL import Image
        base = f"{name}_{len(self.edits)}_{int(QtCore.QDateTime.currentMSecsSinceEpoch() % 10**8)}.png"
        out = self._tmp(base)
        if signature:
            ops.make_signature(src, out)
        else:
            Image.open(src).convert("RGBA").save(out)
        with Image.open(out) as im:
            return out, im.size

    def insert_image(self):
        if self.work is None:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self.btn_image, "Вставити зображення", "", "Зображення (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)")
        if not path:
            return
        try:
            out, (w, h) = self._import_image(path, "img")
        except Exception as e:
            self.status.setText(f"Не вдалося відкрити зображення: {e}")
            return
        self._add_image_edit(out, w, h)

    def insert_signature(self):
        if self.work is None:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self.btn_sign, "Файл із підписом (фото чи скан на світлому тлі, або PNG)", "",
            "Зображення (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp)")
        if not path:
            return
        try:
            out, (w, h) = self._import_image(path, "sign", signature=True)
        except Exception as e:
            self.status.setText(f"Не вдалося обробити підпис: {e}")
            return
        self._add_image_edit(out, w, h)

    def _selected_clip(self):
        """Правки для копіювання: вибраний об'єкт або виділений текстовий блок сторінки."""
        import copy
        if self.sel_edit >= 0 and self.sel_edit < len(self.edits):
            e = copy.deepcopy(self.edits[self.sel_edit])
            if is_text(e):
                e["src"] = None
            return [e]
        if 0 <= self.sel < len(self.regions):
            e = self._edit_from_panel(self.regions[self.sel])
            e["src"] = None
            return [e]
        return []

    def _put_clip(self, items):
        import json
        mime = QtCore.QMimeData()
        mime.setData(self.CLIP_MIME, json.dumps(items).encode("utf-8"))
        texts = [e["text"] for e in items if is_text(e) and e.get("text")]
        if texts:
            mime.setText("\n".join(texts))
        QtWidgets.QApplication.clipboard().setMimeData(mime)

    def copy_selected(self):
        items = self._selected_clip()
        if not items and self.preview is not None and self.preview._copy_selection():
            self.status.setText("Текст скопійовано.")      # виділений мишею текст сторінки
            return True
        if not items:
            self.status.setText("Спершу виберіть об'єкт або текст.")
            return False
        self._put_clip(items)
        self.status.setText("Скопійовано.")
        return True

    def cut_selected(self):
        if self.copy_selected():
            self.delete_selected()

    def duplicate_selected(self):
        if self.copy_selected():
            self.paste_clipboard()

    def _shift_edit(self, e, dx, dy, pno):
        e = dict(e)
        x0, y0, x1, y1 = e["bbox"]
        e["bbox"] = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
        if e.get("points"):
            e["points"] = [(x + dx, y + dy) for x, y in e["points"]]
        for k in ("color", "fill"):
            if e.get(k) is not None:
                e[k] = tuple(e[k])
        e["page"] = pno
        return e

    def paste_clipboard(self):
        """Вставляє з буфера: об'єкти редактора, картинку або текст."""
        import json
        if self.work is None:
            return
        pno = min(self._page_no(), len(self.work) - 1)
        page = self.work[pno]
        bounds = page.rect * page.derotation_matrix
        mime = QtWidgets.QApplication.clipboard().mimeData()
        if mime is None:
            return
        if mime.hasFormat(self.CLIP_MIME):
            try:
                items = json.loads(bytes(mime.data(self.CLIP_MIME)).decode("utf-8"))
            except ValueError:
                items = []
            before = self.session.snapshot()
            idx, new_items = -1, []
            for e in items:
                same = e.get("page") == pno
                d = 12.0 if same else 0.0
                ne = self._shift_edit(e, d, d, pno)
                x0, y0, x1, y1 = ne["bbox"]
                sx = min(0.0, bounds.x1 - x1)
                sy = min(0.0, bounds.y1 - y1)
                sx = max(sx, bounds.x0 - x0) if x0 + sx < bounds.x0 else sx
                sy = max(sy, bounds.y0 - y0) if y0 + sy < bounds.y0 else sy
                if sx or sy:
                    ne = self._shift_edit(ne, sx, sy, pno)
                idx = self.session.add(ne)
                new_items.append(ne)
            if idx >= 0 and self._commit_or_rollback(before, idx):
                self._put_clip(new_items)          # наступна вставка зсунеться ще
                if idx in self.obj_map:
                    self._object_selected(self.obj_map.index(idx))
                    self.preview.select_object(self.obj_map.index(idx))
            return
        if mime.hasImage():
            img = QtGui.QImage(mime.imageData())
            if not img.isNull():
                out = self._tmp(f"clip_{len(self.edits)}_{int(QtCore.QDateTime.currentMSecsSinceEpoch() % 10**8)}.png")
                if img.save(out, "PNG"):
                    self._add_image_edit(out, img.width(), img.height(), pno)
                return
        if mime.hasText() and mime.text().strip():
            self._paste_text(mime.text().strip(), pno)

    def _paste_text(self, text, pno):
        page = self.work[pno]
        r = page.rect * page.derotation_matrix
        size = float(self.size_spin.value()) if self.size_spin.value() >= 4 else 14.0
        w = min(300.0, r.width * 0.6)
        lines = max(1, min(40, len(text) // 40 + text.count("\n") + 1))
        view = pymupdf.Rect(r.x0 + r.width * 0.15, r.y0 + r.height * 0.2, r.x0 + r.width * 0.15 + w,
                            r.y0 + r.height * 0.2 + size * 1.4 * lines)
        fam = self.font_combo.currentData()
        if fam in ("auto", "__add__", None):
            fam = "sans"
        e = {"page": pno, "bbox": tuple(view & r), "src": None, "text": text, "size": size, "family": fam,
             "bold": self.bold.isChecked(), "italic": self.italic.isChecked(),
             "underline": self.underline.isChecked(), "strike": self.strike.isChecked(),
             "blur": float(self.blur_spin.value()),
             "color": tuple(self.color), "align": 0, "rotate": page.rotation % 360}
        before = self.session.snapshot()
        idx = self.session.add(e)
        if self._commit_or_rollback(before, idx) and idx in self.obj_map:
            self._object_selected(self.obj_map.index(idx))
            self.preview.select_object(self.obj_map.index(idx))

    # --- водяний знак і нумерація (діють на весь документ) -----------------------
    def _global_index(self, kind):
        for i, e in enumerate(self.edits):
            if kind_of(e) == kind:
                return i
        return -1

    def edit_global(self, kind, params=None):
        """Діалог водяного знака / нумерації; params - готові значення (без діалогу, для тестів)."""
        if self.work is None:
            return
        i = self._global_index(kind)
        cur = self.edits[i] if i >= 0 else None
        if params is None:
            params = self._global_dialog(kind, cur)
            if params is None:
                return
        before = self.session.snapshot()
        if params == "remove":
            if i < 0:
                return
            self.session.remove(i)
        else:
            e = dict(params, kind=kind, page=-1, bbox=(0.0, 0.0, 0.0, 0.0), src=None)
            if i >= 0:
                self.session.replace(i, e)
            else:
                self.session.add(e)
        self._commit_or_rollback(before)

    def _global_dialog(self, kind, cur):
        dlg = QtWidgets.QDialog(self.btn_wm)
        dlg.setWindowTitle("Водяний знак" if kind == "watermark" else "Нумерація сторінок")
        form = QtWidgets.QFormLayout(dlg)
        cur = cur or {}
        color = [tuple(cur.get("color", (0.6, 0.6, 0.6) if kind == "watermark" else (0.0, 0.0, 0.0)))]
        cbtn = QtWidgets.QPushButton("Вибрати…")
        self._paint_swatch(cbtn, color[0])

        def pick():
            c = QtWidgets.QColorDialog.getColor(QtGui.QColor.fromRgbF(*color[0]), dlg, "Колір")
            if c.isValid():
                color[0] = (c.redF(), c.greenF(), c.blueF())
                self._paint_swatch(cbtn, color[0])
        cbtn.clicked.connect(pick)
        size = QtWidgets.QDoubleSpinBox()
        size.setRange(4, 300)
        size.setSuffix(" pt")
        if kind == "watermark":
            text = QtWidgets.QLineEdit(cur.get("text", "ЧЕРНЕТКА"))
            size.setValue(float(cur.get("size", 72.0)))
            opacity = QtWidgets.QSpinBox()
            opacity.setRange(5, 100)
            opacity.setSuffix(" %")
            opacity.setValue(round(float(cur.get("opacity", 0.25)) * 100))
            angle = QtWidgets.QSpinBox()
            angle.setRange(-90, 90)
            angle.setSuffix("°")
            angle.setValue(int(cur.get("angle", 45)))
            form.addRow("Текст:", text)
            form.addRow("Розмір:", size)
            form.addRow("Прозорість:", opacity)
            form.addRow("Кут:", angle)
            form.addRow("Колір:", cbtn)
        else:
            pos = QtWidgets.QComboBox()
            for k, t in (("bottom_center", "Внизу по центру"), ("bottom_right", "Внизу праворуч"),
                         ("bottom_left", "Внизу ліворуч"), ("top_center", "Угорі по центру"),
                         ("top_right", "Угорі праворуч"), ("top_left", "Угорі ліворуч")):
                pos.addItem(t, k)
            pos.setCurrentIndex(max(pos.findData(cur.get("pos", "bottom_center")), 0))
            fmt = QtWidgets.QComboBox()
            fmt.setEditable(True)
            for f in ("{n}", "{n} з {N}", "- {n} -", "Сторінка {n}"):
                fmt.addItem(f)
            fmt.setCurrentText(cur.get("fmt", "{n}"))
            start = QtWidgets.QSpinBox()
            start.setRange(-999, 99999)
            start.setValue(int(cur.get("start", 1)))
            size.setValue(float(cur.get("size", 10.0)))
            skip = QtWidgets.QCheckBox("Не нумерувати першу сторінку")
            skip.setChecked(bool(cur.get("skip_first")))
            form.addRow("Позиція:", pos)
            form.addRow("Формат ({n} - номер, {N} - всього):", fmt)
            form.addRow("Почати з:", start)
            form.addRow("Розмір:", size)
            form.addRow("Колір:", cbtn)
            form.addRow(skip)
        def collect():
            if kind == "watermark":
                if not text.text().strip():
                    return None
                return {"text": text.text().strip(), "size": float(size.value()),
                        "opacity": opacity.value() / 100.0, "angle": float(angle.value()),
                        "color": color[0], "family": "sans", "bold": True}
            return {"pos": pos.currentData(), "fmt": fmt.currentText() or "{n}", "start": start.value(),
                    "size": float(size.value()), "color": color[0], "skip_first": skip.isChecked()}

        # живий попередній перегляд поточної сторінки з урахуванням налаштувань
        pv = QtWidgets.QLabel()
        pv.setAlignment(QtCore.Qt.AlignCenter)
        pv.setMinimumSize(260, 340)
        pv.setFrameShape(QtWidgets.QFrame.StyledPanel)
        timer = QtCore.QTimer(dlg)
        timer.setSingleShot(True)
        timer.setInterval(150)
        timer.timeout.connect(lambda: self._global_preview(pv, kind, collect()))
        for w in dlg.findChildren(QtWidgets.QWidget):
            for sig in ("textChanged", "valueChanged", "currentIndexChanged", "toggled"):
                if hasattr(w, sig):
                    getattr(w, sig).connect(lambda *_: timer.start())
        cbtn.clicked.connect(lambda: timer.start())
        form.addRow(pv)
        self._global_preview(pv, kind, collect())
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        if cur:
            rm = bb.addButton("Прибрати", QtWidgets.QDialogButtonBox.DestructiveRole)
            rm.clicked.connect(lambda: dlg.done(2))
        form.addRow(bb)
        res = dlg.exec_()
        if res == 2:
            return "remove"
        if res != QtWidgets.QDialog.Accepted:
            return None
        return collect()

    def _global_preview(self, label, kind, params):
        """Малює поточну сторінку з водяним знаком/нумерацією за налаштуваннями діалогу."""
        if params is None or not self.src:
            return
        try:
            doc = pymupdf.open(self.src)
            others = [e for e in self.edits if e.get("kind") != kind]
            ops.apply_text_edits(doc, others + [dict(params, kind=kind, page=-1, bbox=(0.0, 0.0, 0.0, 0.0),
                                                     src=None)])
            pno = min(max(getattr(self.preview, "page", 0), 0), len(doc) - 1)
            pix = doc[pno].get_pixmap(dpi=60)
            img = QtGui.QImage(pix.samples, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888).copy()
            label.setPixmap(QtGui.QPixmap.fromImage(img).scaled(
                label.size(), QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation))
            doc.close()
        except Exception as ex:
            label.setText(f"Попередній перегляд недоступний: {ex}")

    def _after_edits_changed(self):
        if not hasattr(self, "btn_undo"):
            return
        n = len(self.edits)
        self.btn_undo.setEnabled(self.session.can_undo)
        self.btn_redo.setEnabled(self.session.can_redo)
        self.btn_reset.setEnabled(n > 0)
        self.btn_revert.setEnabled(self.sel_edit >= 0)
        self.btn_delete.setEnabled(self.sel_edit >= 0 or (0 <= self.sel < len(self.regions)))
        shown = n - sum(1 for e in self.edits if e.get("kind") == "annotimport")
        self.status.setText(f"Правок: {shown}" if shown else "Правок поки немає.")

    # --- області тексту ------------------------------------------------------
    def _page_no(self):
        return self.preview.page if self.preview is not None else 0

    def _sync_objects(self, selected_edit=-1):
        """Рамки правок поточної сторінки на перегляді (щоб їх можна було рухати)."""
        self.sel_edit = -1
        self.obj_map = []
        if self.work is None or self.preview is None or not len(self.work):
            return
        pno = min(self._page_no(), len(self.work) - 1)
        rot = self.work[pno].rotation_matrix
        rects = []
        for i, e in self.session.on_page(pno):
            if is_global(e):
                continue
            self.obj_map.append(i)
            rects.append(tuple(pymupdf.Rect(e["bbox"]) * rot))
        sel = self.obj_map.index(selected_edit) if selected_edit in self.obj_map else -1
        self.sel_edit = selected_edit if sel >= 0 else -1
        self.preview.set_objects(rects, sel, [kind_of(self.session.edits[i]) in ("text", "erase", "markup") for i in self.obj_map])
        self.preview.set_context_caps(self._context_caps(selected_edit if sel >= 0 else -1))

    def _context_caps(self, idx):
        """Які кнопки показувати на панелі біля вибраного об'єкта."""
        if idx < 0 or idx >= len(self.session.edits):
            return []
        kind = kind_of(self.session.edits[idx])
        if kind == "shape":
            return ["color", "thinner", "thicker", "duplicate", "delete"]
        return ["duplicate", "delete"]

    def _context_action(self, name):
        if name == "color":
            self.stroke_btn.click()
        elif name in ("thinner", "thicker"):
            step = 1.0 if name == "thicker" else -1.0
            self.width_spin.setValue(max(self.width_spin.minimum(), self.width_spin.value() + step))
        elif name == "duplicate":
            self.duplicate_selected()
        elif name == "delete":
            self.delete_selected()

    # --- пошук -----------------------------------------------------------------
    def focus_search(self):
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def search_run(self, *_):
        """Шукає текст у всьому документі (з урахуванням правок); перший збіг - найближчий до поточної сторінки."""
        self._search_doc = id(self.work)
        q = self.search_edit.text()
        self.matches = []
        if q and self.work is not None:
            for pno, page in enumerate(self.work):
                self.matches.extend((pno, r) for r in ops.search_page(page, q, self.search_case.isChecked()))
                if len(self.matches) > 5000:
                    break
        cur = self._page_no()
        self.match_idx = next((i for i, (p, _r) in enumerate(self.matches) if p >= cur), 0) if self.matches else -1
        self._search_show(goto=bool(self.matches))

    def _has_text(self):
        """Чи є в документі хоч якийсь текстовий шар (скан без OCR шукати нічим)."""
        return self.work is not None and any(p.get_text("text").strip() for p in self.work)

    def search_step(self, d):
        if not self.search_edit.text():
            return self.focus_search()
        if getattr(self, "_search_doc", None) != id(self.work):
            self.search_run()
            return
        if not self.matches:
            return
        self.match_idx = (self.match_idx + d) % len(self.matches)
        self._search_show(goto=True)

    def _search_show(self, goto=False):
        n = len(self.matches)
        q = self.search_edit.text()
        if not q:
            label = ""
        elif n:
            label = f"{self.match_idx + 1} / {n}"
        else:
            label = "немає" if self._has_text() else "немає тексту (OCR)"
        self.search_label.setText(label)
        self.search_label.setToolTip("У документі немає текстового шару: розпізнайте його дією «Розпізнати текст»"
                                     if label.startswith("немає тексту") else "")
        if goto and 0 <= self.match_idx < n and self.preview is not None:
            pno = self.matches[self.match_idx][0]
            if pno != self._page_no():
                self.preview.goto(pno)            # сам оновить підсвітку через _reload_regions
                return
        self._search_paint()

    def _search_paint(self):
        if self.preview is None or self.work is None or not len(self.work):
            return
        if getattr(self.preview, "_cont", lambda: False)():          # стрічка: збіги видно на всіх сторінках
            per = {}
            for i, (p, r) in enumerate(self.matches):
                rects, cur = per.setdefault(p, ([], -1))
                if i == self.match_idx:
                    per[p] = (rects, len(rects))
                rects.append(tuple(pymupdf.Rect(r) * self.work[p].rotation_matrix))
            return self.preview.set_found_pages(per)
        pno = min(self._page_no(), len(self.work) - 1)
        rot = self.work[pno].rotation_matrix
        rects, cur = [], -1
        for i, (p, r) in enumerate(self.matches):
            if p == pno:
                if i == self.match_idx:
                    cur = len(rects)
                rects.append(tuple(pymupdf.Rect(r) * rot))
        self.preview.set_found(rects, cur)

    def _reload_regions(self, *_):
        keep = self.sel_edit
        self.sel = -1
        self._set_editor(None)
        self.regions = []
        self._sync_objects(keep if self._keep_object else -1)
        if self.search_edit.text():
            if getattr(self, "_search_doc", None) != id(self.work):
                keep_idx = self.match_idx
                self.search_run()
                if self.matches:
                    self.match_idx = min(keep_idx, len(self.matches) - 1)
                    self._search_show()
            else:
                self._search_paint()
        if self.work is None or self.preview is None or not len(self.work):
            return
        page = self.work[min(self._page_no(), len(self.work) - 1)]
        self.regions = ops.extract_regions(page, self.mode.currentData())
        rot = page.rotation_matrix
        rects = [tuple(pymupdf.Rect(r["bbox"]) * rot) for r in self.regions]
        self.preview.set_pick_regions(rects, -1)
        if self.sel_edit >= 0:
            self._load_edit(self.session.edits[self.sel_edit])
        self._after_edits_changed()
        if not self.regions:
            self.info.setText("На цій сторінці немає тексту, який можна редагувати. "
                              "Для скану спершу виконайте «Розпізнати текст».")
        else:
            self.info.setText("Клацніть на текст у перегляді.")

    def _estimate_blur(self, bbox, use_original=False):
        """Розмиття оригінального тексту в області (pt); 0 - чіткий."""
        try:
            if use_original and self.src:
                with pymupdf.open(self.src) as d:
                    return ops.estimate_blur(d[self._page_no()], bbox)
            return ops.estimate_blur(self.work[self._page_no()], bbox)
        except Exception:
            return 0.0

    def _auto_blur(self):
        if 0 <= self.sel_edit < len(self.edits) and is_text(self.edits[self.sel_edit]):
            e = self.edits[self.sel_edit]
            box = e.get("src") or e["bbox"]
            self.blur_spin.setValue(self._estimate_blur(box, use_original=True))
        elif 0 <= self.sel < len(self.regions):
            self.blur_spin.setValue(self._estimate_blur(self.regions[self.sel]["bbox"]))

    def _picked(self, idx):
        self.sel_edit = -1
        self.preview.select_object(-1)
        if idx < 0 or idx >= len(self.regions):
            self.sel = -1
            self.preview.select_region(-1)
            self._set_editor(None)
            self._after_edits_changed()
            return
        self.sel = idx
        self.preview.select_region(idx)
        self._set_editor(self.regions[idx])
        self._after_edits_changed()

    def _object_selected(self, k):
        """Клацнули на рамку виправленого тексту (k - номер серед рамок сторінки)."""
        if not (0 <= k < len(self.obj_map)):
            return
        self._hide_inline()
        self.sel = -1
        self.preview.select_region(-1)
        self.sel_edit = self.obj_map[k]
        self._load_edit(self.session.edits[self.sel_edit])
        self._after_edits_changed()

    def _object_moved(self, k, frac):
        """Об'єкт перетягнули або змінили йому розмір."""
        if not (0 <= k < len(self.obj_map)) or self.work is None:
            return
        idx = self.obj_map[k]
        pno = min(self._page_no(), len(self.work) - 1)
        view = pymupdf.Rect(self.preview.frac_to_page(frac))
        bbox = tuple(view * self.work[pno].derotation_matrix)
        before = self.session.snapshot()
        self.session.set_geometry(idx, bbox)
        self._commit_or_rollback(before, idx)

    def _commit_or_rollback(self, before, keep_edit=-1):
        """Перебудовує документ; якщо не вдалося - повертає попередній стан правок."""
        if self._rebuild(keep_edit):
            return True
        self.session.restore(before)
        self.session.discard_last_history()
        self._rebuild(keep_edit)
        return False

    def btn_note_dummy(self):
        return self.btn_image

    def _load_other(self, e):
        for wdg in (self.text_edit, self.font_combo, self.size_spin, self.color_btn, self.bold,
                    self.italic, self.underline, self.strike, self.align, self.blur_spin, self.btn_blur_auto,
                    self.btn_apply):
            wdg.setEnabled(False)
        if e.get("kind") in ("markup", "note"):
            self.stroke = tuple(e.get("color", self.stroke))
            self._paint_swatch(self.stroke_btn, self.stroke)
            self.info.setText("Анотація: перетягніть, щоб перемістити; колір змінюйте кнопкою «Лінія»; "
                              "Delete - видалити." + (f" Текст нотатки: {e.get('text', '')}" if e.get("kind") == "note" else ""))
        elif e.get("kind") == "erase":
            self.info.setText("Гумка: область очищена. Перетягніть або змініть розмір рамки; "
                              "Delete або «Повернути оригінал» - повернути вміст.")
        else:
            self.info.setText("Зображення: перетягніть, щоб перемістити; маркери - змінити розмір; "
                              "Delete - видалити.")

    def _load_shape(self, e):
        """Вибрана фігура: показуємо її лінію/заливку, текстові поля вимикаємо."""
        for wdg in (self.text_edit, self.font_combo, self.size_spin, self.color_btn, self.bold,
                    self.italic, self.underline, self.strike, self.align, self.blur_spin, self.btn_blur_auto,
                    self.btn_apply):
            wdg.setEnabled(False)
        self._loading = True
        self.stroke = tuple(e.get("color", (0, 0, 0)))
        self.width_spin.setValue(float(e.get("width", 2.0)))
        self.fill_check.setChecked(bool(e.get("fill")))
        if e.get("fill"):
            self.fill = tuple(e["fill"])
        self._loading = False
        self._paint_swatch(self.stroke_btn, self.stroke)
        self._paint_swatch(self.fill_btn, self.fill)
        self.info.setText("Фігура: перетягніть, щоб перемістити; потягніть за маркери - змінити розмір; "
                          "колір, товщину й заливку змінюйте нижче; Delete - видалити.")

    def _load_edit(self, e):
        """Показує параметри вибраної правки в панелі."""
        if is_shape(e):
            return self._load_shape(e)
        if not is_text(e):
            return self._load_other(e)
        for wdg in (self.text_edit, self.font_combo, self.size_spin, self.color_btn, self.bold,
                    self.italic, self.underline, self.strike, self.align, self.blur_spin, self.btn_blur_auto,
                    self.btn_apply):
            wdg.setEnabled(True)
        self.color = tuple(e.get("color", (0, 0, 0)))
        self._paint_color()
        self.text_edit.setPlainText(e["text"])
        self.size_spin.setValue(round(e["size"] * 2) / 2)
        i = self.font_combo.findData(e.get("family", "sans"))
        self.font_combo.setCurrentIndex(max(i, 0))
        self.bold.setChecked(bool(e.get("bold")))
        self.italic.setChecked(bool(e.get("italic")))
        self.underline.setChecked(bool(e.get("underline")))
        self.strike.setChecked(bool(e.get("strike")))
        self.blur_spin.setValue(float(e.get("blur") or 0.0))
        j = self.align.findData(e.get("align", 0))
        self.align.setCurrentIndex(max(j, 0))
        self.info.setText("Виправлений текст: перетягніть рамку, щоб перемістити, потягніть за "
                          "маркери - щоб змінити розмір; або змініть текст і натисніть «Застосувати».")

    def _set_editor(self, reg):
        for wdg in (self.text_edit, self.font_combo, self.size_spin, self.color_btn, self.bold,
                    self.italic, self.underline, self.strike, self.align, self.blur_spin, self.btn_blur_auto,
                    self.btn_apply):
            wdg.setEnabled(reg is not None)
        if reg is None:
            self.text_edit.setPlainText("")
            self._hide_inline()
            return
        fam, bold, italic = ops.guess_font(reg["font"], reg["flags"])
        self.color = tuple(reg["color"])
        self._paint_color()
        self.text_edit.setPlainText(reg["text"])
        self.size_spin.setValue(round(reg["size"] * 2) / 2)
        self.font_combo.setCurrentIndex(0)
        self.bold.setChecked(bold)
        self.italic.setChecked(italic)
        self.underline.setChecked(False)
        self.strike.setChecked(False)
        self.blur_spin.setValue(self._estimate_blur(reg["bbox"]))     # підбираємо під розмитість оригіналу
        self.align.setCurrentIndex(self._guess_align(reg))
        self.info.setText(f"Шрифт у файлі: {reg['font']}, {reg['size']:.1f} pt. Пишіть прямо на сторінці "
                          f"(Ctrl+Enter - застосувати, Esc - закрити) або в полі нижче.")
        self.text_edit.setFocus()
        self._show_inline(reg["bbox"], reg["rotate"])

    def _guess_align(self, reg):
        if reg["rotate"] or reg["lines"] > 1 or self.work is None:
            return 0
        page = self.work[min(self._page_no(), len(self.work) - 1)]
        x0, _y0, x1, _y1 = reg["bbox"]
        pw = page.rect.width
        centred = abs((x0 + x1) / 2 - pw / 2) < 0.02 * pw and (x1 - x0) < 0.8 * pw
        return 1 if centred else 0

    # --- правки --------------------------------------------------------------
    def _build_edit(self, reg):
        fam = self.font_combo.currentData()
        if fam == "auto":
            fam = ops.guess_font(reg["font"], reg["flags"])[0]
        return {"page": self._page_no(), "bbox": reg["bbox"], "text": self.text_edit.toPlainText().rstrip(),
                "size": float(self.size_spin.value()), "family": fam, "bold": self.bold.isChecked(),
                "italic": self.italic.isChecked(), "underline": self.underline.isChecked(),
                "strike": self.strike.isChecked(), "blur": float(self.blur_spin.value()),
                "color": reg["color"], "align": self.align.currentData(), "rotate": reg["rotate"]}

    def _edit_from_panel(self, base):
        """Правка з параметрів панелі; base - dict із bbox/color/rotate (область або правка)."""
        fam = self.font_combo.currentData()
        if fam == "auto":
            fam = ops.guess_font(base.get("font", ""), base.get("flags", 0))[0]
        return {"page": self._page_no(), "bbox": base["bbox"], "src": base.get("src", base["bbox"]),
                "text": self.text_edit.toPlainText().rstrip(), "size": float(self.size_spin.value()),
                "family": fam, "bold": self.bold.isChecked(), "italic": self.italic.isChecked(),
                "underline": self.underline.isChecked(), "strike": self.strike.isChecked(),
                "blur": float(self.blur_spin.value()),
                "color": tuple(self.color), "align": self.align.currentData(), "rotate": base["rotate"]}

    def apply_edit(self):
        if self.work is None:
            return
        before = self.session.snapshot()
        if self.sel_edit >= 0 and not is_text(self.session.edits[self.sel_edit]):
            return
        if self.sel_edit >= 0:                 # змінюємо вибраний об'єкт
            idx = self.sel_edit
            self.session.replace(idx, self._edit_from_panel(self.session.edits[idx]))
            self._commit_or_rollback(before, idx)
            return
        if self.sel < 0 or self.sel >= len(self.regions):
            return
        reg = self.regions[self.sel]
        cx = (reg["bbox"][0] + reg["bbox"][2]) / 2
        cy = (reg["bbox"][1] + reg["bbox"][3]) / 2
        prev = self.session.find_at(self._page_no(), (cx, cy))
        if prev >= 0:                          # повторна правка тієї самої області - заміна
            self.session.replace(prev, self._edit_from_panel(self.session.edits[prev]))
            self._commit_or_rollback(before, prev)
        else:
            idx = self.session.add(self._edit_from_panel(reg))
            self._commit_or_rollback(before, idx)

    def delete_selected(self):
        """Прибирає вибраний текст зі сторінки (порожня правка)."""
        if self.work is None:
            return
        before = self.session.snapshot()
        if self.sel_edit >= 0 and (not is_text(self.session.edits[self.sel_edit])
                                   or self.session.edits[self.sel_edit].get("src", 0) is None):
            self.session.remove(self.sel_edit)           # фігура чи новий текст: просто прибираємо
            self._commit_or_rollback(before)
        elif self.sel_edit >= 0:
            idx = self.sel_edit
            e = dict(self.session.edits[idx], text="")
            self.session.replace(idx, e)
            self._commit_or_rollback(before, idx)
        elif 0 <= self.sel < len(self.regions):
            reg = self.regions[self.sel]
            e = self._edit_from_panel(reg)
            e["text"] = ""
            idx = self.session.add(e)
            self._commit_or_rollback(before, idx)

    def revert_selected(self):
        """Скасовує правку вибраного об'єкта: на сторінці знову оригінальний текст."""
        if self.sel_edit < 0 or self.work is None:
            return
        before = self.session.snapshot()
        self.session.remove(self.sel_edit)
        self._commit_or_rollback(before)

    def undo_last(self):
        if self.session.undo():
            self._rebuild()

    def redo_last(self):
        if self.session.redo():
            self._rebuild()

    def reset_edits(self):
        self.session.clear()
        self._rebuild()

    def _rebuild(self, keep_edit=-1):
        """Заново застосовує всі правки до оригіналу й показує результат у перегляді."""
        if not self.src:
            return False
        t0 = time.perf_counter()
        try:
            doc = pymupdf.open(self.src)
            ops.apply_text_edits(doc, self.edits)
        except Exception as e:
            self.status.setText(f"Не вдалося застосувати правку: {e}")
            return False
        t1 = time.perf_counter()
        old = self.work
        self.work = doc
        self.sel_edit = keep_edit
        self._keep_object = keep_edit >= 0
        try:
            self.preview.use_document(doc)      # сам викличе _reload_regions через page_changed
        finally:
            self._keep_object = False
        if old is not None:
            old.close()
        self._after_edits_changed()
        t2 = time.perf_counter()
        if t2 - t0 > 1.0:       # повільні перебудови видно в журналі
            logging.getLogger("suviy").info(
                "Редактор: правок %d, застосування %.1f с, показ %.1f с (%d стор.)",
                len(self.edits), t1 - t0, t2 - t1, len(doc))
        return True

    # --- виконання -----------------------------------------------------------
    def options(self):
        if not [e for e in self.edits if e.get("kind") != "annotimport"]:
            raise ValueError("Спочатку внесіть хоча б одну правку: клацніть на текст у перегляді, "
                             "змініть його і натисніть «Застосувати», додайте текст або намалюйте фігуру.")
        return {"edits": [dict(e) for e in self.edits]}

    def run(self, ctx):
        f = ctx.files[0]
        out = ctx.out_path(f.path, self.suffix, ".pdf")
        ops.edit_pdf(f.path, out, ctx.options["edits"])
        ctx.log(f"{f.name}: внесено правок: {len(ctx.options['edits'])} → {os.path.basename(out)}")
        return [out]


class PrintAction(Action):
    id = "print"
    title = "Друк"
    group = "Вивід"
    icon = "print"
    hint = ("Друкує вибрані PDF і зображення одним завданням на вибраному принтері "
            "(кількість копій, двосторонній друк і якість - у вікні друку).")

    def __init__(self):
        self.files = []
        self.printed = 0

    def accepts(self, files):
        if not files:
            return "Немає файлів"
        if any(f.kind not in (KIND_PDF, KIND_IMAGE) for f in files):
            return "Друкувати можна PDF і зображення"
        if any(f.error for f in files):
            return "Є файли з помилкою (пароль або пошкодження)"
        return None

    def refresh(self, files):
        self.files = list(files)

    def build_options(self, parent):
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QFormLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.scale = QtWidgets.QComboBox()
        self.scale.addItem("Вмістити в аркуш", printing.FIT)
        self.scale.addItem("Реальний розмір", printing.ACTUAL)
        self.rotate = QtWidgets.QCheckBox("Повертати сторінку під орієнтацію аркуша")
        self.rotate.setChecked(True)
        self.range = QtWidgets.QLineEdit()
        self.range.setPlaceholderText("порожньо - усі; приклад: 1-3, 5")
        lay.addRow("Масштаб:", self.scale)
        lay.addRow("", self.rotate)
        lay.addRow("Сторінки PDF:", self.range)
        return w

    def options(self):
        return {"mode": self.scale.currentData(), "rotate": self.rotate.isChecked(),
                "range": self.range.text().strip()}

    # у тестах підміняються: створення принтера й діалог його вибору
    def _make_printer(self):
        from PyQt5 import QtPrintSupport
        return QtPrintSupport.QPrinter(QtPrintSupport.QPrinter.HighResolution)

    def _ask_printer(self, printer, parent):
        from PyQt5 import QtPrintSupport
        return QtPrintSupport.QPrintDialog(printer, parent).exec_() == QtWidgets.QDialog.Accepted

    def prepare(self, parent, options):
        self.printed = 0
        try:
            for f in self.files:
                if f.is_pdf:
                    printing.page_numbers(options["range"], f.pages)
        except RuntimeError as e:
            QtWidgets.QMessageBox.warning(parent, self.title, f"{e}")
            return False
        printer = self._make_printer()
        if not self._ask_printer(printer, parent):
            return False
        dlg = QtWidgets.QProgressDialog("Друк…", "Скасувати", 0, 0, parent)
        dlg.setWindowTitle(self.title)
        dlg.setMinimumDuration(0)
        dlg.setWindowModality(QtCore.Qt.WindowModal)

        def progress(done, total):
            dlg.setMaximum(total)
            dlg.setValue(done)
            QtWidgets.QApplication.processEvents()
        try:
            self.printed = printing.print_files(
                printer, [f.path for f in self.files], options["range"], options["mode"],
                options["rotate"], progress, dlg.wasCanceled)
        except Exception as e:
            logger.exception("Друк")
            QtWidgets.QMessageBox.warning(parent, self.title, f"Не вдалося надрукувати: {e}")
            return False
        finally:
            dlg.close()
        return True

    def run(self, ctx):
        ctx.log(f"Надруковано сторінок: {self.printed}")
        return []


def default_actions():
    # порядок = порядок кнопок у сітці й швидких клавіш Ctrl+1…9 (по три в категорії)
    return [MergeAction(), SplitAction(), RotateAction(),
            CropAction(), CompressAction(), ConvertAction(),
            EditTextAction(), OcrAction(), TranslateAction(), PrintAction()]

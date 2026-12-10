"""Дії над файлами робочого простору.

Кожна дія знає, до яких файлів вона застосовна (accepts), має власну панель
параметрів і метод run(), що створює НОВІ файли поруч з оригіналами.
"""
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Callable

import pymupdf
from PyQt5 import QtCore, QtWidgets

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
from modules.workspace import ops, printing
from ui_icons import set_icon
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
    title = "Редагувати текст"
    group = "Текст"
    icon = "edit"
    hint = ("Клацніть на текст у перегляді, виправте його праворуч і натисніть «Застосувати» - "
            "правка одразу видна. «Виконати» збереже новий PDF. Шрифт підбирається найближчий "
            "до оригіналу (вбудований у файл шрифт повторно використати не вдається).")
    suffix = "_ред"

    def __init__(self):
        self.preview = None
        self.src = None
        self.work = None
        self.edits = []
        self.regions = []
        self.sel = -1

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
        preview.set_pick_mode(True)
        preview.region_picked.connect(self._picked)
        preview.page_changed.connect(self._reload_regions)

    def detach_preview(self, preview):
        try:
            preview.region_picked.disconnect(self._picked)
            preview.page_changed.disconnect(self._reload_regions)
        except TypeError:
            pass
        preview.set_pick_mode(False)
        preview.use_document(None)
        self._close_work()
        self.src, self.edits, self.regions, self.sel = None, [], [], -1
        self.preview = None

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
        self.edits = []
        self.src = path
        old = self.work
        self.work = None
        if path:
            try:
                self.work = pymupdf.open(path)
            except Exception as e:
                self.status.setText(f"Не вдалося відкрити файл: {e}")
        self.preview.use_document(self.work) if self.work is not None else self.preview.use_document(None)
        if old is not None:
            old.close()
        self._after_edits_changed()

    # --- інтерфейс -----------------------------------------------------------
    def build_options(self, parent):
        w = QtWidgets.QWidget(parent)
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Що вибирати:"))
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("Рядок", "line")
        self.mode.addItem("Абзац (текст переформатується)", "block")
        self.mode.currentIndexChanged.connect(lambda _=0: self._reload_regions())
        row.addWidget(self.mode, 1)
        lay.addLayout(row)
        self.info = QtWidgets.QLabel("Клацніть на текст у перегляді.")
        self.info.setObjectName("MutedLabel")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.text_edit = QtWidgets.QPlainTextEdit()
        self.text_edit.setFixedHeight(64)
        self.text_edit.setEnabled(False)
        lay.addWidget(self.text_edit)
        frow = QtWidgets.QHBoxLayout()
        self.font_combo = QtWidgets.QComboBox()
        for key, label in ops.FONT_CHOICES:
            self.font_combo.addItem(label, key)
        self.size_spin = QtWidgets.QDoubleSpinBox()
        self.size_spin.setRange(4.0, 200.0)
        self.size_spin.setSingleStep(0.5)
        self.size_spin.setSuffix(" pt")
        self.bold = QtWidgets.QCheckBox("Ж")
        self.italic = QtWidgets.QCheckBox("К")
        self.align = QtWidgets.QComboBox()
        for v, t in ((0, "Ліворуч"), (1, "По центру"), (2, "Праворуч")):
            self.align.addItem(t, v)
        for cb in (self.font_combo, self.align, self.mode):
            cb.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
        self.font_combo.setMinimumContentsLength(12)
        for wdg in (self.font_combo, self.size_spin, self.bold, self.italic, self.align):
            frow.addWidget(wdg)
            wdg.setEnabled(False)
        lay.addLayout(frow)
        brow = QtWidgets.QHBoxLayout()
        self.btn_apply = QtWidgets.QPushButton("Застосувати")
        self.btn_apply.setObjectName("BtnPrimary")
        set_icon(self.btn_apply, "check")
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self.apply_edit)
        self.btn_undo = QtWidgets.QPushButton("Відмінити")
        self.btn_undo.setObjectName("BtnSecondary")
        set_icon(self.btn_undo, "undo")
        self.btn_undo.clicked.connect(self.undo_last)
        self.btn_reset = QtWidgets.QPushButton("Скинути")
        self.btn_reset.setObjectName("BtnDanger")
        set_icon(self.btn_reset, "clear")
        self.btn_reset.clicked.connect(self.reset_edits)
        for b in (self.btn_apply, self.btn_undo, self.btn_reset):
            brow.addWidget(b)
        lay.addLayout(brow)
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self._after_edits_changed()
        return w

    def _after_edits_changed(self):
        if not hasattr(self, "btn_undo"):
            return
        n = len(self.edits)
        self.btn_undo.setEnabled(n > 0)
        self.btn_reset.setEnabled(n > 0)
        self.status.setText(f"Правок: {n}" if n else "Правок поки немає.")

    # --- області тексту ------------------------------------------------------
    def _page_no(self):
        return self.preview.page if self.preview is not None else 0

    def _reload_regions(self, *_):
        self.sel = -1
        self._set_editor(None)
        self.regions = []
        if self.work is None or self.preview is None or not len(self.work):
            return
        page = self.work[min(self._page_no(), len(self.work) - 1)]
        self.regions = ops.extract_regions(page, self.mode.currentData())
        rot = page.rotation_matrix
        rects = [tuple(pymupdf.Rect(r["bbox"]) * rot) for r in self.regions]
        self.preview.set_pick_regions(rects, -1)
        if not self.regions:
            self.info.setText("На цій сторінці немає тексту, який можна редагувати. "
                              "Для скану спершу виконайте «Розпізнати текст».")
        else:
            self.info.setText("Клацніть на текст у перегляді.")

    def _picked(self, idx):
        if idx < 0 or idx >= len(self.regions):
            self.sel = -1
            self.preview.select_region(-1)
            self._set_editor(None)
            return
        self.sel = idx
        self.preview.select_region(idx)
        self._set_editor(self.regions[idx])

    def _set_editor(self, reg):
        for wdg in (self.text_edit, self.font_combo, self.size_spin, self.bold, self.italic,
                    self.align, self.btn_apply):
            wdg.setEnabled(reg is not None)
        if reg is None:
            self.text_edit.setPlainText("")
            return
        fam, bold, italic = ops.guess_font(reg["font"], reg["flags"])
        self.text_edit.setPlainText(reg["text"])
        self.size_spin.setValue(round(reg["size"] * 2) / 2)
        self.font_combo.setCurrentIndex(0)
        self.bold.setChecked(bold)
        self.italic.setChecked(italic)
        self.align.setCurrentIndex(self._guess_align(reg))
        self.info.setText(f"Шрифт у файлі: {reg['font']}, {reg['size']:.1f} pt. Виправте текст і застосуйте.")
        self.text_edit.setFocus()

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
                "italic": self.italic.isChecked(), "color": reg["color"], "align": self.align.currentData(),
                "rotate": reg["rotate"]}

    def apply_edit(self):
        if self.sel < 0 or self.sel >= len(self.regions) or self.work is None:
            return
        reg = self.regions[self.sel]
        new = self._build_edit(reg)
        cx = (reg["bbox"][0] + reg["bbox"][2]) / 2
        cy = (reg["bbox"][1] + reg["bbox"][3]) / 2
        previous = None
        for i, e in enumerate(self.edits):
            if e["page"] == new["page"] and pymupdf.Rect(e["bbox"]).contains(pymupdf.Point(cx, cy)):
                previous = (i, e)
                break
        if previous is not None:          # повторна правка тієї самої області - заміна
            i, e = previous
            backup = dict(e)
            new["bbox"] = e["bbox"]
            self.edits[i] = new
        else:
            backup = None
            self.edits.append(new)
        if not self._rebuild():
            # правка не вдалася - повертаємо попередній стан
            if backup is not None:
                self.edits[previous[0]] = backup
            else:
                self.edits.pop()
            self._rebuild()

    def undo_last(self):
        if self.edits:
            self.edits.pop()
            self._rebuild()

    def reset_edits(self):
        self.edits = []
        self._rebuild()

    def _rebuild(self):
        """Заново застосовує всі правки до оригіналу й показує результат у перегляді."""
        if not self.src:
            return False
        try:
            doc = pymupdf.open(self.src)
            ops.apply_text_edits(doc, self.edits)
        except Exception as e:
            self.status.setText(f"Не вдалося застосувати правку: {e}")
            return False
        old = self.work
        self.work = doc
        self.preview.use_document(doc)      # сам викличе _reload_regions через page_changed
        if old is not None:
            old.close()
        self._after_edits_changed()
        return True

    # --- виконання -----------------------------------------------------------
    def options(self):
        if not self.edits:
            raise ValueError("Спочатку внесіть хоча б одну правку: клацніть на текст у перегляді, "
                             "змініть його і натисніть «Застосувати».")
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

"""Дії над файлами робочого простору.

Кожна дія знає, до яких файлів вона застосовна (accepts), має власну панель
параметрів і метод run(), що створює НОВІ файли поруч з оригіналами.
"""
import os
import threading
from dataclasses import dataclass, field
from typing import Callable

from PyQt5 import QtWidgets

from modules.common.outputs import resolve_output_path
from modules.pdf_compressor.compressor_core import (
    COMPRESSION_PRESETS, DEFAULT_PRESET_KEY, compress_pdf_file, format_size)
from modules.pdf_merge.merge_core import merge_pdfs
from modules.pdf_split.split_core import (
    MODE_BOOKMARKS, MODE_EACH, MODE_EVERY_N, MODE_RANGES, parse_ranges, split_pdf)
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
        if ext:
            name = os.path.splitext(name)[0] + ext
        return resolve_output_path(self.target_dir(src), name, suffix, self.used, False)


class Action:
    id = ""
    title = ""
    group = ""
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
    group = "Розмір"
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
    group = "Сторінки"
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


def default_actions():
    return [CompressAction(), MergeAction(), SplitAction(), RotateAction(), CropAction()]

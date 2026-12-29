"""
Чиста логіка конвертацій (без GUI). Кожна функція приймає шлях вхідного
файлу й повертає список створених файлів; у разі проблем піднімає
RuntimeError зі зрозумілим текстом.

Office -> PDF (Word/Excel/PowerPoint): Microsoft Office через COM (Windows),
а якщо його немає - LibreOffice у фоновому режимі. Готового якісного
Python-рішення без офісного пакета не існує. Якщо немає жодного - показуємо
коротку підказку.
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile

import pymupdf

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(SCRIPT_DIR))
_FONT_CANDIDATES = [
    os.path.join(_ROOT, "DejaVuSans.ttf"),
    os.path.join(_ROOT, "modules", "pdf_translator", "DejaVuSans.ttf"),
    os.path.join(os.path.dirname(SCRIPT_DIR), "pdf_translator", "DejaVuSans.ttf"),
    r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
FONT_PATH = next((p for p in _FONT_CANDIDATES if os.path.isfile(p)), None)

OFFICE_HINT = (
    "Для конвертації Word/Excel/PowerPoint у PDF потрібен Microsoft Office "
    "або LibreOffice (безкоштовний): https://www.libreoffice.org/download/\n"
    "Встановіть один із них і спробуйте ще раз.")


# --------------------------------------------------------- LibreOffice --
def find_soffice():
    for name in ("soffice", "libreoffice"):
        p = shutil.which(name)
        if p:
            return p
    candidates = []
    if os.name == "nt":
        for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            base = os.environ.get(var)
            if base:
                candidates.append(os.path.join(
                    base, "LibreOffice", "program", "soffice.exe"))
    elif sys.platform == "darwin":
        candidates.append("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    for p in candidates:
        if os.path.isfile(p):
            return p
    return None


# ----------------------------------------------------------- MS Office --
# Microsoft Office керується через COM з PowerShell (додаткових Python-
# пакетів не потрібно). Шляхи передаємо через змінні середовища, щоб не
# мучитися з лапками. Працює лише на Windows, де встановлено відповідну
# програму (Word / Excel / PowerPoint).
_MS_APPS = {
    # розширення -> (ProgID, скрипт)
    "word": ("Word.Application", r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject Word.Application
try {
  $app.Visible = $false; $app.DisplayAlerts = 0
  $doc = $app.Documents.Open($env:CONV_SRC, $false, $true)
  try { $doc.ExportAsFixedFormat($env:CONV_OUT, 17) } finally { $doc.Close(0) }
} finally { $app.Quit() }
"""),
    "excel": ("Excel.Application", r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject Excel.Application
try {
  $app.Visible = $false; $app.DisplayAlerts = $false
  $wb = $app.Workbooks.Open($env:CONV_SRC, 0, $true)
  try { $wb.ExportAsFixedFormat(0, $env:CONV_OUT) } finally { $wb.Close($false) }
} finally { $app.Quit() }
"""),
    "powerpoint": ("PowerPoint.Application", r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject PowerPoint.Application
try {
  $pres = $app.Presentations.Open($env:CONV_SRC, $true, $false, $false)
  try { $pres.SaveAs($env:CONV_OUT, 32) } finally { $pres.Close() }
} finally { $app.Quit() }
"""),
}
_EXT_TO_MS = {
    ".doc": "word", ".docx": "word", ".rtf": "word", ".odt": "word",
    ".xls": "excel", ".xlsx": "excel", ".csv": "excel", ".ods": "excel",
    ".ppt": "powerpoint", ".pptx": "powerpoint", ".odp": "powerpoint",
}


def _ms_office_available(kind):
    if os.name != "nt":
        return False
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, _MS_APPS[kind][0]))
        return True
    except OSError:
        return False


def _office_via_ms(src, out_path, kind):
    powershell = shutil.which("powershell") or "powershell"
    env = dict(os.environ, CONV_SRC=os.path.abspath(src),
               CONV_OUT=os.path.abspath(out_path))
    try:
        proc = subprocess.run(
            [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-Command", _MS_APPS[kind][1]],
            capture_output=True, text=True, timeout=300, env=env,
            creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Microsoft Office не відповів за 5 хвилин.")
    if proc.returncode != 0 or not os.path.isfile(out_path):
        raise RuntimeError(
            "Microsoft Office не зміг конвертувати файл. "
            + (proc.stderr or proc.stdout or "").strip()[-300:])


def _office_via_libreoffice(src, out_path, fmt="pdf"):
    soffice = find_soffice()
    with tempfile.TemporaryDirectory() as tmp:
        profile = os.path.join(tmp, "profile")
        outdir = os.path.join(tmp, "out")
        os.makedirs(outdir)
        # Окремий профіль - щоб не конфліктувати з уже відкритим LibreOffice.
        profile_url = "file:///" + profile.replace("\\", "/").lstrip("/")
        cmd = [soffice, f"-env:UserInstallation={profile_url}", "--headless",
               "--convert-to", fmt, "--outdir", outdir, src]
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # без чорного вікна консолі
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=300, **kwargs)
        except subprocess.TimeoutExpired:
            raise RuntimeError("LibreOffice не відповів за 5 хвилин.")
        produced = glob.glob(os.path.join(outdir, "*." + fmt))
        if not produced:
            msg = (proc.stderr or proc.stdout or "").strip()[-300:]
            raise RuntimeError(f"LibreOffice не зміг конвертувати файл. {msg}")
        shutil.move(produced[0], out_path)


SHEET_EXT = (".xlsx", ".xlsm", ".xls", ".ods", ".csv")
FIT_MODES = ("width", "height", "page", "none")
ORIENTATIONS = ("auto", "portrait", "landscape")
_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
# Порядок дочірніх елементів аркуша за специфікацією (потрібен для вставки pageSetup).
_SHEET_ORDER = ("sheetPr", "dimension", "sheetViews", "sheetFormatPr", "cols", "sheetData",
                "sheetCalcPr", "sheetProtection", "protectedRanges", "scenarios", "autoFilter",
                "sortState", "dataConsolidate", "customSheetViews", "mergeCells", "phoneticPr",
                "conditionalFormatting", "dataValidations", "hyperlinks", "printOptions",
                "pageMargins", "pageSetup", "headerFooter", "rowBreaks", "colBreaks",
                "customProperties", "cellWatches", "ignoredErrors", "smartTags", "drawing",
                "legacyDrawing", "legacyDrawingHF", "drawingHF", "picture", "oleObjects",
                "controls", "webPublishItems", "tableParts", "extLst")


def _patch_sheet_xml(data, fit, orientation):
    """Задає в XML аркуша вписування у сторінку та орієнтацію. Працюємо з самим
    XML, а не через openpyxl, щоб не втратити діаграми й зображення."""
    from lxml import etree
    root = etree.fromstring(data)
    q = lambda tag: f"{{{_NS_MAIN}}}{tag}"

    def child(tag):
        el = root.find(q(tag))
        if el is not None:
            return el
        el = etree.Element(q(tag))
        pos = _SHEET_ORDER.index(tag)
        idx = 0
        for i, c in enumerate(root):
            name = etree.QName(c).localname
            if name in _SHEET_ORDER and _SHEET_ORDER.index(name) < pos:
                idx = i + 1
        root.insert(idx, el)
        return el

    if fit != "none":
        sp = child("sheetPr")
        psp = sp.find(q("pageSetUpPr"))
        if psp is None:
            psp = etree.SubElement(sp, q("pageSetUpPr"))
        psp.set("fitToPage", "1")
    ps = child("pageSetup") if (fit != "none" or orientation != "auto") else None
    if ps is not None:
        if fit != "none":
            ps.attrib.pop("scale", None)
            ps.set("fitToWidth", "0" if fit == "height" else "1")
            ps.set("fitToHeight", "0" if fit == "width" else "1")
        if orientation != "auto":
            ps.set("orientation", orientation)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def spreadsheet_page_setup(src, dst, fit="width", orientation="auto"):
    """Копія .xlsx з налаштуванням друку: fit = width|height|page|none,
    orientation = auto|portrait|landscape (auto - як у файлі)."""
    import zipfile
    if fit not in FIT_MODES or orientation not in ORIENTATIONS:
        raise ValueError("Невідомий режим вписування або орієнтації.")
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.startswith("xl/worksheets/") and item.filename.endswith(".xml") \
                    and "/_rels/" not in item.filename:
                data = _patch_sheet_xml(data, fit, orientation)
            zout.writestr(item, data)
    return dst


def _spreadsheet_to_xlsx(src, tmp):
    """.xlsx/.xlsm беремо як є; .xls/.ods/.csv спершу перетворюємо через LibreOffice."""
    ext = os.path.splitext(src)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        return src
    if not find_soffice():
        raise RuntimeError("Для вписування на сторінку цього типу таблиць потрібен LibreOffice.\n"
                           + OFFICE_HINT)
    out = os.path.join(tmp, "sheet.xlsx")
    _office_via_libreoffice(src, out, fmt="xlsx")
    return out


def _page_is_blank(page):
    """Немає тексту й зображень, а намальовано щонайбільше сітку (прямі лінії й прямокутники: рамки та
    заливка порожніх клітинок). Діаграми містять підписи або криві, тож такими не вважаються."""
    if page.get_text("text").strip() or page.get_images():
        return False
    return all(it[0] in ("l", "re") for d in page.get_drawings() for it in d["items"])


def drop_blank_pages(pdf_path):
    """Прибирає зі згенерованого PDF «порожні» сторінки. Офісні пакети додають їх для широких аркушів:
    або коли не вдається втиснутися в мінімальний масштаб вписування, або коли далеко праворуч є
    відформатовані клітинки без даних. Повертає кількість видалених сторінок; якщо порожнє все - файл
    не чіпає."""
    with pymupdf.open(pdf_path) as doc:
        blank = [i for i, p in enumerate(doc) if _page_is_blank(p)]
        if not blank or len(blank) == len(doc):
            return 0
        doc.delete_pages(blank)
        tmp = pdf_path + ".tmp"
        doc.save(tmp, garbage=3, deflate=True)
    os.replace(tmp, pdf_path)
    return len(blank)


def _office_to_pdf_raw(src, out_path):
    kind = _EXT_TO_MS.get(os.path.splitext(src)[1].lower())
    errors = []
    if kind and _ms_office_available(kind):
        try:
            _office_via_ms(src, out_path, kind)
            return
        except RuntimeError as e:
            errors.append(str(e))
    if find_soffice():
        _office_via_libreoffice(src, out_path)
        return
    raise RuntimeError(("\n".join(errors) + "\n" if errors else "") + OFFICE_HINT)


def office_to_pdf(src, out_path, fit="width", orientation="auto", **_):
    """Word/Excel/PowerPoint -> PDF. Порядок: Microsoft Office (якщо є на
    Windows) -> LibreOffice. Для таблиць fit (width|height|page|none) і
    orientation (auto|portrait|landscape) керують розбиттям на сторінки."""
    is_sheet = os.path.splitext(src)[1].lower() in SHEET_EXT
    with tempfile.TemporaryDirectory() as tmp:
        if is_sheet and (fit != "none" or orientation != "auto"):
            patched = os.path.join(tmp, "fit.xlsx")
            spreadsheet_page_setup(_spreadsheet_to_xlsx(src, tmp), patched, fit, orientation)
            src = patched
        _office_to_pdf_raw(src, out_path)
    if is_sheet:
        drop_blank_pages(out_path)
    return [out_path]


# ----------------------------------------------------------------- PDF -> --
def pdf_to_images(src, out_path, fmt="png", dpi=200, **_):
    """out_path - шаблон шляху БЕЗ розширення сторінки: файли
    <out_path>_001.<fmt>, <out_path>_002.<fmt>, ..."""
    fmt = fmt.lower()
    zoom = dpi / 72.0
    created = []
    with pymupdf.open(src) as doc:
        digits = max(3, len(str(len(doc))))
        for i, page in enumerate(doc, 1):
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            path = f"{out_path}_{i:0{digits}d}.{fmt}"
            if fmt in ("jpg", "jpeg"):
                pix.save(path, jpg_quality=92)
            else:
                pix.save(path)
            created.append(path)
    return created


def pdf_to_txt(src, out_path, **_):
    parts = []
    with pymupdf.open(src) as doc:
        for page in doc:
            # sort=True: Word/LibreOffice кладуть латиницю й кирилицю в окремі фрагменти з різними шрифтами,
            # без сортування рядок «Абзац 0: Lorem ipsum» розсипається на шматки в довільному порядку
            parts.append(page.get_text("text", sort=True).rstrip())
    text = "\n\n".join(p for p in parts)
    if not text.strip():
        raise RuntimeError(
            "У PDF немає текстового шару (схоже, це скан). Спершу "
            "розпізнайте його у вкладці «Розпізнавання тексту PDF».")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    return [out_path]


def _is_scan_with_text_layer(doc):
    """PDF після OCR: сторінки - це сканована картинка на всю сторінку з
    невидимим текстовим шаром. pdf2docx такий текст ігнорує (бачить лише
    картинку), тому для таких файлів потрібне власне перетворення."""
    text_pages = scans = 0
    for page in doc:
        if not page.get_text("text").strip():
            continue
        text_pages += 1
        area = page.rect.width * page.rect.height
        covered = 0.0
        for info in page.get_image_info():
            r = pymupdf.Rect(info["bbox"]) & page.rect
            covered = max(covered, r.width * r.height)
        if area > 0 and covered / area >= 0.7:
            scans += 1
    return text_pages > 0 and scans / text_pages >= 0.5


def _text_layer_to_docx(doc, out_path):
    """DOCX з розпізнаного тексту: абзаци у порядку читання, розрив сторінки
    між сторінками PDF. Картинок сторінок у документ не кладемо."""
    import docx
    from docx.shared import Pt, Cm
    from docx.enum.text import WD_BREAK
    from modules.pdf_translator.pdf_layout import extract_lines_from_page
    from modules.pdf_translator.paragraphs import group_lines, join_paragraph

    out = docx.Document()
    if len(doc):
        r = doc[0].rect
        sec = out.sections[0]
        sec.page_width, sec.page_height = Pt(r.width), Pt(r.height)
        for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            setattr(sec, side, Cm(1.5))
    for pno, page in enumerate(doc):
        lines = extract_lines_from_page(page)
        # Розмір/гарнітура невидимого OCR-шару нерівні від рядка до рядка,
        # тому для групування в абзаци лишаємо лише геометрію.
        geometry = [{"text": ln["text"], "bbox": ln["bbox"]} for ln in lines]
        for group in group_lines(geometry):
            text = join_paragraph([lines[i]["text"] for i in group])
            if not text:
                continue
            para = out.add_paragraph()
            run = para.add_run(text)
            size = lines[group[0]].get("size")
            if size:
                run.font.size = Pt(max(6, min(float(size), 28)))
        if pno < len(doc) - 1:
            out.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    out.save(out_path)


def pdf_to_docx(src, out_path, **_):
    with pymupdf.open(src) as doc:
        if _is_scan_with_text_layer(doc):
            _text_layer_to_docx(doc, out_path)
            return [out_path]
    try:
        from pdf2docx import Converter
    except ImportError:
        raise RuntimeError("Не встановлено пакет pdf2docx.")
    cv = Converter(src)
    try:
        cv.convert(out_path)
    finally:
        cv.close()
    return [out_path]


def _good_text_table(rows):
    """Відсіює "таблиці", знайдені за вирівнюванням тексту, які насправді
    є звичайним абзацом: потрібно >=3 рядків, >=2 колонок і щільне
    заповнення."""
    rows = [r for r in rows if any((c or "").strip() for c in r)]
    if len(rows) < 3:
        return None
    cols = max(len(r) for r in rows)
    if cols < 2:
        return None
    filled = sum(1 for r in rows for c in r if (c or "").strip())
    return rows if filled / (len(rows) * cols) >= 0.5 else None


def pdf_to_xlsx(src, out_path, **_):
    """Знаходить таблиці на сторінках (PyMuPDF find_tables) і кладе кожну
    на окремий аркуш: "С1 Т1", "С1 Т2", ... (сторінка, таблиця).
    Спершу шукає таблиці з лініями; якщо в документі їх немає зовсім -
    повторює пошук за вирівнюванням тексту (таблиці без рамок)."""
    import openpyxl

    def collect(strategy):
        found = []
        with pymupdf.open(src) as doc:
            for pno, page in enumerate(doc, 1):
                try:
                    tables = page.find_tables(strategy=strategy).tables
                except Exception:
                    tables = []
                for tno, table in enumerate(tables, 1):
                    rows = table.extract()
                    if strategy == "text":
                        rows = _good_text_table(rows or [])
                    if rows:
                        found.append((pno, tno, rows))
        return found

    found = collect("lines") or collect("text")
    if not found:
        raise RuntimeError(
            "Таблиць у PDF не знайдено (для сканів спершу виконайте OCR).")
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for pno, tno, rows in found:
        ws = wb.create_sheet(f"С{pno} Т{tno}"[:31])
        for row in rows:
            ws.append([_cell_value(c) for c in row])
    wb.save(out_path)
    return [out_path]


def _cell_value(value):
    if value is None:
        return None
    text = " ".join(str(value).split())
    try:
        number = float(text.replace(" ", "").replace(",", "."))
        return int(number) if number.is_integer() and "." not in text \
            and "," not in text else number
    except ValueError:
        return text


def _page_is_scan(page):
    """Сторінка - картинка на (майже) всю сторінку з текстовим шаром."""
    if not page.get_text("text").strip():
        return False
    area = page.rect.width * page.rect.height
    covered = 0.0
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        covered = max(covered, r.width * r.height)
    return area > 0 and covered / area >= 0.7


def _render_without_text(page, lines, zoom, path):
    """Малює сторінку без тексту (картинки й векторна графіка лишаються) -
    це фон слайда, поверх якого лягають редаговані текстові блоки."""
    tmp = pymupdf.open()
    try:
        tmp.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        pg = tmp[0]
        for ln in lines:
            pg.add_redact_annot(pymupdf.Rect(ln["bbox"]), fill=False)
        pg.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(path)
    finally:
        tmp.close()


def pdf_to_pptx(src, out_path, dpi=150, **_):
    """Кожна сторінка PDF - слайд із РЕДАГОВАНИМИ текстовими блоками.

    * Звичайний PDF: фон - сторінка без тексту (зображення й графіка), поверх
      нього абзаци у вигляді текстових полів у тих самих місцях.
    * PDF після OCR (скан + невидимий текст): слайд містить лише розпізнаний
      текст, без картинки скану (інакше текст дублювався б).
    * Сторінка без тексту: картинка сторінки.
    """
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_AUTO_SIZE
    from pptx.util import Emu, Pt
    from modules.pdf_translator.pdf_layout import extract_lines_from_page
    from modules.pdf_translator.paragraphs import group_lines, join_paragraph

    EMU = 12700  # 1 pt
    prs = Presentation()
    with pymupdf.open(src) as doc, tempfile.TemporaryDirectory() as tmp:
        if len(doc):
            r = doc[0].rect
            prs.slide_width = Emu(int(r.width * EMU))
            prs.slide_height = Emu(int(r.height * EMU))
        blank = prs.slide_layouts[6]
        zoom = dpi / 72.0
        for i, page in enumerate(doc, 1):
            slide = prs.slides.add_slide(blank)
            lines = extract_lines_from_page(page)
            img = os.path.join(tmp, f"p{i}.png")
            if not lines:
                page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(img)
                slide.shapes.add_picture(img, 0, 0, prs.slide_width, prs.slide_height)
                continue
            if not _page_is_scan(page):
                _render_without_text(page, lines, zoom, img)
                slide.shapes.add_picture(img, 0, 0, prs.slide_width, prs.slide_height)
            for group in group_lines(lines):
                text = join_paragraph([lines[k]["text"] for k in group])
                if not text:
                    continue
                x0 = min(lines[k]["bbox"][0] for k in group)
                y0 = min(lines[k]["bbox"][1] for k in group)
                x1 = max(lines[k]["bbox"][2] for k in group)
                y1 = max(lines[k]["bbox"][3] for k in group)
                first = lines[group[0]]
                width = (x1 - x0) * 1.05 + 4  # запас: інший шрифт ширший
                box = slide.shapes.add_textbox(
                    Emu(int(x0 * EMU)), Emu(int(y0 * EMU)),
                    Emu(int(width * EMU)), Emu(int(max(y1 - y0, 8) * EMU)))
                tf = box.text_frame
                tf.word_wrap = True
                tf.auto_size = MSO_AUTO_SIZE.NONE
                tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                run = tf.paragraphs[0].add_run()
                run.text = text
                run.font.size = Pt(max(5, min(float(first.get("size") or 12), 96)))
                run.font.name = "Arial"
                run.font.bold = bool(first.get("bold"))
                color = int(first.get("color") or 0)
                run.font.color.rgb = RGBColor((color >> 16) & 255, (color >> 8) & 255, color & 255)
    prs.save(out_path)
    return [out_path]


# ------------------------------------------------------ Markdown <-> PDF --
def md_to_pdf(src, out_path, **kw):
    from modules.pdf_convert.markdown_conv import md_to_pdf as f
    return f(src, out_path, **kw)


def pdf_to_md(src, out_path, **kw):
    from modules.pdf_convert.markdown_conv import pdf_to_md as f
    return f(src, out_path, **kw)


# --------------------------------------------------------- TXT -> PDF --
def _read_text(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1251", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def txt_to_pdf(src, out_path, fontsize=11, **_):
    text = _read_text(src).replace("\t", "    ")
    if FONT_PATH:
        font = pymupdf.Font(fontfile=FONT_PATH)
        fontname = "body"
    else:
        font = pymupdf.Font("helv")
        fontname = "helv"
    width, height = pymupdf.paper_size("a4")
    margin = 56
    max_w = width - 2 * margin
    line_h = fontsize * 1.35

    lines = []
    for para in text.splitlines():
        if not para.strip():
            lines.append("")
            continue
        current = ""
        for word in para.split(" "):
            trial = word if not current else current + " " + word
            if font.text_length(trial, fontsize) <= max_w:
                current = trial
                continue
            if current:
                lines.append(current)
            # дуже довге слово - ріжемо по символах
            while font.text_length(word, fontsize) > max_w:
                n = len(word)
                while n > 1 and font.text_length(word[:n], fontsize) > max_w:
                    n -= 1
                lines.append(word[:n])
                word = word[n:]
            current = word
        lines.append(current)

    per_page = max(1, int((height - 2 * margin) // line_h))
    doc = pymupdf.open()
    try:
        for start in range(0, max(len(lines), 1), per_page):
            page = doc.new_page(width=width, height=height)
            if FONT_PATH:
                page.insert_font(fontname=fontname, fontfile=FONT_PATH)
            y = margin + fontsize
            for line in lines[start:start + per_page]:
                if line:
                    page.insert_text((margin, y), line, fontname=fontname,
                                     fontsize=fontsize)
                y += line_h
        doc.save(out_path, garbage=3, deflate=True)
    finally:
        doc.close()
    return [out_path]

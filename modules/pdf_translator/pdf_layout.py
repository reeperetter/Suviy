"""Шрифти та геометрія: пошук Unicode-шрифту, рядки текстового шару PDF,
підбір розміру шрифту, колір фону під перекладений текст."""
import os

import pymupdf

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# DejaVuSans.ttf фізично лежить у КОРЕНІ репозиторію (поруч із main.py), а
# не в modules/pdf_translator/. У зібраному --onedir/--onefile застосунку
# це не впадало в очі, бо build.yml явно копіює файл саме сюди через
# --add-data "DejaVuSans.ttf;modules/pdf_translator" - але при запуску з
# сирого коду такого копіювання ніхто не робить, SCRIPT_DIR/DejaVuSans.ttf
# просто не існує, і пошук одразу провалювався в FALLBACK_FONTS (жорстко
# прописані системні шляхи, яких на конкретній машині може й не бути -
# звідси "Не знайдено TTF-шрифт з підтримкою кирилиці" при запуску з коду).
# Перевіряємо обидва місця, щоб працювало і так, і так, незалежно від
# того, чи є той самий --add-data у build.yml.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(SCRIPT_DIR))
_BUNDLED_FONT_CANDIDATES = [
    os.path.join(SCRIPT_DIR, "DejaVuSans.ttf"),
    os.path.join(_PROJECT_ROOT, "DejaVuSans.ttf"),
]
BUNDLED_FONT = next((p for p in _BUNDLED_FONT_CANDIDATES if os.path.isfile(p)), None)

FALLBACK_FONTS = [
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\calibri.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",         # шлях на Fedora/Nobara
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def find_unicode_font(user_path=None):
    """Повертає шлях до TTF-шрифту, що підтримує кирилицю."""
    if user_path and os.path.isfile(user_path):
        return user_path
    if BUNDLED_FONT and os.path.isfile(BUNDLED_FONT):
        return BUNDLED_FONT
    for p in FALLBACK_FONTS:
        if os.path.isfile(p):
            return p
    return None


def extract_lines_from_page(page):
    """Витягує рядки тексту з наявного текстового шару PDF."""
    lines = []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES).get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            text = "".join(s["text"] for s in spans).strip()
            if not text:
                continue
            x0 = min(s["bbox"][0] for s in spans)
            y0 = min(s["bbox"][1] for s in spans)
            x1 = max(s["bbox"][2] for s in spans)
            y1 = max(s["bbox"][3] for s in spans)
            lines.append(
                {"text": text, "bbox": (x0, y0, x1, y1), "page_coords": True,
                 "size": max(s.get("size", 0) for s in spans),
                 "font": spans[0].get("font", ""),
                 "color": spans[0].get("color", 0),
                 "bold": bool(spans[0].get("flags", 0) & 16)}
            )
    return lines


def line_to_rect(line, scale_x, scale_y):
    """Перетворює bbox рядка у pymupdf.Rect."""
    x0, y0, x1, y1 = line["bbox"]
    if line.get("page_coords"):
        return pymupdf.Rect(x0, y0, x1, y1)
    return pymupdf.Rect(x0 * scale_x, y0 * scale_y, x1 * scale_x, y1 * scale_y)


def line_to_pixel_bbox(line, scale_x, scale_y):
    """Перетворює bbox рядка у координати пікселів зображення."""
    x0, y0, x1, y1 = line["bbox"]
    if line.get("page_coords"):
        return (x0 / scale_x, y0 / scale_y, x1 / scale_x, y1 / scale_y)
    return line["bbox"]


def fit_fontsize(text, rect_width, rect_height, fontfile, max_size=None):
    """Підбирає розмір шрифту під прямокутник."""
    if max_size is None:
        max_size = max(4, rect_height * 0.85)
    size = max_size
    try:
        font = pymupdf.Font(fontfile=fontfile)
    except Exception:
        font = pymupdf.Font("helv")
    while size > 4:
        width = font.text_length(text, fontsize=size)
        if width <= rect_width or size <= 4.5:
            break
        size -= 0.5
    return size


def sample_bg_color(pil_img, bbox, pad=4):
    """Визначає колір фону навколо текстового блоку."""
    x0, y0, x1, y1 = bbox
    w, h = pil_img.size
    x0i, y0i, x1i, y1i = int(x0), int(y0), int(x1), int(y1)

    strips = [
        (x0i, max(0, y0i - pad), x1i, y0i),
        (x0i, y1i, x1i, min(h, y1i + pad)),
        (max(0, x0i - pad), y0i, x0i, y1i),
        (x1i, y0i, min(w, x1i + pad), y1i),
    ]

    samples_r, samples_g, samples_b = [], [], []
    for sx, sy, ex, ey in strips:
        if ex <= sx or ey <= sy:
            continue
        crop = pil_img.crop((sx, sy, ex, ey)).convert("RGB")
        for p in crop.getdata():
            samples_r.append(p[0])
            samples_g.append(p[1])
            samples_b.append(p[2])

    if not samples_r:
        return (1, 1, 1)

    def median(vals):
        vals = sorted(vals)
        n = len(vals)
        mid = n // 2
        if n % 2:
            return vals[mid]
        return (vals[mid - 1] + vals[mid]) / 2

    return (median(samples_r) / 255, median(samples_g) / 255, median(samples_b) / 255)


# ---------------------------------------------------------------- розкладка
def cover_rect(rect, others, pad_y=0.2, pad_x=0.1, bounds=None):
    """Область, яку треба зафарбувати під старим рядком: рамка рядка з запасом
    (OCR-рамки тісні, а гліфи мають виносні елементи й згладжені краї), але без
    заходу в сусідні рядки: межа - середина проміжку між рядками."""
    r = pymupdf.Rect(rect)
    h = max(r.height, 1.0)
    c = pymupdf.Rect(r.x0 - max(1.0, pad_x * h), r.y0 - max(1.0, pad_y * h),
                     r.x1 + max(1.0, pad_x * h), r.y1 + max(1.0, pad_y * h))
    for o in others:
        o = pymupdf.Rect(o)
        if o.x1 <= r.x0 or o.x0 >= r.x1:
            continue                           # по горизонталі не перетинається
        mid_y = (o.y0 + o.y1) / 2
        if mid_y < (r.y0 + r.y1) / 2:           # сусід над рядком
            c.y0 = max(c.y0, min(r.y0, (o.y1 + r.y0) / 2))
        else:                                   # сусід під рядком
            c.y1 = min(c.y1, max(r.y1, (o.y0 + r.y1) / 2))
    if bounds is not None:
        c &= pymupdf.Rect(bounds)
    return c


def free_right(rect, others, page_rect, margin=18):
    """Найдальша межа вправо від рядка: найближчий чужий текст на тому ж рядку
    або праве поле сторінки."""
    lim = page_rect.x1 - margin
    for o in others:
        o = pymupdf.Rect(o)
        if o.x0 >= rect.x1 - 0.5 and o.y0 < rect.y1 and o.y1 > rect.y0:
            lim = min(lim, o.x0 - 4)
    return max(lim, rect.x1)


def free_below(rect, others, page_rect, x1=None, margin=18):
    """Межа вниз: початок найближчого чужого тексту під рядком або нижнє поле."""
    x1 = rect.x1 if x1 is None else x1
    lim = page_rect.y1 - margin
    for o in others:
        o = pymupdf.Rect(o)
        if o.y0 >= rect.y1 - 0.5 and o.x0 < x1 and o.x1 > rect.x0:
            lim = min(lim, o.y0 - 1)
    return max(lim, rect.y1)


def wrap_words(text, font, fs, widths):
    """Жадібний перенос за словами; widths[0] - ширина першого рядка, widths[1] -
    наступних. Надто довге слово лишається цілим на своєму рядку."""
    lines, cur = [], ""
    for word in text.split():
        trial = word if not cur else cur + " " + word
        w = widths[0] if not lines else widths[1]
        if cur and font.text_length(trial, fontsize=fs) > w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def layout_block(text, font, x_first, x_rest, x1, top_base, bottom, max_fs, pitch_orig=0.0,
                 min_fs=4.0):
    """Найбільший кегль <= max_fs, за якого текст вкладається в блок: повертає
    (fs, pitch, lines, base0, fits). base0 - базова лінія першого рядка."""
    fs = max_fs
    best = None
    while fs >= min_fs - 1e-6:
        pitch = max(fs * 1.2, min(pitch_orig, fs * 1.5)) if pitch_orig else fs * 1.2
        lines = wrap_words(text, font, fs, (max(x1 - x_first, 1.0), max(x1 - x_rest, 1.0)))
        base0 = top_base - 0.15 * fs
        last = base0 + (len(lines) - 1) * pitch
        best = (fs, pitch, lines, base0, last + 0.25 * fs <= bottom + 0.5)
        if best[4]:
            return best
        fs -= 0.25
    return best


def draw_translated(page, rects, text, fontfile, others, color=(0, 0, 0), fontname="cyr1"):
    """Малює переклад одного рядка або абзацу (rects - рамки його рядків у
    системі сторінки). Використовує вільне місце праворуч і знизу, а абзац
    переносить заново в усю його область, тож кегль однаковий і не дрібніє
    через розподіл по рядках."""
    try:
        font = pymupdf.Font(fontfile=fontfile)
    except Exception:
        font = pymupdf.Font("helv")
    pr = page.rect
    n = len(rects)
    mean_h = sum(r.height for r in rects) / n
    max_fs = max(4.0, mean_h * 0.85)
    u = pymupdf.Rect(rects[0])
    for r in rects[1:]:
        u |= r
    x_first = rects[0].x0
    x_rest = min(r.x0 for r in rects[1:]) if n > 1 else x_first
    pitch_orig = (rects[-1].y1 - rects[0].y1) / (n - 1) if n > 1 else 0.0
    if n > 1:
        max_fs = min(max_fs, max(4.0, pitch_orig / 1.2 * 1.05))
        x1 = u.x1
        bottom = min(free_below(u, others, pr), u.y1 + 1.5 * pitch_orig)
        bottom = max(bottom, u.y1 + 0.25 * mean_h)
        res = layout_block(text, font, x_first, x_rest, x1, rects[0].y1, bottom, max_fs, pitch_orig)
    else:
        r = rects[0]
        need = font.text_length(text, fontsize=max_fs)
        x1 = min(free_right(r, others, pr), max(r.x1, r.x0 + need * 1.02))
        res = layout_block(text, font, x_first, x_rest, x1, r.y1, r.y1 + 0.3 * r.height, max_fs)
        if res[0] < 0.75 * max_fs:       # дрібно: пробуємо два рядки, якщо знизу вільно
            low = min(free_below(r, others, pr, x1=x1), r.y1 + r.height)
            if low > r.y1 + 0.5 * r.height:
                alt = layout_block(text, font, x_first, x_rest, x1, r.y1, low, max_fs,
                                   pitch_orig=r.height)
                if alt[4] and alt[0] >= res[0] * 1.15:
                    res = alt
    fs, pitch, lines, base0, _ = res
    for i, ln in enumerate(lines):
        x = x_first if i == 0 else x_rest
        page.insert_text(pymupdf.Point(x, base0 + i * pitch), ln, fontsize=fs, fontfile=fontfile,
                         fontname=fontname, color=color)
    return fs

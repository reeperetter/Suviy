"""Прості операції над PDF для дій робочого простору (без GUI)."""
import re

import pymupdf

from modules.pdf_convert.converters import FONT_PATH
from modules.workspace import fonts
from modules.pdf_translator.pdf_layout import cover_rect, sample_bg_color


def rotate_pdf(src, out_path, angle, pages=None):
    """Повертає сторінки на angle (кратно 90) за годинниковою стрілкою.
    pages - множина номерів сторінок з 0 (None - усі). -> кількість повернутих."""
    if angle % 90:
        raise ValueError("Кут повороту має бути кратним 90°.")
    with pymupdf.open(src) as doc:
        if doc.needs_pass:
            raise RuntimeError("файл захищено паролем")
        n = 0
        for i, page in enumerate(doc):
            if pages is None or i in pages:
                page.set_rotation((page.rotation + angle) % 360)
                n += 1
        doc.save(out_path, garbage=4, deflate=True)
    return n


def crop_pdf(src, out_path, frame):
    """Обрізає КОЖНУ сторінку за рамкою frame = (x0, y0, x1, y1) у частках
    розміру сторінки (0..1) у тій орієнтації, у якій сторінку видно на екрані.
    Відносна рамка однаково працює на файлах і сторінках різного розміру."""
    x0, y0, x1, y1 = frame
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("Некоректна рамка обрізки.")
    with pymupdf.open(src) as doc:
        if doc.needs_pass:
            raise RuntimeError("файл захищено паролем")
        for page in doc:
            r = page.rect
            view = pymupdf.Rect(r.x0 + x0 * r.width, r.y0 + y0 * r.height,
                                r.x0 + x1 * r.width, r.y0 + y1 * r.height)
            # set_cropbox чекає рамку в системі НЕповернутого mediabox
            real = (view * page.derotation_matrix) & page.mediabox
            if real.is_empty or real.is_infinite:
                raise ValueError("рамка обрізки лежить поза сторінкою")
            page.set_cropbox(real)
        doc.save(out_path, garbage=4, deflate=True)


# ============================================================ редагування тексту ==
_BASE14 = {
    # (родина, жирний, курсив) -> ім'я базового шрифту PDF
    ("sans", False, False): "helv", ("sans", True, False): "hebo",
    ("sans", False, True): "heit", ("sans", True, True): "hebi",
    ("serif", False, False): "tiro", ("serif", True, False): "tibo",
    ("serif", False, True): "tiit", ("serif", True, True): "tibi",
    ("mono", False, False): "cour", ("mono", True, False): "cobo",
    ("mono", False, True): "coit", ("mono", True, True): "cobi",
}
FONT_CHOICES = (("auto", "Найближчий до оригіналу"), ("sans", "Без засічок (Helvetica)"),
                ("serif", "З засічками (Times)"), ("mono", "Моноширинний (Courier)"),
                ("dejavu", "DejaVu Sans (кирилиця й символи)"))


def _latin1_ok(text):
    try:
        text.encode("cp1252")
        return True
    except UnicodeEncodeError:
        return False


def guess_font(font_name, flags):
    """(родина, жирний, курсив) за ім'ям шрифту й прапорцями span."""
    name = (font_name or "").lower()
    mono = bool(flags & 8) or bool(re.search(r"courier|mono|consolas|menlo", name))
    serif = bool(flags & 4) or bool(re.search(r"times|serif|georgia|garamond|palatino|cambria", name)) \
        and "sans" not in name
    bold = bool(flags & 16) or "bold" in name or "black" in name
    italic = bool(flags & 2) or "italic" in name or "oblique" in name
    return ("mono" if mono else "serif" if serif else "sans"), bold, italic


def font_kwargs(family, bold, italic, text):
    """Параметри шрифту для insert_textbox + режим жирного. Якщо текст не вкладається
    в базові шрифти PDF (кирилиця тощо) або обрано DejaVu - вбудовуємо DejaVu Sans."""
    if family.startswith(fonts.SYS_PREFIX):
        res = fonts.resolve(family, bool(bold), bool(italic))
        if res and fonts.has_glyphs(res[0], text):
            path, (has_b, has_i) = res
            kw = {"fontname": fonts.pdf_fontname(path), "fontfile": path}
            if bold and not has_b:
                kw.update(render_mode=2, border_width=0.025)
            return kw
        family = "dejavu"                 # родини немає або в ній немає потрібних символів
    if family == "dejavu" or not _latin1_ok(text):
        if not FONT_PATH:
            raise RuntimeError("Не знайдено шрифт DejaVuSans.ttf для тексту з не-латинськими символами.")
        kw = {"fontname": "dejavu", "fontfile": FONT_PATH}
        if bold:  # імітація жирного: заливка + тонка обводка
            kw.update(render_mode=2, border_width=0.025)
        return kw
    return {"fontname": _BASE14[(family, bool(bold), bool(italic))]}


def _dominant_span(spans):
    return max(spans, key=lambda s: len(s["text"].strip()), default=None)


def _rotate_of(direction):
    dx, dy = direction
    if abs(dx) >= abs(dy):
        return 0 if dx > 0 else 180
    return 90 if dy < 0 else 270


# Без TEXT_PRESERVE_IMAGES get_text("dict") не копіює в пам'ять растри сторінки: на сканах це
# різниця між мілісекундами й секундами на кожен виклик.
TEXT_DICT_FLAGS = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES


def page_text_dict(page):
    return page.get_text("dict", flags=TEXT_DICT_FLAGS)


def _fold(text):
    """Нижній регістр посимвольно (довжина рядка не змінюється, на відміну від casefold)."""
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in text)


def search_page(page, query, case=False):
    """Пошук тексту на сторінці без урахування регістру (і для кирилиці: page.search_for у MuPDF
    ігнорує регістр лише для латиниці). Збіг у кількох словах і рядках дає по прямокутнику на рядок."""
    q = " ".join(query.split())
    q = q if case else _fold(q)
    if not q:
        return []
    blocks = {}
    for w in page.get_text("words"):
        blocks.setdefault(w[5], []).append(w)
    found = []
    for words in blocks.values():
        chars, text = [], []
        for w in sorted(words, key=lambda w: (w[6], w[7])):
            if text:
                text.append(" ")
                chars.append(None)
            n = max(len(w[4]), 1)
            x0, y0, x1, y1 = w[:4]
            vertical = (y1 - y0) > 1.5 * (x1 - x0) and n > 1
            for i, ch in enumerate(w[4]):
                if vertical:
                    r = pymupdf.Rect(x0, y0 + (y1 - y0) * i / n, x1, y0 + (y1 - y0) * (i + 1) / n)
                else:
                    r = pymupdf.Rect(x0 + (x1 - x0) * i / n, y0, x0 + (x1 - x0) * (i + 1) / n, y1)
                text.append(ch)
                chars.append((w[6], r))
        hay = "".join(text) if case else _fold("".join(text))
        pos = hay.find(q)
        while pos >= 0:
            per_line = {}
            for c in chars[pos:pos + len(q)]:
                if c is not None:
                    per_line[c[0]] = (per_line[c[0]] | c[1]) if c[0] in per_line else pymupdf.Rect(c[1])
            found.extend(per_line.values())
            pos = hay.find(q, pos + len(q))
    return found


def extract_regions(page, mode="line"):
    """Текстові області сторінки: список dict з bbox (власні координати сторінки),
    text, size, font, flags, color, rotate, origin. mode = 'line' | 'block'."""
    out = []
    for block in page_text_dict(page).get("blocks", []):
        if block.get("type") != 0:
            continue
        lines = [ln for ln in block["lines"] if "".join(s["text"] for s in ln["spans"]).strip()]
        if not lines:
            continue
        groups = [lines] if mode == "block" else [[ln] for ln in lines]
        for grp in groups:
            spans = [s for ln in grp for s in ln["spans"]]
            dom = _dominant_span(spans)
            if dom is None:
                continue
            texts = ["".join(s["text"] for s in ln["spans"]).rstrip() for ln in grp]
            text = " ".join(t.strip() for t in texts) if mode == "block" else texts[0]
            rect = pymupdf.Rect(grp[0]["bbox"])
            for ln in grp[1:]:
                rect |= pymupdf.Rect(ln["bbox"])
            c = dom.get("color", 0)
            out.append({
                "bbox": tuple(rect), "text": text, "size": float(dom["size"]), "font": dom["font"],
                "flags": int(dom["flags"]), "color": ((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255),
                "rotate": _rotate_of(grp[0].get("dir", (1, 0))), "origin": tuple(dom.get("origin", rect.tl)),
                "lines": len(grp),
            })
    return out


def _free_limit(page, rect, rotate, others):
    """Межа, до якої можна розширити область вздовж тексту: найближчий чужий текст
    на тому ж рядку або поле сторінки."""
    pr = page.rect
    if rotate == 0:
        lim = pr.x1 - 18
        for o in others:
            o = pymupdf.Rect(o)
            if o.x0 >= rect.x1 - 0.5 and o.y0 < rect.y1 and o.y1 > rect.y0:
                lim = min(lim, o.x0 - 4)
        return max(lim, rect.x1)
    if rotate == 180:
        lim = pr.x0 + 18
        for o in others:
            o = pymupdf.Rect(o)
            if o.x1 <= rect.x0 + 0.5 and o.y0 < rect.y1 and o.y1 > rect.y0:
                lim = max(lim, o.x1 + 4)
        return min(lim, rect.x0)
    if rotate == 90:
        lim = pr.y0 + 18
        for o in others:
            o = pymupdf.Rect(o)
            if o.y1 <= rect.y0 + 0.5 and o.x0 < rect.x1 and o.x1 > rect.x0:
                lim = max(lim, o.y1 + 4)
        return min(lim, rect.y0)
    lim = pr.y1 - 18
    for o in others:
        o = pymupdf.Rect(o)
        if o.y0 >= rect.y1 - 0.5 and o.x0 < rect.x1 and o.x1 > rect.x0:
            lim = min(lim, o.y0 - 4)
    return max(lim, rect.y1)


def _insert_fitted(page, rect, text, size, kw, color, align, rotate, others=(), min_scale=0.55):
    """Вставляє текст: спершу у початкову область, потім - розширену вздовж тексту до
    сусіднього тексту/поля, і лише тоді зменшує кегль. Повертає використаний кегль."""
    wide = pymupdf.Rect(rect)
    lim = _free_limit(page, rect, rotate, others)
    if rotate == 0:
        wide.x1 = lim
    elif rotate == 180:
        wide.x0 = lim
    elif rotate == 90:
        wide.y0 = lim
    else:
        wide.y1 = lim
    tries = [(rect, size)]
    if wide != rect:
        tries.append((wide, size))
    s = size - max(0.25, size * 0.04)
    while s >= size * min_scale - 1e-6:
        tries.append((wide, s))
        s -= max(0.25, size * 0.04)
    for r, fs in tries:
        if page.insert_textbox(r, text, fontsize=fs, color=color, align=align, rotate=rotate, **kw) >= 0:
            return fs
    # крайній випадок: мінімальний кегль в один рядок від початку рамки
    fs = size * min_scale
    page.insert_text(pymupdf.Point(rect.x0, rect.y1 - fs * 0.25), text, fontsize=fs, color=color,
                     rotate=rotate, **{k: v for k, v in kw.items() if k in ("fontname", "fontfile")})
    return fs


def _insert_growing(page, rect, text, size, kw, color, align, rotate):
    """Новий текстовий блок: кегль не змінюється, текст переноситься за шириною рамки,
    а якщо не вміщується - рамка росте вздовж напрямку тексту (до краю сторінки)."""
    box = pymupdf.Rect(rect)
    step = size * 1.3
    lim = page.rect * page.derotation_matrix
    for _ in range(400):
        if page.insert_textbox(box, text, fontsize=size, color=color, align=align, rotate=rotate, **kw) >= 0:
            return tuple(box)
        if rotate == 0:
            box.y1 += step
            if box.y1 > lim.y1:
                break
        elif rotate == 180:
            box.y0 -= step
            if box.y0 < lim.y0:
                break
        elif rotate == 90:
            box.x1 += step
            if box.x1 > lim.x1:
                break
        else:
            box.x0 -= step
            if box.x0 < lim.x0:
                break
    page.insert_text(pymupdf.Point(rect.x0, rect.y0 + size), text.split("\n")[0], fontsize=size,
                     color=color, rotate=rotate, **{k: v for k, v in kw.items() if k in ("fontname", "fontfile")})
    return tuple(rect)


def _has_hidden_text(page, rect):
    """Чи є в області невидимий текст (шар розпізнавання над скан-зображенням)."""
    try:
        return any(t.get("type") == 3 and pymupdf.Rect(t["bbox"]).intersects(rect)
                   for t in page.get_texttrace())
    except Exception:
        return False


def bg_sampler(page, dpi=96):
    """Повертає функцію rect -> колір фону довкола області (координати неповернутої сторінки).
    Сторінка рендериться один раз."""
    from PIL import Image
    sc = dpi / 72.0
    try:
        pix = page.get_pixmap(dpi=dpi)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples) if pix.n == 3 \
            else Image.frombytes("RGB", (pix.width, pix.height), pymupdf.Pixmap(pymupdf.csRGB, pix).samples)
    except Exception:
        return lambda rect: (1, 1, 1)

    def sample(rect):
        try:
            view = pymupdf.Rect(rect) * page.rotation_matrix
            return sample_bg_color(img, (view.x0 * sc, view.y0 * sc, view.x1 * sc, view.y1 * sc))
        except Exception:
            return (1, 1, 1)
    return sample


def sample_page_bg(page, rect, dpi=96):
    """Колір фону довкола області rect (координати неповернутої сторінки) за картинкою сторінки."""
    return bg_sampler(page, dpi)(rect)


def _paint_over_scan(page, rect, rotate, others, dpi=96):
    """Старий текст скану - частина зображення: редакція його не прибирає. Зафарбовуємо
    область кольором фону, взятим довкола неї, щоб старий текст не просвічував."""
    bounds = pymupdf.Rect(page.rect * page.derotation_matrix)   # координати тексту - без повороту сторінки
    if rotate in (0, 180):
        cover = cover_rect(rect, others, bounds=bounds)
    else:
        w = max(rect.width, 1.0)
        cover = pymupdf.Rect(rect.x0 - 0.2 * w, rect.y0 - 0.1 * w, rect.x1 + 0.2 * w, rect.y1 + 0.1 * w) & bounds
    if cover.is_empty:
        return
    sc = dpi / 72.0
    try:
        from PIL import Image
        pix = page.get_pixmap(dpi=dpi)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples) if pix.n == 3 \
            else Image.frombytes("RGB", (pix.width, pix.height), pymupdf.Pixmap(pymupdf.csRGB, pix).samples)
        view = cover * page.rotation_matrix            # координати на екрані (з поворотом сторінки)
        bg = sample_bg_color(img, (view.x0 * sc, view.y0 * sc, view.x1 * sc, view.y1 * sc))
    except Exception:
        bg = (1, 1, 1)
    page.draw_rect(cover, color=bg, fill=bg, overlay=True, width=0)


def apply_text_edit(page, edit):
    """Замінює текст: старий (область edit['src'], за замовчуванням bbox) прибирається,
    новий стає в область edit['bbox']. src=None - нічого не прибирати (новий об'єкт)."""
    rect = pymupdf.Rect(edit["bbox"])
    rotate = edit.get("rotate", 0)
    src = pymupdf.Rect(edit["bbox"] if "src" not in edit else edit["src"]) if edit.get("src", 0) is not None else None
    if src is not None:
        others = [r["bbox"] for r in extract_regions(page, "line")
                  if (pymupdf.Rect(r["bbox"]) & src).get_area() < 0.5 * src.get_area()]
        # трохи стискаємо область видалення впоперек рядка, щоб не зачепити сусідні рядки
        inset = min(src.width, src.height) * 0.18
        kill = pymupdf.Rect(src)
        if rotate in (0, 180):
            kill.y0, kill.y1 = src.y0 + inset, src.y1 - inset
        else:
            kill.x0, kill.x1 = src.x0 + inset, src.x1 - inset
        scan_text = _has_hidden_text(page, src)
        page.add_redact_annot(kill, fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        if scan_text:
            _paint_over_scan(page, src, rotate, others)
    else:
        others = [r["bbox"] for r in extract_regions(page, "line")]
    text = edit["text"]
    if not text.strip():
        return
    family, bold, italic = edit.get("family", "sans"), edit.get("bold", False), edit.get("italic", False)
    kw = font_kwargs(family, bold, italic, text)
    size = float(edit["size"])
    # поле для тексту: трохи вищий за рядок, щоб вмістився вертикальний запас шрифту
    box = pymupdf.Rect(rect)
    extra = size * 0.35
    if rotate == 0:
        box.y1 += extra
    elif rotate == 180:
        box.y0 -= extra
    elif rotate == 90:
        box.x1 += extra
    else:
        box.x0 -= extra
    color = tuple(edit.get("color", (0, 0, 0)))
    align = edit.get("align", 0)

    def draw(target, kwargs, decorate):
        decor = decorate and bool(edit.get("underline") or edit.get("strike"))
        before = _span_keys(target) if decor else None
        if src is None:                   # новий текстовий блок: кегль незмінний, рамка росте
            _insert_growing(target, rect, text, size, kwargs, color, align, rotate)
        else:
            _insert_fitted(target, box, text, size, kwargs, color, align, rotate, others)
        if decor:
            _decorate_new_text(target, before, color, bool(edit.get("underline")), bool(edit.get("strike")))

    blur = float(edit.get("blur") or 0.0)
    if blur >= 0.05:
        _draw_blurred(page, draw, kw, rect, size, color, blur)
    else:
        draw(page, kw, True)


BLUR_DPI = 300


def _draw_blurred(page, draw, kw, rect, size, color, blur):
    """Розмитий текст: малюємо його на порожній сторінці-двійнику, розмиваємо прозорість (колір
    лишається тим самим) і накладаємо картинкою; поверх додаємо невидимий текст, щоб його можна було
    шукати й виділяти. blur - розмиття за Гауссом (сигма) у пунктах."""
    import io
    from PIL import Image, ImageFilter
    lim = page.rect * page.derotation_matrix
    tmp = pymupdf.open()
    tp = tmp.new_page(width=lim.x1, height=lim.y1)
    try:
        draw(tp, kw, True)
        words = tp.get_text("words")
        area = pymupdf.Rect(rect)
        for w in words:
            area |= pymupdf.Rect(w[:4])
        for d in tp.get_drawings():
            area |= pymupdf.Rect(d["rect"])
        pad = size * 0.8 + blur * 3.5
        clip = pymupdf.Rect(area.x0 - pad, area.y0 - pad, area.x1 + pad, area.y1 + pad) & lim
        if clip.is_empty:
            return
        pix = tp.get_pixmap(clip=clip, dpi=BLUR_DPI, alpha=True)
        img = Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)
        alpha = img.getchannel("A").filter(ImageFilter.GaussianBlur(blur * BLUR_DPI / 72.0))
        out = Image.new("RGBA", img.size, tuple(round(c * 255) for c in color[:3]) + (0,))
        out.putalpha(alpha)
        buf = io.BytesIO()
        out.save(buf, "PNG")
    finally:
        tmp.close()
    page.insert_image(clip, stream=buf.getvalue(), keep_proportion=False, overlay=True)
    draw(page, dict(kw, render_mode=3), False)


def estimate_blur(page, rect, dpi=200):
    """Оцінює розмиття тексту в області rect (координати неповернутої сторінки): сигма Гаусса в
    пунктах, 0 - якщо текст чіткий. За крутизною країв: для розмитого сходинкою сигма = контраст /
    (макс. градієнт * sqrt(2*pi)); власне згладжування растеризації віднімаємо."""
    try:
        import numpy as np
        r = (pymupdf.Rect(rect) & (page.rect * page.derotation_matrix))
        if r.is_empty:
            return 0.0
        clip = pymupdf.Rect(r) * page.rotation_matrix
        pix = page.get_pixmap(clip=clip, dpi=dpi, colorspace=pymupdf.csGRAY)
        g = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).astype(np.float32)
        if g.shape[0] < 6 or g.shape[1] < 6:
            return 0.0
        contrast = float(np.percentile(g, 97) - np.percentile(g, 3))
        if contrast < 40:
            return 0.0
        gx = np.abs(np.diff(g, axis=1))
        gy = np.abs(np.diff(g, axis=0))
        peak = float(np.percentile(np.concatenate([gx.ravel(), gy.ravel()]), 99.7))
        if peak <= 1e-3:
            return 0.0
        sigma_px = contrast / (peak * 2.5066)
        extra_px = max(0.0, (sigma_px ** 2 - 0.45 ** 2)) ** 0.5
        pt = extra_px * 72.0 / dpi * 1.25      # поправка: тонкі штрихи занижують оцінку
        return round(pt, 1) if pt >= 0.15 else 0.0
    except Exception:
        return 0.0


def _text_spans(page):
    for b in page_text_dict(page).get("blocks", []):
        if b.get("type") != 0:
            continue
        for ln in b["lines"]:
            for sp in ln["spans"]:
                if sp["text"].strip():
                    yield sp, ln["dir"]


def _span_key(sp):
    return (tuple(round(v, 1) for v in sp["bbox"]), sp["text"])


def _span_keys(page):
    return {_span_key(sp) for sp, _d in _text_spans(page)}


def _decorate_new_text(page, before, color, underline, strike):
    """Підкреслення / закреслення нового тексту: лінії під кожним доданим фрагментом.
    Працює для будь-якого повороту сторінки (напрям рядка береться з самого тексту)."""
    for sp, d in _text_spans(page):
        if _span_key(sp) in before:
            continue
        o, dv = pymupdf.Point(sp["origin"]), pymupdf.Point(d)
        down = pymupdf.Point(-dv.y, dv.x)
        r = pymupdf.Rect(sp["bbox"])
        ts = [(c.x * dv.x + c.y * dv.y) for c in (r.tl, r.tr, r.bl, r.br)]
        o_t = o.x * dv.x + o.y * dv.y
        a, b = o + dv * (min(ts) - o_t), o + dv * (max(ts) - o_t)
        size = float(sp["size"])
        width = max(0.5, size / 18)
        if underline:
            off = down * (size * 0.13)
            page.draw_line(a + off, b + off, color=color, width=width, overlay=True)
        if strike:
            off = down * (-size * 0.30)
            page.draw_line(a + off, b + off, color=color, width=width, overlay=True)


SHAPES = ("pen", "marker", "line", "arrow", "rect", "ellipse")


def brush_rects(points, width, max_rects=600):
    """Квадрати зі стороною width уздовж ламаної points - «слід» пензля гумки."""
    pts = [tuple(p) for p in points]
    if not pts:
        return []
    step = max(width * 0.35, 1.0)
    total = sum(((pts[i + 1][0] - pts[i][0]) ** 2 + (pts[i + 1][1] - pts[i][1]) ** 2) ** 0.5
                for i in range(len(pts) - 1))
    step = max(step, total / max_rects)
    centers = [pts[0]]
    carry = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        pos = step - carry
        while pos <= seg:
            t = pos / seg
            centers.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
            pos += step
        carry = seg - (pos - step)
    if centers[-1] != pts[-1]:
        centers.append(pts[-1])
    h = width / 2
    return [pymupdf.Rect(x - h, y - h, x + h, y + h) for x, y in centers]


def apply_erase(page, e):
    """Гумка: прибирає текст, піксели зображень (скан) і лінії, що цілком потрапили під слід пензля
    (e['points'] + e['width']) або в рамку e['bbox'], а місце заливає кольором e['color']
    або (якщо None) кольором фону довкола."""
    bounds = page.rect * page.derotation_matrix
    if e.get("points"):
        rects = brush_rects(e["points"], float(e.get("width", 12.0)))
    else:
        rects = [pymupdf.Rect(e["bbox"])]
    rects = [r & bounds for r in rects]
    rects = [r for r in rects if not r.is_empty and r.width >= 0.5 and r.height >= 0.5]
    if not rects:
        return
    color = e.get("color")
    sample = None if color else bg_sampler(page)
    for r in rects:
        page.add_redact_annot(r, fill=tuple(color) if color else sample(r))
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)


def apply_image(page, e):
    """Вставляє зображення (файл e['path']) у рамку e['bbox'] із збереженням пропорцій."""
    import os
    path = e.get("path")
    if not path or not os.path.isfile(path):
        return
    page.insert_image(pymupdf.Rect(e["bbox"]), filename=path, keep_proportion=True,
                      rotate=page.rotation % 360, overlay=True)


def make_signature(src_path, out_png, tint=None, white_cut=235):
    """Робить із фото/скану підпису PNG із прозорим тлом (світле стає прозорим).
    tint - (r, g, b) 0..255, щоб перефарбувати штрихи (наприклад, у синій)."""
    from PIL import Image, ImageOps
    img = Image.open(src_path)
    img = ImageOps.exif_transpose(img).convert("RGBA")
    gray = img.convert("L")
    alpha = gray.point(lambda v: 0 if v >= white_cut else min(255, int((white_cut - v) * 255 / max(white_cut - 120, 1))))
    if "A" in Image.open(src_path).getbands():
        orig_a = img.getchannel("A")
        alpha = Image.composite(alpha, Image.new("L", img.size, 0), orig_a.point(lambda a: 255 if a > 8 else 0))
    if tint:
        base = Image.new("RGBA", img.size, tuple(tint) + (255,))
    else:
        base = img.copy()
    base.putalpha(alpha)
    bbox = alpha.getbbox()
    if bbox:
        base = base.crop(bbox)
    base.save(out_png)
    return out_png


def shape_bbox(points, width):
    """Рамка фігури за її точками з запасом на товщину (щоб було за що ухопитись)."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    pad = max(width / 2, 3.0)
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def apply_shape(page, e):
    """Малює фігуру-правку на сторінці (координати - неповернутої сторінки)."""
    kind = e["shape"]
    color = tuple(e.get("color", (0, 0, 0)))
    width = float(e.get("width", 2.0))
    fill = e.get("fill")
    op = float(e.get("opacity", 1.0))
    common = dict(color=color, width=width, stroke_opacity=op, overlay=True)
    if kind in ("rect", "ellipse"):
        r = pymupdf.Rect(e["bbox"])
        pad = width / 2
        r = pymupdf.Rect(r.x0 + pad, r.y0 + pad, r.x1 - pad, r.y1 - pad)
        if r.is_empty:
            return
        kw = dict(common, fill=tuple(fill) if fill else None, fill_opacity=op)
        (page.draw_rect if kind == "rect" else page.draw_oval)(r, **kw)
        return
    pts = [pymupdf.Point(*p) for p in e["points"]]
    if len(pts) < 2:
        return
    if kind in ("pen", "marker"):
        page.draw_polyline(pts, lineCap=1, lineJoin=1, closePath=False, **common)
        return
    a, b = pts[0], pts[-1]
    if kind == "line":
        page.draw_line(a, b, lineCap=1, **common)
        return
    # стрілка: лінія + заповнений наконечник
    import math
    ang = math.atan2(b.y - a.y, b.x - a.x)
    head = max(8.0, width * 4.0)
    left = pymupdf.Point(b.x - head * math.cos(ang - 0.45), b.y - head * math.sin(ang - 0.45))
    right = pymupdf.Point(b.x - head * math.cos(ang + 0.45), b.y - head * math.sin(ang + 0.45))
    base = pymupdf.Point((left.x + right.x) / 2, (left.y + right.y) / 2)
    page.draw_line(a, base, lineCap=1, **common)
    page.draw_polyline([b, left, right], fill=color, closePath=True, fill_opacity=op, **common)


MARKUP_STYLES = ("highlight", "underline", "strike")
PAGENUM_POSITIONS = ("bottom_center", "bottom_right", "bottom_left", "top_center", "top_right", "top_left")


def apply_markup(page, e):
    """Виділення / підкреслення / закреслення тексту в області e['bbox'] (справжня анотація PDF).
    Якщо в області немає тексту - малюється проста смуга."""
    rect = pymupdf.Rect(e["bbox"])
    style = e.get("style", "highlight")
    color = tuple(e.get("color", (1.0, 0.9, 0.0)))
    lines = {}
    for w in page.get_text("words", clip=rect):
        lines.setdefault((w[5], w[6]), []).append(pymupdf.Rect(w[:4]))
    quads = []
    for rs in lines.values():
        r = rs[0]
        for x in rs[1:]:
            r |= x
        quads.append(r.quad)
    if quads:
        add = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
               "strike": page.add_strikeout_annot}[style]
        annot = add(quads=quads)
        annot.set_colors(stroke=color)
        annot.update()
        return
    if style == "highlight":
        page.draw_rect(rect, color=None, fill=color, fill_opacity=0.4, overlay=True)
    else:
        y = rect.y1 if style == "underline" else (rect.y0 + rect.y1) / 2
        page.draw_line((rect.x0, y), (rect.x1, y), color=color, width=1.2, overlay=True)


IMPORT_TYPES = {"Highlight": "highlight", "Underline": "underline", "StrikeOut": "strike"}


def read_annots(doc):
    """Виділення, підкреслення, закреслення й нотатки з оригінального PDF у вигляді правок редактора."""
    out = []
    for pno, page in enumerate(doc):
        for annot in page.annots() or []:
            name = annot.type[1]
            rect = pymupdf.Rect(annot.rect)
            if rect.is_empty or rect.is_infinite:
                continue
            color = annot.colors.get("stroke") or (1.0, 0.9, 0.0)
            if name in IMPORT_TYPES:
                dy = rect.height * 0.2
                bbox = (rect.x0 + 0.5, rect.y0 + dy, rect.x1 - 0.5, rect.y1 - dy)
                out.append({"kind": "markup", "page": pno, "src": None, "bbox": bbox,
                            "style": IMPORT_TYPES[name], "color": tuple(color)})
            elif name == "Text":
                text = (annot.info.get("content") or "").strip()
                if text:
                    out.append({"kind": "note", "page": pno, "src": None, "bbox": tuple(rect),
                                "color": tuple(color), "text": text})
    return out


def remove_imported_annots(doc):
    for page in doc:
        for annot in list(page.annots() or []):
            name = annot.type[1]
            if name in IMPORT_TYPES or (name == "Text" and (annot.info.get("content") or "").strip()):
                page.delete_annot(annot)


def apply_note(page, e):
    """Нотатка-«стікер» з текстом e['text'] у лівому верхньому куті рамки."""
    x0, y0 = e["bbox"][0], e["bbox"][1]
    annot = page.add_text_annot((x0, y0), e.get("text", ""), icon="Note")
    annot.set_colors(stroke=tuple(e.get("color", (1.0, 0.85, 0.2))))
    annot.update()


def _font_for(family, bold, italic, text):
    kw = font_kwargs(family, bold, italic, text)
    if "fontfile" in kw:
        return pymupdf.Font(fontfile=kw["fontfile"])
    return pymupdf.Font(fontname=kw["fontname"])


def apply_watermark(doc, e):
    """Діагональний напівпрозорий текст по центру кожної (або вибраних) сторінки."""
    text = (e.get("text") or "").strip()
    if not text:
        return
    pages = e.get("pages") or range(len(doc))
    font = _font_for(e.get("family", "sans"), e.get("bold", True), False, text)
    color = tuple(e.get("color", (0.6, 0.6, 0.6)))
    angle = float(e.get("angle", 45.0))
    for pno in pages:
        if not 0 <= pno < len(doc):
            continue
        page = doc[pno]
        r = page.rect * page.derotation_matrix                # неповернуті координати
        size = float(e.get("size", 72.0))
        length = font.text_length(text, fontsize=size) or 1.0
        limit = (r.width ** 2 + r.height ** 2) ** 0.5 * 0.85
        if length > limit:
            size *= limit / length
            length = limit
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        tw = pymupdf.TextWriter(page.rect)
        tw.append((cx - length / 2, cy + size * 0.3), text, font=font, fontsize=size)
        visual = angle + page.rotation                           # кут на екрані (проти годинникової) + поворот сторінки
        tw.write_text(page, color=color, opacity=float(e.get("opacity", 0.25)),
                      morph=(pymupdf.Point(cx, cy), pymupdf.Matrix(visual)), overlay=True)


def pagenum_text(fmt, n, total):
    return fmt.replace("{n}", str(n)).replace("{N}", str(total))


def apply_pagenum(doc, e):
    """Нумерація сторінок: формат fmt з {n} (номер) і {N} (всього), позиція pos, start, skip_first."""
    total = len(doc)
    size = float(e.get("size", 10.0))
    margin = float(e.get("margin", 24.0))
    pos = e.get("pos", "bottom_center")
    start = int(e.get("start", 1))
    skip = 1 if e.get("skip_first") else 0
    for pno in range(skip, total):
        page = doc[pno]
        n = start + pno - skip
        text = pagenum_text(e.get("fmt", "{n}"), n, total - skip + start - 1)
        v = page.rect
        w, h = min(160.0, v.width * 0.5), size * 1.5
        if pos.endswith("center"):
            x0 = (v.x0 + v.x1) / 2 - w / 2
            align = 1
        elif pos.endswith("right"):
            x0 = v.x1 - margin - w
            align = 2
        else:
            x0 = v.x0 + margin
            align = 0
        y0 = v.y1 - margin - h if pos.startswith("bottom") else v.y0 + margin
        view = pymupdf.Rect(x0, y0, x0 + w, y0 + h)
        apply_text_edit(page, {
            "page": pno, "bbox": tuple(view * page.derotation_matrix), "src": None, "text": text, "size": size,
            "family": e.get("family", "sans"), "bold": False, "italic": False,
            "color": tuple(e.get("color", (0.0, 0.0, 0.0))), "align": align, "rotate": page.rotation % 360})


def apply_text_edits(doc, edits):
    for e in edits:
        kind = e.get("kind", "text")
        if kind == "annotimport":
            remove_imported_annots(doc)
            continue
        if kind == "watermark":
            apply_watermark(doc, e)
            continue
        if kind == "pagenum":
            apply_pagenum(doc, e)
            continue
        page = doc[e["page"]]
        if kind == "markup":
            apply_markup(page, e)
        elif kind == "note":
            apply_note(page, e)
        elif kind == "text":
            apply_text_edit(page, e)
        elif kind == "shape":
            apply_shape(page, e)
        elif kind == "image":
            apply_image(page, e)
        elif kind == "erase":
            apply_erase(page, e)


def edit_pdf(src, out_path, edits):
    """Зберігає копію PDF з усіма правками тексту."""
    if not edits:
        raise ValueError("Немає жодної правки тексту.")
    with pymupdf.open(src) as doc:
        apply_text_edits(doc, edits)
        doc.save(out_path, garbage=3, deflate=True)
    return out_path

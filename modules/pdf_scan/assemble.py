"""Складання відсканованих сторінок у PDF."""
import io

import pymupdf
from PIL import Image

# Скан A4 у 1200 dpi - ~140 млн пікселів (більше за типовий ліміт Pillow); дані йдуть
# від власного сканера користувача, тож обмеження піднімаємо.
Image.MAX_IMAGE_PIXELS = 600_000_000


def to_image_page(data, mime, dpi=300):
    """Сторінка від сканера -> [(bytes, mime)] у вигляді зображень.
    PDF від сканера розкладається на JPEG-сторінки."""
    if mime != "application/pdf":
        return [(data, mime)]
    out = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for page in doc:
            out.append((page.get_pixmap(dpi=dpi).tobytes("jpeg"), "image/jpeg"))
    return out


def rotate(data, mime, degrees):
    """Повертає зображення за годинниковою стрілкою (кратно 90)."""
    degrees %= 360
    if not degrees:
        return data, mime
    img = Image.open(io.BytesIO(data))
    img = img.rotate(-degrees, expand=True)
    buf = io.BytesIO()
    if mime == "image/png" or img.mode in ("1", "L", "P"):
        img.save(buf, "PNG")
        return buf.getvalue(), "image/png"
    img.convert("RGB").save(buf, "JPEG", quality=92)
    return buf.getvalue(), "image/jpeg"


def pages_to_pdf(pages, out_path, dpi=300):
    """pages: [(bytes, mime, rotation_deg)] -> PDF; розмір сторінки береться з
    пікселів і роздільності, JPEG вбудовується без повторного стиснення."""
    if not pages:
        raise ValueError("Немає сторінок для збереження.")
    doc = pymupdf.open()
    try:
        for data, mime, rot in pages:
            data, mime = rotate(data, mime, rot)
            with Image.open(io.BytesIO(data)) as img:
                w_px, h_px = img.size
                img_dpi = img.info.get("dpi", (dpi, dpi))[0] or dpi
            use_dpi = img_dpi if 50 <= img_dpi <= 1200 else dpi
            w, h = w_px / use_dpi * 72, h_px / use_dpi * 72
            page = doc.new_page(width=w, height=h)
            page.insert_image(page.rect, stream=data)
        doc.save(out_path, garbage=3, deflate=True)
    finally:
        doc.close()
    return out_path

"""
Логіка стиснення PDF-файлів.

Підхід: текст, вектори та шрифти в PDF стискаються без втрат (deflate).
Основний виграш у розмірі дає перекодування вбудованих растрових зображень
(наприклад, сканованих сторінок) у JPEG з обмеженням ефективної роздільної
здатності (DPI відносно розміру сторінки) та заданою якістю стиснення.

Не потребує жодних додаткових залежностей - використовує лише pymupdf
та pillow, які вже є в базових залежностях проєкту.
"""

import io
import os
import shutil

import pymupdf
from PIL import Image


# Готові пресети рівнів стиснення.
# max_dpi - максимальна ефективна роздільна здатність зображення на сторінці.
# jpeg_quality - якість перекодування JPEG (1-95).
COMPRESSION_PRESETS = {
    "light": {
        "label": "Легке (висока якість)",
        "max_dpi": 200,
        "jpeg_quality": 85,
    },
    "medium": {
        "label": "Середнє (рекомендовано)",
        "max_dpi": 150,
        "jpeg_quality": 65,
    },
    "strong": {
        "label": "Сильне (максимальна економія)",
        "max_dpi": 100,
        "jpeg_quality": 45,
    },
}

DEFAULT_PRESET_KEY = "medium"


def _has_own_alpha(pil_img):
    """Перевіряє, чи зображення має власний альфа-канал (не окремий SMask)."""
    if pil_img.mode in ("RGBA", "LA", "PA"):
        return True
    if pil_img.mode == "P" and "transparency" in pil_img.info:
        return True
    return False


def _required_dpi(doc):
    """{xref: найбільша потрібна роздільна здатність (DPI) серед усіх місць, де зображення малюється}.

    Одне й те саме зображення (наприклад, фон) може повторюватись на багатьох
    сторінках, тож беремо найвимогливіше місце, щоб ніде не втратити якість.
    """
    need = {}
    for page in doc:
        for img in page.get_images(full=True):
            xref = img[0]
            try:
                rects = page.get_image_rects(xref)
            except Exception:
                rects = []
            w, h = img[2], img[3]
            for r in rects:
                if r.width > 1 and r.height > 1:
                    dpi = max(w / (r.width / 72.0), h / (r.height / 72.0))
                    need[xref] = max(need.get(xref, 0), dpi)
            if xref not in need and page.rect.width and page.rect.height:
                need[xref] = max(w / (page.rect.width / 72.0), h / (page.rect.height / 72.0))
    return need


def _replace_with_jpeg(doc, xref, jpeg_bytes, size, gray):
    """Підміняє потік зображення готовим JPEG, не чіпаючи SMask та інші ключі.

    page.replace_image() тут не годиться: вона зберігає картинку без втрат
    (файл виходить більшим за оригінал) і губить маску прозорості.
    """
    doc.update_stream(xref, jpeg_bytes, new=False, compress=False)
    doc.xref_set_key(xref, "Filter", "/DCTDecode")
    doc.xref_set_key(xref, "Width", str(size[0]))
    doc.xref_set_key(xref, "Height", str(size[1]))
    doc.xref_set_key(xref, "BitsPerComponent", "8")
    doc.xref_set_key(xref, "ColorSpace", "/DeviceGray" if gray else "/DeviceRGB")
    doc.xref_set_key(xref, "DecodeParms", "null")
    doc.xref_set_key(xref, "Decode", "null")


def compress_pdf_file(src_path, out_path, max_dpi=150, jpeg_quality=65, progress_callback=None):
    """
    Стискає один PDF-файл і зберігає результат за шляхом out_path.

    Повертає кортеж (original_size_bytes, new_size_bytes).
    Якщо стиснення не дало виграшу, результатом стає копія оригіналу
    (файл ніколи не збільшується).
    Кидає виняток, якщо файл не вдалося відкрити чи зберегти взагалі -
    обробка окремих "проблемних" зображень усередині файлу при цьому
    не переривається (вони просто лишаються без змін).
    """
    original_size = os.path.getsize(src_path)

    doc = pymupdf.open(src_path)
    try:
        need = _required_dpi(doc)
        xrefs = sorted(need)
        total = max(len(xrefs), 1)

        for n, xref in enumerate(xrefs, 1):
            try:
                if doc.xref_get_key(xref, "ImageMask")[1] == "true":
                    continue  # штрихові маски не чіпаємо
                has_smask = doc.xref_get_key(xref, "SMask")[0] != "null"
                base = doc.extract_image(xref)
                img_bytes = base["image"]
                pil_img = Image.open(io.BytesIO(img_bytes))

                # Власна прозорість без окремого SMask - не чіпаємо.
                if _has_own_alpha(pil_img) and not has_smask:
                    continue
                if pil_img.mode not in ("RGB", "L"):
                    pil_img = pil_img.convert("RGB")

                w, h = pil_img.size
                cur_dpi = need[xref]
                if max_dpi > 0 and cur_dpi > max_dpi:
                    scale = max_dpi / cur_dpi
                    pil_img = pil_img.resize(
                        (max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)

                buf = io.BytesIO()
                pil_img.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
                new_bytes = buf.getvalue()

                # Замінюємо, лише якщо це реально зменшує розмір зображення.
                if len(new_bytes) < len(img_bytes):
                    _replace_with_jpeg(doc, xref, new_bytes, pil_img.size, pil_img.mode == "L")
            except Exception:
                # Проблемне зображення - пропускаємо, продовжуємо з рештою файлу.
                pass
            if progress_callback:
                progress_callback(n, total)

        doc.save(
            out_path,
            garbage=4,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
            clean=True,
        )
    finally:
        doc.close()

    new_size = os.path.getsize(out_path)
    if new_size >= original_size:
        shutil.copyfile(src_path, out_path)
        new_size = original_size
    return original_size, new_size


def format_size(num_bytes):
    """Форматує розмір у людяному вигляді (Б/КБ/МБ/ГБ)."""
    size = float(num_bytes)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if size < 1024 or unit == "ГБ":
            return f"{size:.0f} {unit}" if unit == "Б" else f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} ГБ"

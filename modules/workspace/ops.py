"""Прості операції над PDF для дій робочого простору (без GUI)."""
import pymupdf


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

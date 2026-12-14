import io

import pymupdf
from PIL import Image

from modules.pdf_translator import pdf_pipeline as pp
from modules.pdf_translator import text_translation


def _scan_pdf(path, dpi):
    px = int(8.27 * dpi), int(11.69 * dpi)
    buf = io.BytesIO()
    Image.new("L", px, 255).save(buf, "PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(path)
    doc.close()


def test_render_dpi_follows_scan_resolution(tmp_path, make_pdf):
    scan = str(tmp_path / "s.pdf")
    _scan_pdf(scan, 300)
    with pymupdf.open(scan) as d:
        assert 300 <= pp.page_render_dpi(d[0], 600) <= 310
    low = str(tmp_path / "l.pdf")
    _scan_pdf(low, 100)
    with pymupdf.open(low) as d:
        assert pp.page_render_dpi(d[0], 600) == pp.MIN_RENDER_DPI
    with pymupdf.open(make_pdf("v.pdf", 1)) as d:
        assert pp.page_render_dpi(d[0], 600) == 600  # вектор - як раніше


def test_render_dpi_is_capped(tmp_path):
    hi = str(tmp_path / "h.pdf")
    _scan_pdf(hi, 900)
    with pymupdf.open(hi) as d:
        assert pp.page_render_dpi(d[0], 600) == 600


def test_extract_lines_from_text_layer(make_pdf):
    with pymupdf.open(make_pdf("t.pdf", 1)) as d:
        lines = pp.extract_lines_from_page(d[0])
    assert lines and lines[0]["text"] == "Page 1"


def test_glossary_retry_when_marker_lost(monkeypatch):
    calls = []

    def fake(texts, **kw):
        calls.append(list(texts))
        # перший виклик "ламає" маркер, повторний (без захисту) - ні
        return [t.replace("QZX0QZ", "") if "QZX0QZ" in t else t.upper()
                for t in texts]
    monkeypatch.setattr(text_translation, "translate_lines", fake)
    r = pp.translate_with_glossary(["say Acme now"], {"Acme"},
                                   target_lang="uk", source_lang="en")
    assert r == ["SAY ACME NOW"] and len(calls) == 2


def test_cover_rect_pads_but_stays_off_neighbours():
    import pymupdf
    from modules.pdf_translator.pdf_layout import cover_rect
    r = pymupdf.Rect(50, 100, 150, 112)
    above, below = pymupdf.Rect(50, 86, 150, 98), pymupdf.Rect(50, 114, 150, 126)
    free = cover_rect(r, [])
    assert free.y0 < r.y0 - 2 and free.y1 > r.y1 + 2 and free.x0 < r.x0 and free.x1 > r.x1
    tight = cover_rect(r, [above, below])
    assert tight.y0 >= (above.y1 + r.y0) / 2 - 1e-6 and tight.y1 <= (below.y0 + r.y1) / 2 + 1e-6
    assert tight.y0 <= r.y0 and tight.y1 >= r.y1


def test_translation_uses_free_space_and_not_tiny(make_pdf):
    """Довший переклад займає вільне місце праворуч і не дрібнішає без потреби."""
    import pymupdf
    from modules.pdf_translator.pdf_layout import draw_translated, find_unicode_font
    font = find_unicode_font()
    d = pymupdf.open()
    pg = d.new_page(width=400, height=200)
    rect = pymupdf.Rect(30, 50, 90, 62)
    fs = draw_translated(pg, [rect], "Дуже довгий переклад короткого рядка", font, others=[])
    assert fs >= 0.85 * 0.85 * rect.height - 0.5         # майже без стискання
    right = max(b[2] for b in pg.get_text("blocks"))
    assert right <= pg.rect.x1 - 17                          # не виходить за праве поле
    # сусід праворуч обмежує розширення: текст стає дрібнішим або переходить на 2 рядки
    pg2 = d.new_page(width=400, height=200)
    neighbour = pymupdf.Rect(120, 50, 180, 62)
    draw_translated(pg2, [rect], "Дуже довгий переклад короткого рядка", font, others=[neighbour])
    assert max(b[2] for b in pg2.get_text("blocks")) <= neighbour.x0


def test_tessdata_user_dir_missing_lang_is_detected_and_healed(tmp_path, monkeypatch):
    from modules.pdf_translator import tesseract_setup as ts
    root = tmp_path / "user"
    sysd = tmp_path / "system"
    (root / "tessdata").mkdir(parents=True)
    sysd.mkdir()
    for d in (root, root / "tessdata"):
        (d / "eng.traineddata").write_bytes(b"e" * 10)
        (d / "osd.traineddata").write_bytes(b"o" * 10)
    (sysd / "ukr.traineddata").write_bytes(b"u" * 10)
    monkeypatch.setattr(ts, "USER_TESSDATA_ROOT", str(root))
    monkeypatch.setattr(ts, "_tessdata_dirs", lambda: [str(root / "tessdata"), str(root), str(sysd)])
    monkeypatch.setenv("TESSDATA_PREFIX", str(root))
    # ukr є лише в системній теці, а Tesseract дивиться в користувацьку -> це «бракує»
    assert ts.missing_languages("ukr") == ["ukr"]
    ts.use_user_tessdata()                       # самолікування: докопіювали з системної теки
    assert ts.missing_languages("ukr") == []
    assert (root / "ukr.traineddata").is_file() and (root / "tessdata" / "ukr.traineddata").is_file()


def test_ocr_adds_latin_to_cyrillic_languages():
    from modules.pdf_translator.ocr import with_latin
    assert with_latin("ukr") == "ukr+eng"
    assert with_latin("ukr+rus") == "ukr+rus+eng"
    assert with_latin("ukr+eng") == "ukr+eng"
    assert with_latin("eng") == "eng"


def test_ocr_fields_in_one_row_are_not_merged():
    """Два поля в одному рядку (мітка зліва й значення справа) - окремі блоки, а не один рядок."""
    from modules.pdf_translator.ocr import _group_words_into_lines
    words = [
        {"text": "Не", "x": 100, "y": 100, "w": 40, "h": 30},
        {"text": "непридатні", "x": 560, "y": 100, "w": 200, "h": 30},
    ]
    groups = _group_words_into_lines(words)
    assert [[w["text"] for w in g] for g in groups] == [["Не"], ["непридатні"]]
    # звичайні пробіли між словами рядок не розривають
    near = [{"text": t, "x": 100 + i * 60, "y": 100, "w": 50, "h": 30} for i, t in enumerate(["Звичайний", "текст", "рядка"])]
    assert len(_group_words_into_lines(near)) == 1

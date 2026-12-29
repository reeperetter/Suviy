import os

import pymupdf
import pytest

from modules.common.outputs import resolve_output_path
from modules.pdf_compressor.compressor_core import compress_pdf_file, format_size
from modules.pdf_merge.merge_core import merge_pdfs, page_count
from modules.pdf_split import split_core as sc


def test_merge_adds_bookmarks(make_pdf, tmp_path):
    a, b = make_pdf("a.pdf", 2), make_pdf("b.pdf", 3)
    out = str(tmp_path / "m.pdf")
    merge_pdfs([a, b], out)
    assert page_count(out) == 5
    with pymupdf.open(out) as d:
        titles = [t for _l, t, _p in d.get_toc()]
    assert titles[:2] == ["a", "b"]


def test_merge_requires_files(tmp_path):
    with pytest.raises(RuntimeError):
        merge_pdfs([], str(tmp_path / "x.pdf"))


@pytest.mark.parametrize("text,n,expected", [
    ("1-3, 5", 6, [(1, 3), (5, 5)]),
    ("2", 2, [(2, 2)]),
])
def test_parse_ranges_ok(text, n, expected):
    assert sc.parse_ranges(text, n) == expected


@pytest.mark.parametrize("text", ["", "abc", "3-1", "0-2", "1-99"])
def test_parse_ranges_errors(text):
    with pytest.raises(RuntimeError):
        sc.parse_ranges(text, 5)


def test_split_modes(make_pdf, tmp_path):
    src = make_pdf("doc.pdf", 5, toc=[[1, "Intro", 1], [1, "Body", 3]])
    out = tmp_path / "out"
    out.mkdir()
    files, skipped = sc.split_pdf(src, str(out), sc.MODE_EACH)
    assert len(files) == 5 and not skipped
    _f, skipped = sc.split_pdf(src, str(out), sc.MODE_EACH)
    assert skipped  # усе вже є
    files, _ = sc.split_pdf(src, str(out), sc.MODE_EVERY_N, 2, skip_existing=False)
    assert [page_count(f) for f in files] == [2, 2, 1]
    files, _ = sc.split_pdf(src, str(out), sc.MODE_BOOKMARKS)
    assert [page_count(f) for f in files] == [2, 3]


def test_split_bookmarks_without_toc(make_pdf, tmp_path):
    with pytest.raises(RuntimeError):
        sc.split_pdf(make_pdf("n.pdf", 2), str(tmp_path), sc.MODE_BOOKMARKS)


def test_compress_roundtrip(make_pdf, tmp_path):
    src = make_pdf("c.pdf", 2)
    out = str(tmp_path / "c_out.pdf")
    original, new = compress_pdf_file(src, out)
    assert original > 0 and new > 0 and os.path.exists(out)
    assert page_count(out) == 2
    assert format_size(2048).startswith("2")


def test_resolve_output_path_collisions(tmp_path):
    used = set()
    first = resolve_output_path(str(tmp_path), "a.pdf", "_x", used, False)
    second = resolve_output_path(str(tmp_path), "a.pdf", "_x", used, False)
    assert first.endswith("a_x.pdf") and second.endswith("a_x_1.pdf")
    open(first, "w").close()
    assert resolve_output_path(str(tmp_path), "b.pdf", "_x", set(), True)
    assert resolve_output_path(str(tmp_path), "a.pdf", "_x", set(), True) is None


def test_ocr_pdf_to_docx_has_text_not_picture(tmp_path):
    import docx
    import pymupdf
    from modules.pdf_convert import converters
    src = pymupdf.open()
    p = src.new_page()
    p.insert_text((72, 100), "scan", fontsize=40)
    pix = p.get_pixmap(dpi=100)
    d = pymupdf.open()
    for _ in range(2):
        pg = d.new_page()
        pg.insert_image(pg.rect, pixmap=pix)
        for k, t in enumerate(["First line of the paragraph which", "continues here and ends.",
                               "Second paragraph."]):
            pg.insert_text((72, 100 + (k * 14 if k < 2 else 70)), t, fontsize=12,
                           render_mode=3, fontname="helv")
    pdf = tmp_path / "a.pdf"
    d.save(str(pdf))
    out = tmp_path / "a.docx"
    converters.pdf_to_docx(str(pdf), str(out))
    texts = [x.text for x in docx.Document(str(out)).paragraphs if x.text.strip()]
    assert len(texts) == 4 and texts[0].startswith("First line")
    assert "ends." in texts[0] and texts[1] == "Second paragraph."
    assert len(docx.Document(str(out)).inline_shapes) == 0


def test_clean_env_restores_system_library_path():
    from modules.common.extproc import clean_env
    assert clean_env({"LD_LIBRARY_PATH": "/app/_internal", "LD_LIBRARY_PATH_ORIG": "/usr/lib",
                      "X": "1"}) == {"LD_LIBRARY_PATH": "/usr/lib", "X": "1"}
    assert "LD_LIBRARY_PATH" not in clean_env({"LD_LIBRARY_PATH": "/app/_internal"})


def _texts_of(prs):
    out = []
    for slide in prs.slides:
        out.append(([sh.text_frame.text for sh in slide.shapes if sh.has_text_frame],
                    [sh for sh in slide.shapes if sh.shape_type == 13]))
    return out


def test_pptx_native_pdf_has_editable_text_and_textless_background(tmp_path):
    import pymupdf
    from pptx import Presentation
    from modules.pdf_convert import converters
    d = pymupdf.open()
    pg = d.new_page()
    pg.draw_rect(pymupdf.Rect(50, 200, 300, 300), fill=(1, 0, 0))
    pg.insert_text((72, 100), "Hello editable world", fontsize=20)
    pdf = tmp_path / "n.pdf"
    d.save(str(pdf))
    out = tmp_path / "n.pptx"
    converters.pdf_to_pptx(str(pdf), str(out))
    (texts, pics), = _texts_of(Presentation(str(out)))
    assert texts == ["Hello editable world"] and len(pics) == 1
    pix = pymupdf.Pixmap(__import__("io").BytesIO(pics[0].image.blob))
    r = int(150 / 72 * 80)  # піксель усередині червоного прямокутника
    assert pix.pixel(int(150 / 72 * 100), int(150 / 72 * 250))[:3] == (255, 0, 0)
    text_zone = [pix.pixel(x, int(150 / 72 * 95)) for x in range(int(150 / 72 * 72), int(150 / 72 * 200))]
    assert all(px[:3] == (255, 255, 255) for px in text_zone) and r > 0


def test_pptx_ocr_pdf_has_text_only(tmp_path):
    import pymupdf
    from pptx import Presentation
    from modules.pdf_convert import converters
    src = pymupdf.open()
    p = src.new_page()
    p.insert_text((72, 100), "scan", fontsize=40)
    pix = p.get_pixmap(dpi=100)
    d = pymupdf.open()
    pg = d.new_page()
    pg.insert_image(pg.rect, pixmap=pix)
    pg.insert_text((72, 100), "Recognised text", fontsize=12, render_mode=3, fontname="helv")
    pdf = tmp_path / "s.pdf"
    d.save(str(pdf))
    out = tmp_path / "s.pptx"
    converters.pdf_to_pptx(str(pdf), str(out))
    (texts, pics), = _texts_of(Presentation(str(out)))
    assert texts == ["Recognised text"] and pics == []


# --- конвертації: порожні сторінки таблиць, порядок тексту ------------------------------------
def _blank_test_pdf(path):
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((50, 80), "Data", fontname="helv", fontsize=12)           # текст
    p = doc.new_page()                                                      # лише сітка: рамки порожніх клітинок
    for x in range(50, 300, 50):
        p.draw_line((x, 50), (x, 300))
    p.draw_rect(pymupdf.Rect(50, 50, 250, 300))
    doc.new_page()                                                          # зовсім порожня
    p = doc.new_page()                                                      # діаграма-«пиріг» без підписів
    p.draw_circle((200, 200), 80, fill=(0.2, 0.4, 0.8))
    doc.save(path)


def test_drop_blank_pages_keeps_text_and_charts(tmp_path):
    from modules.pdf_convert import converters as cv
    path = str(tmp_path / "b.pdf")
    _blank_test_pdf(path)
    assert cv.drop_blank_pages(path) == 2
    with pymupdf.open(path) as d:
        assert len(d) == 2 and "Data" in d[0].get_text() and d[1].get_drawings()


def test_drop_blank_pages_never_empties_document(tmp_path):
    from modules.pdf_convert import converters as cv
    path = str(tmp_path / "e.pdf")
    d = pymupdf.open()
    d.new_page()
    d.new_page()
    d.save(path)
    assert cv.drop_blank_pages(path) == 0
    assert len(pymupdf.open(path)) == 2


@pytest.mark.skipif(not __import__("shutil").which("soffice"), reason="потрібен LibreOffice")
@pytest.mark.parametrize("fit", ["width", "height", "page"])
def test_wide_sheet_has_no_blank_pages(tmp_path, fit):
    import openpyxl
    from openpyxl.styles import Border, Side
    from openpyxl.utils import get_column_letter as L
    from modules.pdf_convert import converters as cv
    thin = Side(style="thin")
    wb = openpyxl.Workbook()
    ws = wb.active
    for c in range(1, 11):
        for r in range(1, 31):
            ws.cell(r, c, f"{r}-{c}")
    for c in range(11, 200):                      # порожні клітинки з рамками далеко праворуч
        ws.column_dimensions[L(c)].width = 14
        for r in range(1, 31):
            ws.cell(r, c).border = Border(left=thin, right=thin, top=thin, bottom=thin)
    src = tmp_path / "wide.xlsx"
    wb.save(src)
    out = tmp_path / f"wide_{fit}.pdf"
    cv.office_to_pdf(str(src), str(out), fit=fit)
    with pymupdf.open(out) as d:
        assert len(d) >= 1 and all(p.get_text().strip() for p in d)


def test_pdf_to_txt_keeps_mixed_script_lines_together(tmp_path):
    from modules.pdf_convert import converters as cv
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((50, 100), "Lorem ipsum", fontname="helv", fontsize=12)    # окремі фрагменти в рядку
    p.insert_text((200, 100), "dolor", fontname="helv", fontsize=12)
    p.insert_text((120, 101.5), "sit", fontname="helv", fontsize=12)
    src = str(tmp_path / "m.pdf")
    doc.save(src)
    out = cv.pdf_to_txt(src, str(tmp_path / "m.txt"))[0]
    text = open(out, encoding="utf-8").read()
    line = [ln for ln in text.splitlines() if "Lorem" in ln][0]          # усі фрагменти - в одному рядку, по порядку
    assert line.index("Lorem") < line.index("sit") < line.index("dolor")


# --- Markdown <-> PDF ---------------------------------------------------------------------------
_MD = """---
title: x
---
# Заголовок

Абзац з **жирним**, *курсивом* і `кодом`.

- один
  - вкладений
- два

| А | Б |
|---|--:|
| 1 | 2 |

---

Кінець після лінії.
"""


def test_markdown_html_front_matter_and_hr_do_not_swallow_text():
    from modules.pdf_convert.markdown_conv import markdown_to_html
    h = markdown_to_html(_MD)
    assert "title: x" not in h and "<h1>Заголовок</h1>" in h
    assert "<b>жирним</b>" in h and "<i>курсивом</i>" in h and "<code>кодом</code>" in h
    assert "<ul><li>один<ul><li>вкладений</li></ul></li><li>два</li></ul>" in h
    assert "<table>" in h and 'align="right">2<' in h
    assert "<hr/>" in h and "Кінець після лінії." in h


def test_markdown_html_escapes_raw_text():
    from modules.pdf_convert.markdown_conv import markdown_to_html
    h = markdown_to_html("a < b & <script>x</script>")
    assert "<script>" not in h and "&lt;" in h


def test_md_to_pdf_renders_formatted_cyrillic_and_pdf_to_md_roundtrips(tmp_path):
    from modules.pdf_convert import converters as cv
    src = tmp_path / "doc.md"
    src.write_text(_MD, encoding="utf-8")
    out = str(tmp_path / "doc.pdf")
    assert cv.md_to_pdf(str(src), out) == [out]
    with pymupdf.open(out) as d:
        text = d[0].get_text()
        assert "Заголовок" in text and "# " not in text and "**" not in text and "Кінець після лінії." in text
    md = cv.pdf_to_md(out, str(tmp_path / "back.md"))[0]
    back = open(md, encoding="utf-8").read()
    assert back.startswith("# Заголовок") and "- один" in back and "| А | Б |" in back


def test_pdf_to_md_refuses_scan_without_text(tmp_path):
    from modules.pdf_convert import converters as cv
    d = pymupdf.open()
    d.new_page()
    src = str(tmp_path / "s.pdf")
    d.save(src)
    with pytest.raises(RuntimeError, match="текстового шару"):
        cv.pdf_to_md(src, str(tmp_path / "s.md"))


def test_convert_targets_include_markdown():
    from modules.workspace import actions
    assert "md" in actions.CONVERT_TARGETS and actions.CONVERT_TARGETS["md"][1] == ".md"

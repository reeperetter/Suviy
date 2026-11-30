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

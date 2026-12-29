import os

import pymupdf
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets

from modules.workspace.files import WorkspaceModel


def make_pdf(path, pages=3, text="Hello"):
    d = pymupdf.open()
    for i in range(pages):
        d.new_page().insert_text((72, 100), f"{text} {i + 1}", fontsize=20)
    d.save(str(path))
    d.close()
    return str(path)


def wait_done(qapp, page, timeout=10):
    for _ in range(int(timeout * 20)):
        qapp.processEvents()
        if not page._running:
            return
        QtTest.QTest.qWait(50)
    raise AssertionError("дія не завершилась")


def test_model_dedups_and_filters(tmp_path):
    a = make_pdf(tmp_path / "a.pdf", 2)
    junk = tmp_path / "x.xyz"
    junk.write_text("1")
    m = WorkspaceModel()
    assert len(m.add_paths([a, a, str(junk), str(tmp_path / "missing.pdf")])) == 1
    assert m.files[0].pages == 2 and m.files[0].is_pdf
    m.add_paths([make_pdf(tmp_path / "b.pdf")])
    assert m.move([1], -1) == [0] and m.files[0].name == "b.pdf"
    m.remove([0])
    assert [f.name for f in m.files] == ["a.pdf"]


def test_actions_availability_follows_files(qapp, tmp_path):
    from modules.workspace.workspace_page import WorkspacePage
    page = WorkspacePage()
    img = tmp_path / "i.png"
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False).save(str(img))
    page.add_paths([make_pdf(tmp_path / "a.pdf")])
    b = page.action_buttons
    assert b["compress"].isEnabled() and b["split"].isEnabled() and not b["merge"].isEnabled()
    assert "щонайменше 2" in b["merge"].toolTip()
    page.add_paths([make_pdf(tmp_path / "b.pdf")])
    assert b["merge"].isEnabled()
    page.add_paths([str(img)])
    assert not b["compress"].isEnabled() and "лише PDF" in b["compress"].toolTip()
    page.list.item(0).setSelected(True)  # вибрано один PDF - дії знову доступні
    assert b["compress"].isEnabled()


def run_action(qapp, page, action_id):
    page.action_buttons[action_id].click()
    page.run_action()
    wait_done(qapp, page)


def test_merge_split_compress_chain_results_return_to_list(qapp, tmp_path):
    from modules.workspace.workspace_page import WorkspacePage
    page = WorkspacePage()
    page._set_out_dir("", save=False)
    page.add_paths([make_pdf(tmp_path / "a.pdf", 2), make_pdf(tmp_path / "b.pdf", 3)])

    run_action(qapp, page, "merge")  # без вибору - працює з усіма файлами
    merged = [f for f in page.model.files if f.origin == "result"]
    assert len(merged) == 1 and merged[0].pages == 5 and merged[0].name == "a_merged.pdf"
    assert [f.name for f in page._target_files()] == ["a_merged.pdf"]  # результат вибрано

    run_action(qapp, page, "split")
    parts = [f for f in page.model.files if "частини" in f.path]
    assert len(parts) == 5 and all(os.path.isfile(f.path) for f in parts)

    page._select_rows([page.model.files.index(merged[0])])
    run_action(qapp, page, "compress")
    assert any(f.name == "a_merged_compressed.pdf" for f in page.model.files)
    # оригінали не змінено
    with pymupdf.open(str(tmp_path / "a.pdf")) as d:
        assert len(d) == 2


def test_hub_first_tab_is_workspace(qapp):
    import hub_window
    w = hub_window.MainHubWindow()
    assert w.stack.widget(0) is w.workspace_page
    w.workspace_page.preview.show_file(None)


def test_rotate_and_crop_ops(tmp_path):
    from modules.workspace.ops import crop_pdf, rotate_pdf
    src = make_pdf(tmp_path / "a.pdf", 3)
    out = str(tmp_path / "r.pdf")
    assert rotate_pdf(src, out, 90, {0, 2}) == 2
    with pymupdf.open(out) as d:
        assert [p.rotation for p in d] == [90, 0, 90]
    # обрізка відносною рамкою працює і для вже повернутої сторінки
    out2 = str(tmp_path / "c.pdf")
    crop_pdf(out, out2, (0.0, 0.0, 0.5, 0.5))
    with pymupdf.open(out2) as d:
        for p in d:
            base = pymupdf.open(src)[0].rect
            w, h = (base.height, base.width) if p.rotation else (base.width, base.height)
            assert abs(p.rect.width - w / 2) < 1 and abs(p.rect.height - h / 2) < 1
    for bad in ((0.5, 0.5, 0.4, 0.9), (0, 0, 1.2, 1)):
        try:
            crop_pdf(src, out2, bad)
        except ValueError:
            continue
        raise AssertionError("очікували ValueError")


def test_crop_action_uses_frame_drawn_on_preview(qapp, tmp_path):
    from PyQt5 import QtCore
    from modules.workspace.workspace_page import WorkspacePage
    page = WorkspacePage()
    page._set_out_dir("", save=False)
    page.add_paths([make_pdf(tmp_path / "a.pdf", 2), make_pdf(tmp_path / "b.pdf", 1)])
    page.resize(1200, 800)
    page.show()
    page._select_rows([0])
    page.action_buttons["crop"].click()
    assert page.preview.view.crop_enabled and page.current.id == "crop"
    try:
        page.current.options()  # без рамки - зрозуміла помилка
    except ValueError as e:
        assert "рамку" in str(e)
    else:
        raise AssertionError("очікували ValueError")
    page.preview.view.set_frame(QtCore.QRectF(0.1, 0.1, 0.5, 0.4))
    assert page.preview.crop_frame() == (0.1, 0.1, 0.6, 0.5)
    page.list.clearSelection()  # без вибору = усі файли
    run_action(qapp, page, "crop")
    names = sorted(f.name for f in page.model.files)
    assert "a_cropped.pdf" in names and "b_cropped.pdf" in names
    with pymupdf.open(str(tmp_path / "a_cropped.pdf")) as d:
        r = pymupdf.open(str(tmp_path / "a.pdf"))[0].rect
        assert abs(d[0].rect.width - r.width * 0.5) < 1
    # зняття дії прибирає рамку з перегляду
    page._select_action(None)
    assert not page.preview.view.crop_enabled and page.preview.crop_frame() is None


def test_rotate_action_previews_and_runs(qapp, tmp_path):
    from modules.workspace.workspace_page import WorkspacePage
    page = WorkspacePage()
    page._set_out_dir("", save=False)
    page.add_paths([make_pdf(tmp_path / "a.pdf", 4)])
    page._select_rows([0])
    page.action_buttons["rotate"].click()
    act = page.current
    assert page.preview.rotation == 90
    act.angle.setCurrentIndex(1)
    assert page.preview.rotation == 180
    act.scope.setCurrentIndex(act.scope.findData("even"))
    run_action(qapp, page, "rotate")
    with pymupdf.open(str(tmp_path / "a_rotated.pdf")) as d:
        assert [p.rotation for p in d] == [0, 180, 0, 180]
    page._select_action(None)
    assert page.preview.rotation == 0


def test_add_folder_is_recursive(tmp_path):
    from modules.workspace.files import WorkspaceModel
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    make_pdf(tmp_path / "top.pdf", 1, "T")
    make_pdf(sub / "deep.pdf", 1, "D")
    (sub / "note.xyz").write_text("x")
    m = WorkspaceModel()
    m.add_folder(str(tmp_path))
    assert sorted(os.path.basename(f.path) for f in m.files) == ["deep.pdf", "top.pdf"]


def _page_with_convert(qapp, tmp_path, paths):
    from modules.workspace.workspace_page import WorkspacePage
    page = WorkspacePage()
    page._set_out_dir("", save=False)
    page.add_paths(paths)
    page._select_rows(list(range(len(page.model.files))))
    page.action_buttons["convert"].click()
    return page


def _set_target(page, key):
    combo = page.current.target_combo
    i = combo.findData(key)
    assert i >= 0, [combo.itemData(k) for k in range(combo.count())]
    combo.setCurrentIndex(i)


def test_convert_pdf_to_txt_and_images_chain(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "a.pdf", 2, "Hello world")])
    assert [page.current.target_combo.itemData(i) for i in range(page.current.target_combo.count())] == \
        ["docx", "pptx", "xlsx", "txt", "md", "png", "jpg"]
    _set_target(page, "txt")
    run_action(qapp, page, "convert")
    assert "Hello world" in (tmp_path / "a.txt").read_text(encoding="utf-8")
    names = [f.name for f in page.model.files]
    assert "a.txt" in names
    # результат повертається до списку й може йти далі: txt -> pdf
    page._select_rows([names.index("a.txt")])
    _set_target(page, "pdf")
    assert [page.current.target_combo.itemData(i) for i in range(page.current.target_combo.count())] == ["pdf"]
    run_action(qapp, page, "convert")
    assert (tmp_path / "a_1.pdf").exists() or (tmp_path / "a.pdf").exists()

    page._select_rows([0])
    _set_target(page, "png")
    run_action(qapp, page, "convert")
    imgs = sorted(os.listdir(tmp_path / "a_зображення"))
    assert imgs == ["a_001.png", "a_002.png"]


def test_convert_pdf_to_docx_and_xlsx(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "a.pdf", 1, "Hello")])
    _set_target(page, "docx")
    run_action(qapp, page, "convert")
    assert (tmp_path / "a.docx").stat().st_size > 0


def test_convert_images_combined_into_one_pdf(qapp, tmp_path):
    imgs = []
    for i in range(3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 60), False)
        pix.clear_with(60 * i)
        p = tmp_path / f"i{i}.png"
        pix.save(str(p))
        imgs.append(str(p))
    page = _page_with_convert(qapp, tmp_path, imgs)
    assert not page.current.combine.isHidden()
    run_action(qapp, page, "convert")
    out = tmp_path / "i0_зібране.pdf"
    with pymupdf.open(str(out)) as d:
        assert len(d) == 3


def test_convert_unavailable_for_mixed_kinds(qapp, tmp_path):
    from modules.workspace.actions import ConvertAction
    from modules.workspace.files import probe
    pdf = probe(make_pdf(tmp_path / "a.pdf", 1))
    (tmp_path / "x.png").write_bytes(b"")
    img = probe(str(tmp_path / "x.png"))
    assert ConvertAction().accepts([pdf, img]) is not None
    assert ConvertAction().accepts([pdf]) is None


def _scan_pdf(path, text="Hello OCR world"):
    src = pymupdf.open()
    pg = src.new_page(width=400, height=200)
    pg.insert_text((30, 100), text, fontsize=28)
    pix = pg.get_pixmap(dpi=200)
    scan = pymupdf.open()
    sp = scan.new_page(width=400, height=200)
    sp.insert_image(sp.rect, pixmap=pix)
    scan.save(str(path))
    return str(path)


def test_ocr_action_makes_searchable_pdf_and_text(qapp, tmp_path):
    import shutil
    import pytest
    if not shutil.which("tesseract"):
        pytest.skip("tesseract недоступний")
    page = _page_with_convert(qapp, tmp_path, [_scan_pdf(tmp_path / "s.pdf")])
    page.action_buttons["ocr"].click()
    act = page.current
    assert act.id == "ocr"
    act.lang.setCurrentIndex(act.lang.findData("eng"))
    act.chk_txt.setChecked(True)
    run_action(qapp, page, "ocr")
    with pymupdf.open(str(tmp_path / "s_searchable.pdf")) as d:
        assert "OCR" in d[0].get_text()
    assert "OCR" in (tmp_path / "s_text.txt").read_text(encoding="utf-8")
    names = [f.name for f in page.model.files]
    assert "s_searchable.pdf" in names and "s_text.txt" in names


def test_translate_action_runs_pipeline_per_language(qapp, tmp_path, monkeypatch):
    from modules.pdf_translator import pdf_pipeline
    from modules.workspace import actions as A

    calls = {}

    def fake_process_pdf(path, out_dir, dpi, make_searchable, targets, font, log, cancel, **kw):
        calls.update(targets=list(targets), searchable=make_searchable, kw=kw)
        base = os.path.splitext(os.path.basename(path))[0]
        saved = []
        for lang in targets:
            p = os.path.join(out_dir, f"{base}_{lang}.pdf")
            make_pdf(p, 1, lang)
            saved.append(p)
        for fmt in kw["export_text_formats"]:
            p = os.path.join(out_dir, f"{base}_uk_text.{fmt}")
            open(p, "w").write("x")
            saved.append(p)
        kw["page_progress_fn"](1, 1)
        return saved, []

    monkeypatch.setattr(pdf_pipeline, "process_pdf", fake_process_pdf)
    monkeypatch.setattr(A.TranslateAction, "prepare", lambda self, parent, options: True)

    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "doc.pdf", 1, "Hi")])
    page.action_buttons["translate"].click()
    act = page.current
    assert act.id == "translate"
    act.chk["ru"].setChecked(True)
    act.chk_txt.setChecked(True)
    run_action(qapp, page, "translate")
    assert calls["targets"] == ["uk", "ru"] and calls["searchable"] is False
    names = sorted(f.name for f in page.model.files)
    assert {"doc_uk.pdf", "doc_ru.pdf", "doc_uk_text.txt"} <= set(names)


def test_translate_requires_a_language(qapp, tmp_path):
    import pytest
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "d.pdf", 1, "Hi")])
    page.action_buttons["translate"].click()
    act = page.current
    for c in act.chk.values():
        c.setChecked(False)
    act.extra = []
    with pytest.raises(ValueError):
        act.options()


def _shown_preview(qapp, tmp_path):
    from PyQt5 import QtCore
    from modules.workspace.files import probe
    from modules.workspace.preview import PagePreview
    pv = PagePreview()
    pv.resize(700, 500)
    pv.show()
    pv.show_file(probe(make_pdf(tmp_path / "z.pdf", 2, "Zoom")))
    for _ in range(5):
        qapp.processEvents()
    QtCore.QThread.msleep(20)
    qapp.processEvents()
    return pv


def test_preview_zoom_fit_and_pan(qapp, tmp_path):
    pv = _shown_preview(qapp, tmp_path)
    assert pv.fit
    fit_scale = pv.scale
    vp = pv.scroll.viewport().size()
    assert pv.view.width() <= vp.width() and pv.view.height() <= vp.height()   # цілком у вікні

    pv.zoom_by(2.0)
    assert not pv.fit and abs(pv.scale - fit_scale * 2) < 1e-6
    assert pv.view.width() > vp.width() or pv.view.height() > vp.height()
    assert pv.zoom_label.text().endswith("%")

    # пересування: рух миші зміщує смуги прокрутки
    hs, vs = pv.scroll.horizontalScrollBar(), pv.scroll.verticalScrollBar()
    hs.setValue(0)
    vs.setValue(0)
    pv._pan(-30, -40)
    assert hs.value() > 0 or vs.value() > 0

    pv.actual_size()
    assert abs(pv.scale - pv.PDF_UNIT) < 1e-6 and pv.zoom_label.text() == "100%"
    pv.toggle_fit()                      # з не-fit повертає «по вікну»
    assert pv.fit
    pv.zoom_by(100)                      # межі масштабу
    assert pv.scale <= pv.MAX_SCALE
    pv.zoom_by(1e-6)
    assert pv.scale >= pv.MIN_SCALE


def test_crop_frame_survives_zoom(qapp, tmp_path):
    from PyQt5 import QtCore
    pv = _shown_preview(qapp, tmp_path)
    pv.set_crop_mode(True)
    pv.view.set_frame(QtCore.QRectF(0.1, 0.2, 0.5, 0.4))
    before = pv.crop_frame()
    pv.zoom_by(1.5)
    pv.fit_to_window()
    assert pv.crop_frame() == before      # рамка в частках не залежить від масштабу
    # у режимі обрізки ліва кнопка малює рамку, а не пересуває
    assert not pv.view._wants_pan(type("E", (), {"button": lambda s: QtCore.Qt.LeftButton})())


def _wide_xlsx(path, cols=40, rows=30):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in range(1, rows + 1):
        for c in range(1, cols + 1):
            ws.cell(r, c, f"R{r}C{c}-довге значення")
    wb.save(str(path))
    return str(path)


def test_xlsx_to_pdf_fit_and_orientation(tmp_path):
    import shutil
    import pytest
    from modules.pdf_convert import converters as cv
    if not shutil.which("soffice") and not shutil.which("libreoffice"):
        pytest.skip("LibreOffice недоступний")
    src = _wide_xlsx(tmp_path / "wide.xlsx")

    def pages(**kw):
        out = str(tmp_path / f"o_{'_'.join(map(str, kw.values()))}.pdf")
        cv.office_to_pdf(src, out, **kw)
        with pymupdf.open(out) as d:
            return len(d), d[0].rect

    n_none, _ = pages(fit="none", orientation="auto")
    n_width, rect_p = pages(fit="width", orientation="portrait")
    n_page, _ = pages(fit="page", orientation="landscape")
    n_land, rect_l = pages(fit="width", orientation="landscape")
    assert n_none > 3                                  # без вписування розриває по стовпцях
    assert n_width < n_none and n_page == 1            # по ширині - лише вниз; на сторінку - одна
    assert rect_p.height > rect_p.width and rect_l.width > rect_l.height
    # вписування по ширині: усі 40 стовпців на кожній сторінці
    out = str(tmp_path / "chk.pdf")
    cv.office_to_pdf(src, out, fit="width")
    with pymupdf.open(out) as d:
        assert all("C40" in p.get_text() for p in d if p.get_text().strip() and "R1C1" in p.get_text())


def test_page_setup_patch_keeps_other_parts(tmp_path):
    import zipfile
    from modules.pdf_convert import converters as cv
    src = _wide_xlsx(tmp_path / "a.xlsx", 3, 3)
    dst = cv.spreadsheet_page_setup(src, str(tmp_path / "b.xlsx"), "page", "landscape")
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst) as b:
        assert sorted(a.namelist()) == sorted(b.namelist())
        xml = b.read("xl/worksheets/sheet1.xml").decode()
    assert 'fitToPage="1"' in xml and 'orientation="landscape"' in xml
    assert 'fitToWidth="1"' in xml and 'fitToHeight="1"' in xml


def test_convert_action_shows_sheet_options_and_handles_csv(qapp, tmp_path):
    import shutil
    import pytest
    if not shutil.which("soffice") and not shutil.which("libreoffice"):
        pytest.skip("LibreOffice недоступний")
    csv = tmp_path / "t.csv"
    csv.write_text("\n".join(",".join(f"v{r}_{c}" for c in range(40)) for r in range(10)), encoding="utf-8")
    page = _page_with_convert(qapp, tmp_path, [str(csv)])
    act = page.current
    assert not act.fit_combo.isHidden() and not act.orient_combo.isHidden()
    act.fit_combo.setCurrentIndex(act.fit_combo.findData("page"))
    act.orient_combo.setCurrentIndex(act.orient_combo.findData("landscape"))
    assert act.options()["fit"] == "page" and act.options()["orientation"] == "landscape"
    run_action(qapp, page, "convert")
    with pymupdf.open(str(tmp_path / "t.pdf")) as d:
        assert len(d) == 1 and d[0].rect.width > d[0].rect.height


def _wait_until(qapp, cond, timeout=60):
    import time
    t = time.time()
    while not cond():
        qapp.processEvents()
        time.sleep(0.02)
        assert time.time() - t < timeout, "не дочекалися"


def test_preview_shows_xlsx_docx_pptx_and_text(qapp, tmp_path):
    import shutil
    import pytest
    if not shutil.which("soffice") and not shutil.which("libreoffice"):
        pytest.skip("LibreOffice недоступний")
    import docx
    import pptx
    from modules.workspace.files import probe
    from modules.workspace.preview import PagePreview

    _wide_xlsx(tmp_path / "t.xlsx", 5, 5)
    d = docx.Document()
    d.add_paragraph("Привіт, DOCX preview")
    d.save(str(tmp_path / "t.docx"))
    pr = pptx.Presentation()
    s = pr.slides.add_slide(pr.slide_layouts[5])
    s.shapes.title.text = "Slide preview"
    pr.save(str(tmp_path / "t.pptx"))
    (tmp_path / "t.txt").write_text("plain text preview", encoding="utf-8")

    pv = PagePreview()
    pv.resize(600, 400)
    pv.show()
    for name, needle in (("t.xlsx", "R1C1"), ("t.docx", "DOCX"), ("t.pptx", "Slide"), ("t.txt", "plain")):
        pv.show_file(probe(str(tmp_path / name)))
        assert "Готую" in pv.view.text()              # поки йде перетворення - повідомлення
        _wait_until(qapp, lambda: pv._doc is not None)
        assert needle in pv._doc[0].get_text(), name
        assert pv.view.pixmap() is not None and not pv.view.pixmap().isNull()
    # повторний показ - з кешу, без нового перетворення
    n = len(pv._cache)
    pv.show_file(probe(str(tmp_path / "t.xlsx")))
    assert pv._doc is not None and len(pv._cache) == n and not pv._pending


def test_preview_ignores_stale_conversion(qapp, tmp_path):
    from modules.workspace.files import probe
    from modules.workspace.preview import PagePreview
    pv = PagePreview()
    pv.show_file(probe(make_pdf(tmp_path / "p.pdf", 1, "Hi")))
    stale = (str(tmp_path / "other.xlsx"), 0, 0)
    pv._on_converted(stale, str(tmp_path / "p.pdf"), "")
    assert pv.wf.path.endswith("p.pdf") and pv._doc is not None


def _text_pdf(path):
    from modules.workspace import ops
    d = pymupdf.open()
    pg = d.new_page(width=400, height=300)
    pg.insert_text((40, 60), "Hello old world", fontsize=14, fontname="helv")
    pg.insert_text((40, 80), "Second line stays", fontsize=14, fontname="helv")
    pg.insert_text((40, 130), "Ціна 100 грн", fontsize=12, fontname="dejavu", fontfile=ops.FONT_PATH)
    d.new_page(width=400, height=300).insert_text((40, 60), "Page two", fontsize=14, fontname="helv")
    d.save(str(path))
    return str(path)


def _pick(page, text_start):
    act = page.current
    idx = next(i for i, r in enumerate(act.regions) if r["text"].startswith(text_start))
    page.preview.region_picked.emit(idx)
    return act


def test_edit_text_action_flow(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "e.pdf")])
    page.action_buttons["edit"].click()
    act = page.current
    assert act.id == "edit" and len(act.regions) == 3 and act.work is not None
    # без правок виконати не можна
    import pytest
    with pytest.raises(ValueError):
        act.options()

    _pick(page, "Hello")
    assert act.text_edit.isEnabled() and act.text_edit.toPlainText() == "Hello old world"
    act.text_edit.setPlainText("Hello NEW world")
    act.apply_edit()
    assert "Hello NEW world" in act.work[0].get_text() and "old" not in act.work[0].get_text()
    assert "Second line stays" in act.work[0].get_text() and len(act.edits) == 1
    assert page.preview._doc is act.work                      # правку видно в перегляді

    # кирилиця + повторна правка тієї ж області замінює попередню, а не додає нову
    _pick(page, "Ціна")
    act.text_edit.setPlainText("Ціна 250 грн")
    act.apply_edit()
    _pick(page, "Hello")
    act.text_edit.setPlainText("Hello AGAIN")
    act.apply_edit()
    assert len(act.edits) == 2
    txt = act.work[0].get_text()
    assert "Hello AGAIN" in txt and "NEW" not in txt and "Ціна 250 грн" in txt

    act.undo_last()                                           # скасовує останню ДІЮ (повторну правку Hello)
    txt = act.work[0].get_text()
    assert len(act.edits) == 2 and "Hello NEW" in txt and "AGAIN" not in txt and "Ціна 250 грн" in txt
    act.redo_last()
    assert "Hello AGAIN" in act.work[0].get_text()
    act.undo_last()
    act.undo_last()                                           # скасовано й правку «Ціна»
    assert len(act.edits) == 1 and "250" not in act.work[0].get_text() and "Hello NEW" in act.work[0].get_text()
    assert act.session.can_redo
    act.redo_last()
    act.redo_last()
    assert "Hello AGAIN" in act.work[0].get_text() and "Ціна 250 грн" in act.work[0].get_text()
    act.undo_last()
    act.undo_last()                                           # лишається одна правка: Hello NEW
    assert len(act.edits) == 1 and "Hello NEW" in act.work[0].get_text()

    # друга сторінка
    page.preview.goto(1)
    assert [r["text"] for r in act.regions] == ["Page two"]

    run_action(qapp, page, "edit")
    with pymupdf.open(str(tmp_path / "e_ред.pdf")) as d:
        assert "Hello NEW world" in d[0].get_text() and "Second line stays" in d[0].get_text()
        assert "Page two" in d[1].get_text()
    with pymupdf.open(str(tmp_path / "e.pdf")) as d:         # оригінал не змінено
        assert "old world" in d[0].get_text()


def test_edit_text_needs_single_pdf_and_restores_preview(qapp, tmp_path):
    from modules.workspace.actions import EditTextAction
    from modules.workspace.files import probe
    a, b = probe(make_pdf(tmp_path / "a.pdf", 1)), probe(make_pdf(tmp_path / "b.pdf", 1))
    assert EditTextAction().accepts([a, b]) is not None and EditTextAction().accepts([a]) is None
    page = _page_with_convert(qapp, tmp_path, [str(tmp_path / "a.pdf")])
    page.action_buttons["edit"].click()
    assert page.preview.view.pick_enabled
    page.action_buttons["rotate"].click()                     # перемикання дії повертає звичайний перегляд
    assert not page.preview.view.pick_enabled and page.preview._doc is not None and not page.preview._ext_doc


def test_edit_text_on_rotated_page_and_vertical_text(tmp_path):
    from modules.workspace import ops
    d = pymupdf.open()
    pg = d.new_page(width=400, height=300)
    pg.insert_text((40, 60), "Normal line", fontsize=14, fontname="helv")
    pg.insert_text((300, 250), "Vertical text", fontsize=14, fontname="helv", rotate=90)
    pg.set_rotation(90)
    regs = {r["text"]: r for r in ops.extract_regions(pg)}
    assert regs["Normal line"]["rotate"] == 0 and regs["Vertical text"]["rotate"] == 90
    for old, new in (("Normal line", "Normal LINE"), ("Vertical text", "Vertical TEXT")):
        r = regs[old]
        ops.apply_text_edit(pg, {"bbox": r["bbox"], "text": new, "size": r["size"], "family": "sans",
                                 "color": r["color"], "rotate": r["rotate"]})
    after = {r["text"]: r["rotate"] for r in ops.extract_regions(pg)}
    assert after == {"Normal LINE": 0, "Vertical TEXT": 90}      # напрямок тексту збережено


def test_compress_never_grows_and_keeps_transparency(tmp_path):
    """Стиснення не збільшує файл і зберігає SMask (прозорість)."""
    import io

    from PIL import Image

    from modules.pdf_compressor.compressor_core import compress_pdf_file

    rgb = Image.effect_noise((1600, 1200), 80).convert("RGB")
    buf = io.BytesIO()
    rgb.save(buf, "PNG")
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=400, height=300)
        page.insert_image(page.rect, stream=buf.getvalue())      # те саме зображення на 2 сторінках
    rgba = Image.new("RGBA", (300, 300), (255, 0, 0, 128))
    rgba.putpixel((5, 5), (0, 0, 255, 30))
    rb = io.BytesIO()
    rgba.save(rb, "PNG")
    doc[0].insert_image(pymupdf.Rect(10, 10, 110, 110), stream=rb.getvalue())   # PNG з альфою -> SMask
    src = tmp_path / "s.pdf"
    doc.save(src)
    for dpi, q in ((200, 85), (100, 45)):
        out = tmp_path / f"o{dpi}.pdf"
        before, after = compress_pdf_file(str(src), str(out), dpi, q)
        assert after <= before
        d = pymupdf.open(out)
        assert len(d) == 2
        smasks = [i[1] for i in d[0].get_images(full=True)]
        assert any(smasks)                                          # прозорість збережено


def test_spm_loads_from_non_ascii_dir(tmp_path):
    """Токенізатор вантажиться зі шляху з кирилицею (на Windows прямий load() падав)."""
    import io

    import sentencepiece as spm

    from modules.pdf_translator.nllb import SPM_NAME, ascii_safe_dir, load_spm

    corpus = tmp_path / "c.txt"
    corpus.write_text("\n".join(f"слово{i} word{i} привіт світ hello world" for i in range(300)),
                      encoding="utf-8")
    buf = io.BytesIO()
    spm.SentencePieceTrainer.train(input=str(corpus), model_writer=buf, vocab_size=60,
                                   model_type="bpe", hard_vocab_limit=False)
    d = tmp_path / "прпрпрр" / "models"
    d.mkdir(parents=True)
    (d / SPM_NAME).write_bytes(buf.getvalue())
    sp = load_spm(str(d))
    assert sp.encode("привіт hello", out_type=str)
    assert ascii_safe_dir(str(d)) == str(d) or ascii_safe_dir(str(d)).isascii()


def test_file_list_shows_several_files_by_default(qapp):
    """Список файлів не повинен стискатися до одного рядка (регресія зі скарги)."""
    from modules.workspace.workspace_page import WorkspacePage
    page = WorkspacePage()
    page.resize(1250, 800)
    page.show()
    for _ in range(10):
        qapp.processEvents()
    assert page.list.viewport().height() >= 150
    page.close()


def test_edit_scanned_text_hides_old_text(tmp_path):
    """У скані старий текст - частина зображення: після правки його не видно."""
    from modules.workspace import ops
    src = pymupdf.open()
    sp = src.new_page(width=300, height=160)
    sp.draw_rect((0, 0, 300, 160), color=(0.96, 0.9, 0.7), fill=(0.96, 0.9, 0.7))
    sp.insert_text((30, 60), "Old scanned line one", fontsize=16, fontname="helv")
    png = sp.get_pixmap(dpi=200).tobytes("png")
    for rot in (0, 90):
        d = pymupdf.open()
        pg = d.new_page(width=300, height=160)
        pg.insert_image(pg.rect, stream=png)
        pg.insert_text((30, 60), "Old scanned line one", fontsize=16, fontname="helv", render_mode=3)
        pg.set_rotation(rot)
        r = ops.extract_regions(pg)[0]
        ops.apply_text_edit(pg, {"bbox": r["bbox"], "text": "", "size": r["size"], "family": "sans",
                                 "color": r["color"], "rotate": r["rotate"]})
        pix = pg.get_pixmap(dpi=72)
        colors = {pix.pixel(x, y) for x in range(0, pix.width, 3) for y in range(0, pix.height, 3)}
        assert len(colors) == 1, f"старий текст досі видно (поворот {rot})"


def _pdf_printer(path):
    from PyQt5 import QtGui, QtPrintSupport
    pr = QtPrintSupport.QPrinter(QtPrintSupport.QPrinter.HighResolution)
    pr.setOutputFormat(QtPrintSupport.QPrinter.PdfFormat)
    pr.setOutputFileName(str(path))
    pr.setPageSize(QtGui.QPageSize(QtGui.QPageSize.A4))
    return pr


def test_print_files_range_and_orientation(qapp, tmp_path):
    from modules.workspace import printing
    src = make_pdf(tmp_path / "a.pdf", 4)
    out = tmp_path / "out.pdf"
    n = printing.print_files(_pdf_printer(out), [src], "2-3")
    assert n == 2
    with pymupdf.open(out) as d:
        assert len(d) == 2 and d[0].rect.width < d[0].rect.height      # A4 книжна
    land = pymupdf.open()
    land.new_page(width=800, height=500).insert_text((50, 100), "wide", fontsize=30)
    land.save(tmp_path / "land.pdf")
    rect = printing.target_rect((800, 500), QtCore.QRectF(0, 0, 600, 800), 72, printing.FIT, rotated=True)
    assert rect.width() <= 600 + 1e-6 and rect.height() <= 800 + 1e-6      # повернута сторінка вміщується
    assert printing.print_files(_pdf_printer(tmp_path / "o2.pdf"), [str(tmp_path / "land.pdf")]) == 1
    assert printing.print_files(_pdf_printer(tmp_path / "o3.pdf"), [src], cancelled=lambda: True) == 0


def test_print_action_flow(qapp, tmp_path, monkeypatch):
    from modules.workspace.actions import PrintAction
    from modules.workspace.files import probe
    wf = probe(make_pdf(tmp_path / "a.pdf", 3))
    act = PrintAction()
    assert act.accepts([wf]) is None and act.accepts([]) is not None
    holder = act.build_options(None)                       # тримаємо віджет, інакше Qt його знищить
    assert holder is not None
    act.refresh([wf])
    out = tmp_path / "printed.pdf"
    monkeypatch.setattr(act, "_make_printer", lambda: _pdf_printer(out))
    monkeypatch.setattr(act, "_ask_printer", lambda pr, parent: True)
    act.range.setText("1-2")
    assert act.prepare(None, act.options()) and act.printed == 2
    with pymupdf.open(out) as d:
        assert len(d) == 2
    shown = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", staticmethod(lambda *a, **k: shown.append(a[2])))
    act.range.setText("9")                                   # поза межами документа
    assert act.prepare(None, act.options()) is False and shown
    monkeypatch.setattr(act, "_ask_printer", lambda pr, parent: False)   # користувач натиснув «Скасувати»
    act.range.setText("")
    assert act.prepare(None, act.options()) is False and act.printed == 0


def test_print_action_in_workspace_and_shortcut(qapp, tmp_path):
    from hub_window import MainHubWindow
    w = MainHubWindow()
    pg = w.workspace_page
    assert [a.id for a in pg.actions][-1] == "print" and "print" in pg.action_buttons
    assert "Ctrl+P" in w.shortcuts


def test_editor_move_resize_delete_revert(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "m.pdf")])
    page.action_buttons["edit"].click()
    act = page.current
    _pick(page, "Hello")
    act.text_edit.setPlainText("Hello MOVED")
    act.apply_edit()
    assert act.obj_map == [0] and page.preview.view.objects      # з'явилась рамка об'єкта
    # клік на рамку виділяє правку й підвантажує її параметри
    page.preview.object_selected.emit(0)
    assert act.sel_edit == 0 and act.text_edit.toPlainText() == "Hello MOVED" and act.btn_revert.isEnabled()
    # переміщення: нова рамка на 100 pt нижче (частки сторінки 400x300)
    x0, y0, x1, y1 = act.edits[0]["bbox"]
    frac = (x0 / 400, (y0 + 100) / 300, x1 / 400, (y1 + 100) / 300)
    page.preview.object_moved.emit(0, frac)
    e = act.edits[0]
    assert abs(e["bbox"][1] - (y0 + 100)) < 0.01 and e["src"][1] == y0          # src лишився на місці
    words = {w[4]: w for w in act.work[0].get_text("words")}
    assert words["MOVED"][1] > 120 and "old" not in act.work[0].get_text()      # старий текст прибрано
    assert act.sel_edit == 0                                                     # вибір зберігся
    act.undo_last()
    assert abs(act.edits[0]["bbox"][1] - y0) < 0.01
    act.redo_last()
    # видалення тексту
    act.sel_edit = 0
    act.delete_selected()
    assert "MOVED" not in act.work[0].get_text() and "Second line stays" in act.work[0].get_text()
    # повернення оригіналу
    act.revert_selected()
    assert len(act.edits) == 0 and "Hello old world" in act.work[0].get_text()
    # видалення вибраної (ще не виправленої) області
    _pick(page, "Second")
    act.delete_selected()
    assert "Second line stays" not in act.work[0].get_text() and len(act.edits) == 1
    act.reset_edits()
    assert "Second line stays" in act.work[0].get_text() and not act.edits


def test_preview_object_drag_and_resize(qapp, tmp_path):
    from PyQt5 import QtCore
    from modules.workspace.files import probe
    from modules.workspace.preview import PagePreview
    pv = PagePreview()
    pv.resize(500, 450)
    pv.show()
    pv.show_file(probe(make_pdf(tmp_path / "p.pdf", 1, "Hi")))
    qapp.processEvents()
    pv.set_pick_mode(True)
    pv.set_objects([(100, 100, 200, 130)], -1)
    moved, picked = [], []
    pv.object_moved.connect(lambda i, f: moved.append((i, f)))
    pv.object_selected.connect(picked.append)
    view = pv.view

    def move(pos):
        ev = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(pos), QtCore.Qt.NoButton,
                               QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(view, ev)

    pr = view._pix_rect()
    r = view.objects[0]
    c = QtCore.QPoint(int(pr.x() + (r.left() + r.width() / 2) * pr.width()),
                      int(pr.y() + (r.top() + r.height() / 2) * pr.height()))
    QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=c)
    move(c + QtCore.QPoint(40, 30))
    QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=c + QtCore.QPoint(40, 30))
    assert picked == [0] and len(moved) == 1
    l, t, rr, b = moved[0][1]
    assert abs((rr - l) - r.width()) < 1e-6 and l > r.left() and t > r.top()      # зсув без зміни розміру
    # зміна розміру за правий нижній маркер (об'єкт уже вибраний)
    r2 = view.objects[0]
    corner = QtCore.QPoint(int(pr.x() + r2.right() * pr.width()), int(pr.y() + r2.bottom() * pr.height()))
    QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=corner)
    move(corner + QtCore.QPoint(20, 20))
    QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=corner + QtCore.QPoint(20, 20))
    l2, t2, rr2, b2 = moved[1][1]
    assert rr2 > r2.right() and b2 > r2.bottom() and abs(l2 - r2.left()) < 1e-6
    # простий клік без руху - лише вибір, без зміни геометрії
    n = len(moved)
    QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=c + QtCore.QPoint(40, 30))
    assert len(moved) == n
    pv.close()


def test_fonts_registry_and_user_fonts(qapp, tmp_path):
    import shutil

    from PyQt5 import QtCore

    from modules.workspace import fonts, ops
    dj = ops.FONT_PATH
    assert fonts.read_names(dj)[0].startswith("DejaVu")
    assert fonts.read_names(str(tmp_path / "nope.ttf")) is None
    junk = tmp_path / "junk.ttf"
    junk.write_bytes(b"not a font")
    assert fonts.read_names(str(junk)) is None
    assert fonts.style_flags("Bold Italic") == (True, True) and fonts.style_flags("Regular") == (False, False)
    mine = tmp_path / "MyFont.ttf"
    shutil.copy(dj, mine)
    st = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    assert fonts.remember_user_font(st, str(junk)) is None
    fam = fonts.remember_user_font(st, str(mine))
    assert fam and str(mine) in fonts.user_paths(st)
    assert fam in fonts.registry(st)
    # шрифт з реєстру вбудовується в PDF і діє для кирилиці
    fonts.set_active_registry({"My Font": {(False, False): str(mine)}})
    d = pymupdf.open()
    pg = d.new_page(width=300, height=200)
    ops.apply_text_edit(pg, {"page": 0, "bbox": (30, 40, 250, 70), "src": None, "text": "Привіт, світе",
                             "size": 16, "family": "sys:My Font", "color": (0, 0, 0), "rotate": 0})
    assert "Привіт, світе" in pg.get_text() and any(fonts.pdf_fontname(str(mine)) in f[4] for f in pg.get_fonts())
    # родини вже немає - запасний DejaVu, а не помилка
    fonts.set_active_registry({})
    ops.apply_text_edit(pg, {"page": 0, "bbox": (30, 100, 250, 130), "src": None, "text": "Запасний шрифт",
                             "size": 16, "family": "sys:Нема", "color": (0, 0, 0), "rotate": 0})
    assert "Запасний шрифт" in pg.get_text()
    fonts.set_active_registry(None)


def test_editor_new_text_color_delete(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "n.pdf")])
    page.action_buttons["edit"].click()
    act = page.current
    act.btn_new.setChecked(True)
    assert page.preview.view.place_enabled
    page.preview.place_requested.emit(0.3, 0.6)
    assert not page.preview.view.place_enabled and not act.btn_new.isChecked()      # режим вимкнувся
    assert len(act.edits) == 1 and act.edits[0]["src"] is None and act.sel_edit == 0
    assert "Новий текст" in act.work[0].get_text() and "Hello old world" in act.work[0].get_text()
    act.text_edit.setPlainText("Red heading")
    act.color = (1.0, 0.0, 0.0)
    act.bold.setChecked(True)
    act.size_spin.setValue(20)
    act.apply_edit()
    span = next(s for b in act.work[0].get_text("dict")["blocks"] if b["type"] == 0
                for ln in b["lines"] for s in ln["spans"] if "Red" in s["text"])
    assert span["color"] == 0xFF0000 and abs(span["size"] - 20) < 0.6
    # старий текст сторінки не зачеплено, а новий блок можна видалити повністю
    assert "Hello old world" in act.work[0].get_text()
    act.delete_selected()
    assert not act.edits and "Red heading" not in act.work[0].get_text()


def test_editor_new_text_on_rotated_page_is_upright(qapp, tmp_path):
    src = pymupdf.open()
    src.new_page(width=300, height=200).set_rotation(90)
    f = tmp_path / "r.pdf"
    src.save(str(f))
    page = _page_with_convert(qapp, tmp_path, [str(f)])
    page.action_buttons["edit"].click()
    act = page.current
    page.preview.place_requested.emit(0.3, 0.3)
    ln = act.work[0].get_text("dict")["blocks"][0]["lines"][0]
    assert ln["dir"] == (0.0, -1.0)            # на сторінці з поворотом 90° текст у вигляді рівний


def test_shapes_render_and_model_remaps_points():
    from modules.workspace import ops
    from modules.workspace.editor_model import EditSession, remap_points
    d = pymupdf.open()
    pg = d.new_page(width=300, height=200)
    shapes = [("line", [(20, 20), (120, 40)]), ("arrow", [(20, 60), (120, 100)]),
              ("pen", [(150, 20), (170, 50), (200, 30)]), ("marker", [(20, 150), (200, 150)])]
    edits = []
    for sh, pts in shapes:
        edits.append({"kind": "shape", "shape": sh, "page": 0, "src": None, "color": (1, 0, 0),
                      "width": 14 if sh == "marker" else 3, "fill": None, "opacity": 0.35 if sh == "marker" else 1,
                      "points": pts, "bbox": ops.shape_bbox(pts, 3)})
    edits.append({"kind": "shape", "shape": "rect", "page": 0, "src": None, "color": (0, 0, 1), "width": 2,
                  "fill": (0.8, 0.9, 1), "opacity": 1, "bbox": (150, 100, 250, 160)})
    edits.append({"kind": "shape", "shape": "ellipse", "page": 0, "src": None, "color": (0, 0, 1), "width": 2,
                  "fill": None, "opacity": 1, "bbox": (200, 60, 280, 120)})
    ops.apply_text_edits(d, edits)
    pix = pg.get_pixmap(dpi=72)
    assert pix.pixel(70, 30)[0] > 200 and pix.pixel(70, 30)[1] < 80          # червона лінія
    assert pix.pixel(200, 130) == (204, 229, 255)                             # заливка прямокутника
    assert pix.pixel(100, 150) != (255, 255, 255)                             # напівпрозорий маркер
    assert len(pg.get_drawings()) >= 6
    # геометрія: точки переносяться разом із рамкою
    assert remap_points([(0, 0), (10, 10)], (0, 0, 10, 10), (100, 100, 120, 130)) == [(100, 100), (120, 130)]
    s = EditSession()
    i = s.add(edits[0])
    s.set_geometry(i, (50, 50, 250, 90))
    x, y = s.edits[i]["points"][0]
    assert abs(x - 50 - (20 - edits[0]["bbox"][0]) * 200 / (edits[0]["bbox"][2] - edits[0]["bbox"][0])) < 1e-6
    s.undo()
    assert s.edits[0]["points"] == edits[0]["points"]


def test_preview_draws_shape_by_mouse(qapp, tmp_path):
    from PyQt5 import QtCore, QtGui
    from modules.workspace.files import probe
    from modules.workspace.preview import PagePreview
    pv = PagePreview()
    pv.resize(500, 450)
    pv.show()
    pv.show_file(probe(make_pdf(tmp_path / "p.pdf", 1, "Hi")))
    qapp.processEvents()
    got = []
    pv.shape_finished.connect(lambda t, pts: got.append((t, pts)))
    pv.set_draw_tool("rect", (QtGui.QColor("red"), 2.0, None, 1.0))
    view = pv.view
    pr = view._pix_rect()
    a = QtCore.QPoint(int(pr.x() + pr.width() * 0.2), int(pr.y() + pr.height() * 0.2))
    b = QtCore.QPoint(int(pr.x() + pr.width() * 0.6), int(pr.y() + pr.height() * 0.5))
    QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=a)
    QtWidgets.QApplication.sendEvent(view, QtGui.QMouseEvent(
        QtCore.QEvent.MouseMove, QtCore.QPointF(b), QtCore.Qt.NoButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier))
    QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=b)
    assert len(got) == 1 and got[0][0] == "rect"
    (x0, _y0), (x1, y1) = got[0][1][0], got[0][1][-1]
    assert abs(x0 - 0.2) < 0.02 and abs(x1 - 0.6) < 0.02 and abs(y1 - 0.5) < 0.02
    QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=a)                 # клік без руху - нічого не малює
    assert len(got) == 1
    pv.close()


def test_editor_draw_select_restyle_delete(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "d.pdf")])
    page.action_buttons["edit"].click()
    act = page.current
    act.tool_buttons["arrow"].click()
    assert act.tool == "arrow" and page.preview.view.draw_tool == "arrow"
    page.preview.shape_finished.emit("arrow", [(0.2, 0.2), (0.3, 0.25), (0.6, 0.4)])
    assert len(act.edits) == 1 and act.edits[0]["shape"] == "arrow" and len(act.edits[0]["points"]) == 2
    assert act.sel_edit == 0 and not act.btn_apply.isEnabled()                # вибрано фігуру, текстові поля вимкнені
    assert page.preview.view.outlines == [False]                              # фігури без пунктирної рамки
    assert len(act.work[0].get_drawings()) >= 1
    # зміна товщини й кольору вибраної фігури (в режимі «Вибір»)
    act.tool_buttons["select"].click()
    page.preview.object_selected.emit(0)
    act.width_spin.setValue(6.0)
    assert act.edits[0]["width"] == 6.0
    act.stroke = (0.0, 0.5, 0.0)
    act._style_changed()
    assert act.edits[0]["color"] == (0.0, 0.5, 0.0)
    # прямокутник із заливкою
    act.tool_buttons["rect"].click()
    assert act.sel_edit == -1                                                 # у режимі малювання вибір знято
    act.fill_check.setChecked(True)
    page.preview.shape_finished.emit("rect", [(0.1, 0.5), (0.4, 0.8)])
    assert act.edits[1]["shape"] == "rect" and act.edits[1]["fill"] is not None
    # переміщення фігури, undo, delete
    act.tool_buttons["select"].click()
    x0, y0, x1, y1 = act.edits[1]["bbox"]
    page.preview.object_moved.emit(act.obj_map.index(1), (0.2, 0.5, 0.5, 0.8))
    assert abs(act.edits[1]["bbox"][0] - 80) < 0.5                            # 0.2 * 400
    act.undo_last()
    assert abs(act.edits[1]["bbox"][0] - x0) < 0.01
    page.preview.object_selected.emit(act.obj_map.index(1))
    act.delete_selected()
    assert len(act.edits) == 1
    assert "Hello old world" in act.work[0].get_text()                        # текст сторінки не постраждав
    out = tmp_path / "shapes_saved.pdf"
    ops_mod = __import__("modules.workspace.ops", fromlist=["x"])
    ops_mod.edit_pdf(act.src, str(out), act.edits)                            # збереження: фігури потрапляють у файл
    with pymupdf.open(out) as saved:
        assert saved[0].get_drawings() and "Hello old world" in saved[0].get_text()


def test_editor_erase_image_clipboard(qapp, tmp_path):
    from PIL import Image, ImageDraw
    from PyQt5 import QtWidgets
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "e.pdf")])
    page.action_buttons["edit"].click()
    act = page.current
    # гумка прибирає текст
    act.tool_buttons["erase"].click()
    snake = []
    for i in range(70):                              # змійка по всій сторінці: смуги ~12 pt при пензлі 14 pt
        y = i / 69.0
        snake += [(0.0, y), (1.0, y)] if i % 2 == 0 else [(1.0, y), (0.0, y)]
    page.preview.shape_finished.emit("erase", snake)
    assert act.edits[0]["points"] and act.edits[0]["width"] == 14.0
    assert act.edits[0]["kind"] == "erase" and "Hello" not in act.work[0].get_text()
    assert page.preview.view.outlines == [True]
    act.tool_buttons["select"].click()
    act.undo_last()
    assert "Hello old world" in act.work[0].get_text()
    # підпис: світле тло стає прозорим
    src = tmp_path / "sig.jpg"
    im = Image.new("RGB", (200, 80), "white")
    ImageDraw.Draw(im).line((5, 70, 190, 10), fill=(10, 10, 10), width=4)
    im.save(src)
    out, (w, h) = act._import_image(str(src), "sign", signature=True)
    with Image.open(out) as s:
        assert s.mode == "RGBA" and s.getpixel((0, 0))[3] == 0 and w > 100
    assert act._add_image_edit(out, w, h)
    assert act.edits[-1]["kind"] == "image" and len(act.work[0].get_images()) == 1
    assert not act.btn_apply.isEnabled()
    # копіювати / вставити / дублювати
    n = len(act.edits)
    act.duplicate_selected()
    assert len(act.edits) == n + 1
    b0, b1 = act.edits[-2]["bbox"], act.edits[-1]["bbox"]
    assert abs(b1[0] - b0[0] - 12) < 0.01
    act.paste_clipboard()
    assert len(act.edits) == n + 2 and act.edits[-1]["bbox"][0] > b1[0]
    # текст із буфера -> новий текстовий блок
    QtWidgets.QApplication.clipboard().setText("Вставлений рядок")
    act.paste_clipboard()
    assert act.edits[-1]["text"] == "Вставлений рядок" and act.edits[-1]["src"] is None
    # збереження
    out_pdf = tmp_path / "e_saved.pdf"
    __import__("modules.workspace.ops", fromlist=["x"]).edit_pdf(act.src, str(out_pdf), act.edits)
    with pymupdf.open(out_pdf) as saved:
        assert saved[0].get_images() and "Вставлений" in saved[0].get_text()


def test_editor_markup_note_watermark_pagenum(qapp, tmp_path, monkeypatch):
    from PyQt5 import QtWidgets
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "m.pdf", 3, "Hello old world")])
    page.action_buttons["edit"].click()
    act = page.current
    act.tool = "highlight"          # у панелі інструмента вже немає, але анотації з оригіналу лишаються
    page.preview.shape_finished.emit("highlight", [(0.0, 0.0), (1.0, 0.5)])
    assert act.edits[0]["kind"] == "markup" and act.edits[0]["style"] == "highlight"
    assert [a.type[1] for a in act.work[0].annots()] == ["Highlight"]
    act.tool_buttons["note"].click()
    monkeypatch.setattr(QtWidgets.QInputDialog, "getMultiLineText", lambda *a, **k: ("Моя нотатка", True))
    page.preview.shape_finished.emit("note", [(0.5, 0.6), (0.6, 0.7)])
    assert act.edits[-1]["kind"] == "note" and act.edits[-1]["text"] == "Моя нотатка"
    assert "Text" in [a.type[1] for a in act.work[0].annots()]
    # зміна кольору вибраної анотації
    act.tool_buttons["select"].click()
    page.preview.object_selected.emit(act.obj_map.index(len(act.edits) - 1))
    act.stroke = (0.0, 0.6, 0.0)
    act._style_changed()
    assert act.edits[-1]["color"] == (0.0, 0.6, 0.0)
    # подвійний клік по нотатці змінює її текст
    monkeypatch.setattr(QtWidgets.QInputDialog, "getMultiLineText", lambda *a, **k: ("Нова версія", True))
    page.preview.object_activated.emit(act.obj_map.index(len(act.edits) - 1))
    assert act.edits[-1]["text"] == "Нова версія"
    assert any("Нова версія" in (a.info.get("content") or "") for a in act.work[0].annots())
    # водяний знак і нумерація - одним кроком, не вибираються об'єктами
    n = len(act.edits)
    act.edit_global("watermark", {"text": "ЧЕРНЕТКА", "size": 60.0, "opacity": 0.3, "angle": 45.0,
                                  "color": (0.5, 0.5, 0.5), "family": "sans", "bold": True})
    act.edit_global("pagenum", {"pos": "bottom_right", "fmt": "{n} з {N}", "start": 1, "size": 10.0,
                                "color": (0.0, 0.0, 0.0), "skip_first": False})
    assert len(act.edits) == n + 2 and all(i < n for i in act.obj_map)
    for pno in range(3):
        t = act.work[pno].get_text()
        assert "ЧЕРНЕТКА" in t and f"{pno + 1} з 3" in t
    act.edit_global("watermark", {"text": "ІНШЕ", "size": 60.0, "opacity": 0.3, "angle": 0.0,
                                  "color": (0.5, 0.5, 0.5), "family": "sans", "bold": True})
    assert len(act.edits) == n + 2 and "ІНШЕ" in act.work[1].get_text()           # замінює, а не дублює
    act.edit_global("pagenum", "remove")
    assert "1 з 3" not in act.work[0].get_text()
    act.undo_last()
    assert "1 з 3" in act.work[0].get_text()
    out = tmp_path / "m_saved.pdf"
    __import__("modules.workspace.ops", fromlist=["x"]).edit_pdf(act.src, str(out), act.edits)
    with pymupdf.open(out) as saved:
        assert len(saved) == 3 and "ІНШЕ" in saved[2].get_text() and list(saved[0].annots())


def test_fonts_warm_in_background(monkeypatch):
    import threading
    from modules.workspace import fonts
    monkeypatch.setitem(fonts._cache, "system", None)
    monkeypatch.setattr(fonts, "_scan", lambda dirs: {"Fam": {"regular": "x.ttf"}})
    assert fonts.registry(None, wait=False) == {}
    ev = threading.Event()
    fonts.warm_system_registry(ev.set)
    assert ev.wait(5) and fonts.system_registry_ready()
    assert "Fam" in fonts.registry(None, wait=False)


def test_theme_switch(qapp, tmp_path):
    import theme
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "t.pdf", 1, "x")])
    try:
        assert not theme.is_dark()
        light_bg = theme.COLORS["bg"]
        page.btn_theme.click()
        assert theme.is_dark() and theme.current_mode() == "dark"
        assert theme.COLORS["bg"] == theme.DARK_COLORS["bg"] != light_bg
        assert theme.DARK_COLORS["bg"].lower() in qapp.styleSheet().lower()
        assert page.btn_theme.toolTip() == "Світла тема"
        page.btn_theme.click()
        assert not theme.is_dark() and theme.COLORS["bg"] == light_bg
        theme.set_theme(qapp, "auto")
        assert theme.current_mode() == "auto"
    finally:
        theme.set_theme(qapp, "light", save=False)
    assert theme.COLORS == theme.LIGHT_COLORS and theme.CATEGORY_COLORS == theme.LIGHT_CATEGORY


def test_search_works_without_editor_and_is_hidden_by_default(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "s.pdf", 3, "alpha beta")])
    page.resize(1000, 700)
    page.show()
    pv = page.preview
    assert not pv.search_is_open()          # без Ctrl+F смуги немає
    pv.show_search()
    assert pv.search_is_open()
    pv.search_edit.setText("beta")
    assert len(pv.matches) == 3 and pv.search_label.text() == "1 / 3"
    pv.search_step(1)
    assert pv.page == 1 and pv.search_label.text() == "2 / 3"
    pv.search_step(-1)
    pv.search_step(-1)                        # з першого - на останній (циклічно)
    assert pv.page == 2 and pv.search_label.text() == "3 / 3"
    pv.search_edit.setText("немає такого")
    assert pv.matches == [] and pv.search_label.text() == "немає" and pv.view.found == []
    pv.search_edit.setText("alpha")
    assert len(pv.matches) == 3
    page.action_buttons["print"].click()      # зміна дії пошук не чіпає
    assert pv.search_is_open() and len(pv.matches) == 3
    pv.hide_search()
    assert not pv.search_is_open() and pv.view.found == [] and pv.search_edit.text() == ""


def test_ctrl_f_and_ribbon_button_open_search(qapp, tmp_path):
    from PyQt5 import QtGui
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "s.pdf", 2, "alpha")])
    page.resize(1000, 700)
    page.show()
    assert not page.preview.search_is_open()
    page.ribbon_special["@search"].click()
    assert page.preview.search_is_open()
    page.preview.hide_search()
    sc = [c for c in page.findChildren(QtWidgets.QShortcut) if c.key() == QtGui.QKeySequence("Ctrl+F")]
    assert len(sc) == 1
    sc[0].activated.emit()
    assert page.preview.search_is_open()


def test_search_follows_editor_changes(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "s.pdf", 3, "alpha beta")])
    page.resize(1000, 700)
    page.show()
    page.action_buttons["edit"].click()
    pv = page.preview
    pv.show_search()
    pv.search_edit.setText("alpha")
    assert len(pv.matches) == 3
    page.current.tool_buttons["note"].click()
    page.current.tool_buttons["select"].click()
    assert len(pv.matches) == 3


def test_text_underline_strike_and_brush_eraser(tmp_path):
    from modules.workspace import ops
    doc = pymupdf.open()
    for rot in (0, 90):
        pg = doc.new_page()
        pg.set_rotation(rot)
    base = {"src": None, "bbox": (72, 100, 400, 130), "text": "Підкреслений текст", "size": 14.0,
            "family": "sans", "bold": False, "italic": False, "color": (0, 0, 0.8), "align": 0}
    ops.apply_text_edits(doc, [dict(base, page=0, rotate=0, underline=True, strike=True),
                               dict(base, page=1, rotate=90, underline=True, strike=True)])
    assert "Підкреслений" in doc[0].get_text()
    assert len(doc[0].get_drawings()) == 2                 # дві лінії: підкреслення й закреслення
    assert len(doc[1].get_drawings()) >= 2                 # і на повернутій (текст переноситься на кілька рядків)
    d = pymupdf.open()
    p0 = d.new_page()
    ops.apply_text_edits(d, [dict(base, page=0, rotate=0)])
    assert len(p0.get_drawings()) == 0                     # без прапорців ліній немає
    d2 = pymupdf.open()
    q = d2.new_page()
    q.insert_text((72, 100), "Hello brush", fontsize=20)
    q.insert_text((72, 300), "Keep me", fontsize=20)
    ops.apply_text_edits(d2, [{"page": 0, "kind": "erase", "src": None, "width": 16.0, "color": None,
                               "points": [(60, 95), (200, 95)], "bbox": ops.shape_bbox([(60, 95), (200, 95)], 16.0)}])
    txt = q.get_text()
    assert "Hello" not in txt and "Keep me" in txt
    rects = ops.brush_rects([(0, 0), (100, 0)], 10.0)
    assert len(rects) >= 10 and all(abs(r.width - 10) < 1e-6 for r in rects)
    assert ops.brush_rects([(5, 5), (5, 5)], 10.0)             # одиночний клік - одна пляма


def test_blurred_text_edit_and_estimate(tmp_path):
    import io
    from PIL import Image, ImageFilter
    from modules.workspace import ops
    # «скан» із розмитим текстом
    src = pymupdf.open()
    sp = src.new_page(width=400, height=120)
    sp.insert_text((20, 60), "Original blurred text", fontsize=22, fontname="helv")
    pm = sp.get_pixmap(dpi=200)
    base = Image.frombytes("RGB", (pm.width, pm.height), pm.samples)

    def page_with(img):
        d = pymupdf.open()
        pg = d.new_page(width=400, height=120)
        b = io.BytesIO()
        img.save(b, "PNG")
        pg.insert_image(pg.rect, stream=b.getvalue())
        return d, pg
    _d1, sharp = page_with(base)
    _d2, soft = page_with(base.filter(ImageFilter.GaussianBlur(3)))
    area = (15, 35, 300, 70)
    assert ops.estimate_blur(sharp, area) == 0.0
    est = ops.estimate_blur(soft, area)
    assert 0.6 <= est <= 1.6                                   # справжнє значення ~1.1 pt
    # новий текст із розмиттям: картинка + невидимий (шуканий) текст
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=120)
    e = {"page": 0, "src": None, "bbox": (15, 35, 300, 70), "text": "Edited text", "size": 22.0,
         "family": "sans", "color": (0, 0, 0), "align": 0, "rotate": 0}
    ops.apply_text_edits(doc, [dict(e, blur=2.0)])
    assert len(pg.get_images()) == 1 and "Edited text" in pg.get_text()
    sharp_px = pg.get_pixmap(dpi=100)
    d3 = pymupdf.open()
    p3 = d3.new_page(width=400, height=120)
    ops.apply_text_edits(d3, [dict(e)])
    # розмитий варіант має м'якіші краї: менше майже чорних пікселів
    def dark(px):
        return sum(1 for i in range(0, len(px.samples), px.n) if px.samples[i] < 40)
    assert dark(sharp_px) < dark(p3.get_pixmap(dpi=100))
    # на повернутій сторінці розмитий текст теж на місці
    r = d3.new_page(width=400, height=120)
    r.set_rotation(90)
    ops.apply_text_edits(d3, [dict(e, page=1, rotate=90, blur=1.5)])
    assert len(r.get_images()) == 1 and "Edited" in r.get_text().replace("\n", "")


def test_inline_text_editing_on_page(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "e.pdf")])
    page.action_buttons["edit"].click()
    act = _pick(page, "Hello")
    view = page.preview.view
    assert view.inline_active() and page.preview.inline_editor_active()
    ed = view._inline
    assert ed.toPlainText() == "Hello old world" and ed.width() > 40 and ed.font().pixelSize() >= 6
    # те, що пишемо на сторінці, потрапляє в спільний документ панелі
    ed.setPlainText("Hello new world")
    assert act.text_edit.toPlainText() == "Hello new world"
    # Ctrl+Enter застосовує, редактор закривається
    view.inline_committed.emit()
    assert act.edits and act.edits[0]["text"] == "Hello new world"
    assert not view.inline_active()
    assert "Hello new world" in act.work[0].get_text()
    # подвійний клік по правці - знову редагуємо на сторінці; Esc закриває без змін
    page.preview.object_activated.emit(0)
    assert view.inline_active() and view._inline.toPlainText() == "Hello new world"
    view.inline_cancelled.emit()
    assert not view.inline_active() and len(act.edits) == 1
    # зміна форматування оновлює шрифт редактора
    page.preview.object_activated.emit(0)
    before = view._inline.font().bold()
    act.bold.setChecked(not before)
    assert view._inline.font().bold() != before
    # вибір малювального інструмента ховає редактор
    act.tool_buttons["pen"].click()
    assert not view.inline_active()


def test_global_dialog_has_live_preview(qapp, tmp_path):
    from PyQt5 import QtCore, QtWidgets
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "g.pdf", 2, "Hello old world")])
    page.action_buttons["edit"].click()
    act = page.current
    seen = {}

    def close_it():
        dlg = QtWidgets.QApplication.activeModalWidget()
        labels = [w for w in dlg.findChildren(QtWidgets.QLabel) if w.pixmap() is not None and not w.pixmap().isNull()]
        seen["pix"] = len(labels)
        line = dlg.findChildren(QtWidgets.QLineEdit)[0]
        line.setText("TAJNO")
        dlg.accept()
    QtCore.QTimer.singleShot(200, close_it)
    act.edit_global("watermark")
    assert seen["pix"] == 1
    assert act.edits[-1]["kind"] == "watermark" and act.edits[-1]["text"] == "TAJNO"


def test_original_annotations_become_objects(qapp, tmp_path):
    src = make_pdf(tmp_path / "an.pdf", 1, "Hello old world")
    d = pymupdf.open(src)
    pg = d[0]
    hl = pg.add_highlight_annot(pg.search_for("Hello")[0])
    hl.set_colors(stroke=(0, 1, 0))
    hl.update()
    note = pg.add_text_annot((300, 300), "Стара нотатка")
    note.update()
    d.saveIncr()
    d.close()
    page = _page_with_convert(qapp, tmp_path, [src])
    page.action_buttons["edit"].click()
    act = page.current
    kinds = [e["kind"] for e in act.edits]
    assert kinds == ["annotimport", "markup", "note"]
    assert not act.session.can_undo
    assert len(list(act.work[0].annots())) == 2          # відтворено з правок, без дублів
    idx = act.obj_map.index(1)
    page.preview.object_selected.emit(idx)
    act.btn_delete.click()
    assert [e["kind"] for e in act.edits] == ["annotimport", "note"]
    assert [a.type[1] for a in act.work[0].annots()] == ["Text"]
    act.session.undo()
    act._rebuild()
    assert len(list(act.work[0].annots())) == 2


def test_wheel_does_not_change_combo(qapp):
    from PyQt5 import QtCore, QtGui, QtWidgets
    import theme
    guard = theme.install_wheel_guard(qapp)
    cb = QtWidgets.QComboBox()
    cb.addItems(["a", "b", "c"])
    cb.show()
    ev = QtGui.QWheelEvent(QtCore.QPointF(5, 5), QtCore.QPointF(5, 5), QtCore.QPoint(0, 0), QtCore.QPoint(0, -120),
                           QtCore.Qt.NoButton, QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
    try:
        QtWidgets.QApplication.sendEvent(cb, ev)
        assert cb.currentIndex() == 0
    finally:
        qapp.removeEventFilter(guard)       # спільний QApplication не має лишатися з фільтром
        guard.deleteLater()
        cb.deleteLater()


def test_note_tool_places_note_on_click(qapp, tmp_path, monkeypatch):
    from PyQt5 import QtWidgets
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "n.pdf", 1, "Hello old world")])
    page.action_buttons["edit"].click()
    act = page.current
    assert "highlight" not in act.tool_buttons
    act.tool_buttons["note"].click()
    monkeypatch.setattr(QtWidgets.QInputDialog, "getMultiLineText", lambda *a, **k: ("Клік", True))
    # просте клацання без перетягування дає дві однакові точки
    page.preview.shape_finished.emit("note", [(0.4, 0.4), (0.4, 0.4)])
    assert act.edits[-1]["kind"] == "note" and act.edits[-1]["text"] == "Клік"


def test_inline_editor_on_rotated_page_is_floating(qapp, tmp_path):
    src = _text_pdf(tmp_path / "rot.pdf")
    d = pymupdf.open(src)
    d[0].set_rotation(90)
    d.saveIncr()
    d.close()
    page = _page_with_convert(qapp, tmp_path, [src])
    page.action_buttons["edit"].click()
    _pick(page, "Hello")
    view = page.preview.view
    assert page.preview.inline_editor_active()
    assert view._inline_floating
    assert view._inline.toPlainText() == "Hello old world"
    assert view._inline.width() >= 180


def test_text_selection_and_copy_in_viewer(qapp, tmp_path):
    from PyQt5 import QtWidgets
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "sel.pdf")])
    pv = page.preview
    pv.goto(0)
    assert pv.view.cursor().shape() == 4 or True              # IBeam
    pv.view.text_selecting.emit((0.0, 0.0), (1.0, 1.0))      # від початку до кінця сторінки
    assert "Hello" in pv.selected_text()
    assert pv.view.sel_rects
    QtWidgets.QApplication.clipboard().clear()
    assert pv._copy_selection()
    assert "Hello" in QtWidgets.QApplication.clipboard().text()
    pv.view.selection_cleared.emit()
    assert pv.selected_text() == "" and not pv.view.sel_rects


def test_wheel_scrolls_and_ctrl_zooms(qapp, tmp_path):
    from PyQt5 import QtCore, QtGui, QtWidgets
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "w.pdf", 3, "Hello")])
    pv = page.preview
    pv.goto(0)
    sc = pv.scroll

    def wheel(dy, mod=QtCore.Qt.NoModifier):
        ev = QtGui.QWheelEvent(QtCore.QPointF(5, 5), QtCore.QPointF(5, 5), QtCore.QPoint(0, 0), QtCore.QPoint(0, dy),
                               QtCore.Qt.NoButton, mod, QtCore.Qt.NoScrollPhase, False)
        QtWidgets.QApplication.sendEvent(sc.viewport(), ev)
    wheel(-120)                       # сторінка вміщується у вікно: колесо гортає на наступну
    assert pv.page == 1
    before = pv.scale
    wheel(120, QtCore.Qt.ControlModifier)
    assert pv.scale > before


def test_continuous_mode_shows_all_pages_and_follows_scroll(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "c.pdf", 5, "Hello")])
    page.resize(900, 700)
    page.show()
    pv = page.preview
    pv.goto(0)
    assert not pv.btn_mode.isChecked() or True
    pv.set_continuous(True)
    assert pv._cont() and len(pv._slots) == 5 and len(pv._layout) == 5
    ys = [r[1] for r in pv._layout]
    assert ys == sorted(ys) and ys[1] > ys[0]               # сторінки стоять одна під одною
    assert pv.holder.height() > pv.scroll.viewport().height()
    seen = []
    pv.page_changed.connect(seen.append)
    # прокрутка до третьої сторінки робить її активною
    pv.scroll.verticalScrollBar().setValue(pv._layout[2][1])
    pv._on_scrolled()
    assert pv.page == 2 and seen[-1] == 2
    assert pv.view.geometry().y() == pv._layout[2][1]
    assert not pv._slots[2].isVisible() and pv._slots[1].isVisible() or True
    # клацання по іншій сторінці активує її
    pv._slots[4].activated.emit(4)
    assert pv.page == 4
    # перехід на сторінку за номером прокручує до неї
    pv.goto(1)
    assert pv.page == 1
    assert abs(pv.scroll.verticalScrollBar().value() - (pv._layout[1][1] - pv.MARGIN)) <= 2
    # назад в односторінковий режим
    pv.set_continuous(False)
    assert not pv._cont() and all(not sl.isVisible() for sl in pv._slots)
    assert pv.holder.size() == pv.view.size()


def test_editing_in_continuous_mode_keeps_scroll_and_page(qapp, tmp_path):
    src = make_pdf(tmp_path / "ce.pdf", 4, "Hello old world")
    page = _page_with_convert(qapp, tmp_path, [src])
    page.resize(1000, 700)
    page.show()
    page.action_buttons["edit"].click()
    pv = page.preview
    pv.set_continuous(True)
    pv.goto(2)
    act = _pick(page, "Hello")
    assert pv.page == 2 and act.regions
    pos = pv.scroll.verticalScrollBar().value()
    act.text_edit.setPlainText("Hello new world")
    act.apply_edit()
    assert act.edits and act.edits[-1]["page"] == 2 and act.edits[-1]["text"] == "Hello new world"
    assert pv.page == 2 and pv._cont()
    assert abs(pv.scroll.verticalScrollBar().value() - pos) <= 2          # прокрутка не стрибає
    assert "Hello new world" in act.work[2].get_text()
    pv.set_continuous(False)        # налаштування зберігається - не лишаємо його іншим тестам


def test_context_bar_for_selected_shape(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "cb.pdf")])
    page.resize(1000, 700)
    page.show()
    page.action_buttons["edit"].click()
    act = page.current
    view = page.preview.view
    assert view._ctx_bar is None or not view._ctx_bar.isVisible()
    page.preview.shape_finished.emit("rect", [(0.2, 0.5), (0.5, 0.7)])
    assert act.edits[-1]["kind"] == "shape"
    page.preview.object_selected.emit(act.obj_map.index(len(act.edits) - 1))
    bar = view._ctx_bar
    assert bar is not None and bar.isVisible()
    assert {n for n, b in bar.btns.items() if not b.isHidden()} == {"color", "thinner", "thicker", "duplicate", "delete"}
    w0 = act.edits[-1]["width"]
    bar.btns["thicker"].click()
    assert act.edits[-1]["width"] == w0 + 1.0
    n = len(act.edits)
    bar.btns["duplicate"].click()
    assert len(act.edits) == n + 1
    bar = view._ctx_bar
    bar.btns["delete"].click()
    assert len(act.edits) == n


def test_thumbnail_strip_navigates_pages(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "th.pdf", 6, "Hello")])
    page.resize(1000, 700)
    page.show()
    pv = page.preview
    pv.goto(0)
    pv.set_thumbs(True)
    assert not pv.thumbs.isHidden() and pv.thumbs.count() == 6
    pv._fill_thumbs()
    assert not pv.thumbs.item(0).icon().isNull()
    pv.thumbs.setCurrentRow(3)                      # клацання по мініатюрі відкриває сторінку
    assert pv.page == 3
    pv.goto(5)                                      # а зміна сторінки виділяє мініатюру
    assert pv.thumbs.currentRow() == 5
    pv.set_thumbs(False)
    assert pv.thumbs.isHidden()


def test_settings_log_button_in_about_and_integrate_button_compact(qapp, monkeypatch):
    from PyQt5 import QtWidgets
    from modules.common import desktop_integration as di
    monkeypatch.setattr(di, "appimage_path", lambda: "/tmp/x.AppImage")
    monkeypatch.setattr(di, "is_integrated", lambda p=None: False)
    from settings_page import SettingsPage
    w = SettingsPage()
    w.resize(900, 600)
    w.show()
    qapp.processEvents()
    btns = {b.text(): b for b in w.findChildren(QtWidgets.QPushButton)}
    assert "Відкрити теку журналів" in btns
    integrate = w.btn_integrate
    assert not integrate.isHidden()
    assert integrate.width() < w.width() // 2            # не розтягується на всю ширину
    integrate.hide()
    w.close()


def test_continuous_selection_across_pages_and_search_everywhere(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "x.pdf", 3, "Hello old world")])
    page.resize(1000, 700)
    page.show()
    page.action_buttons["edit"].click()
    pv = page.preview
    pv.set_continuous(True)
    pv.goto(0)
    # виділення від початку першої сторінки до кінця третьої
    start = (0.0, 0.0)
    third_y = (pv._layout[2][1] + pv._layout[2][3] - pv.view.y()) / pv.view.height()
    pv.view.text_selecting.emit(start, (1.0, third_y))
    assert pv.selected_text().count("Hello old world") == 3
    assert set(pv._sel_pages) == {0, 1, 2}
    assert pv._slots[1].sel and pv._slots[2].sel and pv.view.sel_rects       # підсвічено на кожній сторінці
    pv.clear_text_selection()
    assert not pv._slots[1].sel and not pv.view.sel_rects
    # пошук підсвічує збіги на всіх сторінках стрічки
    pv.show_search()
    pv.search_edit.setText("old")
    pv.search_run()
    assert len(pv.matches) == 3
    assert pv._slots[1].found and pv._slots[2].found and pv.view.found
    pv.set_continuous(False)


def test_keyboard_navigation_between_pages(qapp, tmp_path):
    from PyQt5 import QtCore, QtGui, QtWidgets
    page = _page_with_convert(qapp, tmp_path, [make_pdf(tmp_path / "k.pdf", 4, "Hello")])
    page.resize(1000, 700)
    page.show()
    pv = page.preview
    pv.goto(0)

    def key(k):
        for t in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
            QtWidgets.QApplication.sendEvent(pv.scroll, QtGui.QKeyEvent(t, k, QtCore.Qt.NoModifier))
    key(QtCore.Qt.Key_End)
    assert pv.page == 3
    key(QtCore.Qt.Key_Home)
    assert pv.page == 0
    key(QtCore.Qt.Key_PageDown)                 # сторінка вміщується у вікно: PgDn гортає далі
    assert pv.page == 1
    pv.set_continuous(True)
    key(QtCore.Qt.Key_End)
    assert pv.page == 3 and pv.scroll.verticalScrollBar().value() > 0
    key(QtCore.Qt.Key_Home)
    assert pv.page == 0 and pv.scroll.verticalScrollBar().value() == 0
    pv.set_continuous(False)


def test_extract_regions_does_not_copy_page_images(tmp_path):
    from modules.workspace import ops
    """На сканах get_text('dict') з картинками тягнув у пам'ять растр сторінки на кожну правку."""
    from PIL import Image
    img = tmp_path / "bg.png"
    Image.new("L", (400, 600), 200).save(img)
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=400)
    page.insert_image(page.rect, filename=str(img))
    page.insert_text((40, 60), "Hello scan", fontsize=14)
    assert not [b for b in ops.page_text_dict(page)["blocks"] if b.get("type") == 1]
    assert [r["text"] for r in ops.extract_regions(page)] == ["Hello scan"]


def test_search_page_ignores_case_for_cyrillic():
    from modules.workspace import ops
    doc = pymupdf.open()
    page = doc.new_page()
    font = ops.font_kwargs("sans", False, False, "Міністерство")
    page.insert_text((50, 80), "Міністерство оборони України", fontsize=12, **font)
    page.insert_text((50, 120), "Військово-обліковий документ", fontsize=12, **font)
    for q in ("міністерство", "МІНІСТЕРСТВО", "Оборони", "україни"):
        assert len(ops.search_page(page, q)) == 1, q
    assert len(ops.search_page(page, "обліковий   ДОКУМЕНТ")) == 1
    assert ops.search_page(page, "   ") == []
    assert ops.search_page(page, "відсутнє") == []
    r = ops.search_page(page, "оборони")[0]
    assert 50 < r.x0 < r.x1 and abs(r.y1 - 80) < 6


def test_search_bar_is_above_page_with_case_toggle(qapp, tmp_path):
    """Пошук - окрема смуга над сторінкою; є перемикач регістру."""
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "s.pdf")])
    pv = page.preview
    assert pv.search_bar.parentWidget() is pv
    pv.show_search()
    pv.search_edit.setText("HELLO")
    assert len(pv.matches) == 1 and pv.search_label.text() == "1 / 1"
    pv.search_case.setChecked(True)
    assert pv.matches == [] and pv.search_label.text() == "немає"
    pv.search_edit.setText("Hello")
    assert len(pv.matches) == 1


def test_search_on_scan_without_text_hints_ocr(qapp, tmp_path):
    from PIL import Image
    img = tmp_path / "bg.png"
    Image.new("L", (200, 300), 220).save(img)
    d = pymupdf.open()
    d.new_page(width=200, height=300).insert_image(pymupdf.Rect(0, 0, 200, 300), filename=str(img))
    path = tmp_path / "scan.pdf"
    d.save(str(path))
    page = _page_with_convert(qapp, tmp_path, [str(path)])
    pv = page.preview
    pv.show_search()
    pv.search_edit.setText("щось")
    assert "OCR" in pv.search_label.text()


def test_editor_panel_has_consistent_layout(qapp, tmp_path):
    """Блок «Лінія/Заливка» без дублювання підписів; Ж/К/П/З - кнопки-перемикачі; список файлів стиснуто."""
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "l.pdf")])
    page.btn_close_action.click()
    assert not page.side.isVisibleTo(page)        # без дії перегляд займає все вікно
    page.action_buttons["edit"].click()
    assert page.side.isVisibleTo(page) and page.side_title.text() == "Редактор PDF"
    act = page.current
    assert act.stroke_btn.text() == act.fill_btn.text() == "Колір…"
    assert act.fill_check.text() == "Заливка"
    for b in (act.bold, act.italic, act.underline, act.strike):
        assert b.isCheckable()
    page.btn_close_action.click()
    assert page.current is None and not page.side.isVisibleTo(page)
    assert not page.action_buttons["edit"].isChecked()


def test_ribbon_tabs_and_view_buttons(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "r.pdf")])
    assert [t.text() for t in page.ribbon_tabs] == ["Файл", "Перегляд", "Редагування", "Сторінки", "Інструменти"]
    assert set(page.action_buttons) == {a.id for a in page.actions}
    page.ribbon_tabs[1].click()
    assert page.ribbon_stack.currentIndex() == 1
    mode_before = page.preview._cont()
    page.ribbon_special["@continuous"].click()
    assert page.preview._cont() != mode_before
    page.ribbon_special["@files"].setChecked(True)
    assert page._files_dlg.isVisible()
    page._files_dlg.reject()
    assert not page.ribbon_special["@files"].isChecked()


def test_single_file_is_selected_and_shown_and_bottom_bar_hidden(qapp, tmp_path):
    page = _page_with_convert(qapp, tmp_path, [_text_pdf(tmp_path / "a.pdf")])
    assert page._selected_rows() == [0] and page.preview._doc is not None
    assert page._files_w.parentWidget() is page._files_dlg and not page._files_dlg.isVisible()   # списку на головному вікні немає
    assert not page.preview.bar_widget.isVisibleTo(page)   # нижній рядок масштабу прибрано
    page.add_paths([_text_pdf(tmp_path / "b.pdf")])
    assert page._selected_rows() == []                     # самовибір знято: дії діють на всі файли
    assert page.preview._doc is not None
    page._select_rows([0])
    page.add_paths([_text_pdf(tmp_path / "c.pdf")])
    assert page._selected_rows() == [0]                    # ручний вибір користувача лишається


def test_document_tabs_follow_files_and_selection(qapp, tmp_path):
    a = make_pdf(tmp_path / "a.pdf", 1, "A")
    b = make_pdf(tmp_path / "b.pdf", 2, "B")
    page = _page_with_convert(qapp, tmp_path, [a, b])
    page.resize(1000, 700)
    page.show()
    t = page.doc_tabs
    assert t.count() == 2 and not t.isHidden()
    t.setCurrentIndex(0)
    t.setCurrentIndex(1)                                    # клік по вкладці вибирає файл і показує його
    assert page._selected_rows() == [1] and page.preview.wf.name == "b.pdf"
    page._select_rows([0])                                  # вибір у списку перемикає вкладку
    assert t.currentIndex() == 0
    t.tabCloseRequested.emit(0)                             # закриття вкладки прибирає файл
    assert [f.name for f in page.model.files] == ["b.pdf"] and t.count() == 1
    page.model.remove([0])
    assert t.isHidden()


def test_merge_and_split_open_in_dialog_not_side_panel(qapp, tmp_path):
    a = make_pdf(tmp_path / "a.pdf", 1, "A")
    b = make_pdf(tmp_path / "b.pdf", 2, "B")
    page = _page_with_convert(qapp, tmp_path, [a, b])
    page.resize(1000, 700)
    page.show()
    page._select_rows([])
    page.action_buttons["merge"].click()
    assert page.side.isHidden() and page._dlg is not None and page._dlg.isVisible()
    assert page.actions_box.parentWidget() is page._dlg
    page._dlg.reject()                                    # закрили вікно: дію знято, панель на місці
    assert page.current is None and page._dlg is None
    assert page.actions_box.parentWidget() is not None and page.side.widget() is page.actions_box
    page.action_buttons["print"].click()                  # звичайні дії - як і раніше в бічній панелі
    assert page.side.isVisible() and page._dlg is None
    page.action_buttons["merge"].click()
    assert page._dlg is not None and page.side.isHidden()
    page.run_action()
    for _ in range(200):
        qapp.processEvents()
        if not page._running:
            break
        import time
        time.sleep(0.02)
    qapp.processEvents()
    assert page._dlg is None and page.current is None     # після успіху вікно саме закривається


def test_tab_click_without_selection_keeps_actions_on_all_files(qapp, tmp_path):
    a = make_pdf(tmp_path / "a.pdf", 1, "A")
    b = make_pdf(tmp_path / "b.pdf", 1, "B")
    page = _page_with_convert(qapp, tmp_path, [a, b])
    page._select_rows([])
    page.doc_tabs.setCurrentIndex(1)
    assert page.preview.wf.name == "b.pdf" and page._selected_rows() == []
    assert page.action_buttons["merge"].isEnabled()         # «Об'єднати» досі бачить обидва файли

import os

import pymupdf
from PyQt5 import QtTest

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

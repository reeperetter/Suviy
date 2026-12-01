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

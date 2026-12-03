import os

from PyQt5 import QtWidgets



def test_hub_has_workspace_and_settings_only(qapp):
    import hub_window
    w = hub_window.MainHubWindow()
    assert w.stack.count() == 2
    assert w.stack.widget(0) is w.workspace_page and w.stack.widget(1) is w.settings_page


def test_window_geometry_is_remembered(qapp):
    import hub_window
    from modules.common.settings import app_settings
    app_settings().remove("window/geometry")
    w = hub_window.MainHubWindow()
    w.resize(1111, 777)
    w.show()
    w.close()
    w2 = hub_window.MainHubWindow()
    assert (w2.width(), w2.height()) == (1111, 777)


def test_shortcuts_select_actions_and_open_file_dialog(qapp, make_pdf, monkeypatch):
    import hub_window
    w = hub_window.MainHubWindow()
    # Активація вікна в offscreen недоступна - викликаємо сам шорткат.
    w.shortcuts["Ctrl+,"].activated.emit()
    assert w.stack.currentIndex() == 1
    w.shortcuts["Esc"].activated.emit()            # Esc - назад з налаштувань
    assert w.stack.currentIndex() == 0
    w.workspace_page.btn_settings.click()
    assert w.stack.currentIndex() == 1
    w.settings_page.btn_back.click()
    assert w.stack.currentIndex() == 0
    w.go_to_module(1)
    w.shortcuts["Ctrl+0"].activated.emit()
    assert w.stack.currentIndex() == 0

    pg = w.workspace_page
    pg.add_paths([make_pdf("a.pdf", 2), make_pdf("b.pdf", 2, folder="b")])
    pg._select_rows([0, 1])
    w.go_to_module(1)
    w.shortcuts["Ctrl+1"].activated.emit()           # 1-ша дія - «Об'єднати»
    assert w.stack.currentIndex() == 0 and pg.current.id == "merge"
    assert pg.action_buttons["merge"].isChecked()
    w.shortcuts["Ctrl+1"].activated.emit()           # повтор нічого не ламає
    assert pg.current.id == "merge" and pg.action_buttons["merge"].isChecked()
    pg._select_rows([0])
    w.shortcuts["Ctrl+2"].activated.emit()           # «Розділити» доступне для одного PDF
    assert pg.current.id == "split"
    w.shortcuts["Ctrl+1"].activated.emit()           # «Об'єднати» для одного файлу недоступне
    assert pg.current.id == "split"

    calls = []
    monkeypatch.setattr(pg, "add_files_dialog", lambda: calls.append(1))
    w.go_to_module(1)
    w.shortcuts["Ctrl+O"].activated.emit()
    assert calls == [1] and w.stack.currentIndex() == 0


def test_settings_page_workers_and_model_state(qapp, monkeypatch, tmp_path):
    import hub_window
    from modules.common.settings import app_settings
    from modules.pdf_translator import nllb
    from modules.pdf_translator.ocr import ocr_worker_count

    monkeypatch.setenv("PDFMANAGER_MODELS_DIR", str(tmp_path / "models"))
    app_settings().setValue("ocr/workers", 0)
    w = hub_window.MainHubWindow()
    page = w.settings_page
    assert w.stack.count() == 2 and w.workspace_page.btn_settings.text().endswith("Налаштування")

    # кількість потоків: збереження і використання в OCR
    page.workers_combo.setCurrentIndex(page.workers_combo.findData(3))
    assert int(app_settings().value("ocr/workers")) == 3
    assert ocr_worker_count() == 3
    page.workers_combo.setCurrentIndex(0)
    assert ocr_worker_count() <= 4

    # стан моделі: немає -> є -> видалення
    page.refresh()
    assert "Не завантажена" in page.nllb_status.text()
    assert page.btn_nllb_download.isEnabled() and not page.btn_nllb_delete.isEnabled()
    model = os.path.join(str(tmp_path / "models"), nllb.get_spec('600m').subdir)
    os.makedirs(model)
    for n in ("model.bin", "config.json", nllb.SPM_NAME, "shared_vocabulary.json"):
        open(os.path.join(model, n), "wb").write(b"x")
    page.refresh()
    assert "Завантажена" in page.nllb_status.text() and page.btn_nllb_delete.isEnabled()
    monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                        staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes))
    page._delete_nllb()
    assert not os.path.exists(model) and page.btn_nllb_download.isEnabled()


def test_settings_reset_window(qapp, monkeypatch):
    import hub_window
    from modules.common.settings import app_settings
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", staticmethod(lambda *a, **k: 0))
    app_settings().setValue("window/geometry", b"x")
    hub_window.MainHubWindow().settings_page._reset_window()
    assert app_settings().value("window/geometry") is None


def test_settings_translation_selftest(qapp, monkeypatch, tmp_path):
    import threading

    import hub_window
    from modules.pdf_translator import nllb

    class _Tr:
        def translate(self, texts, src, tgt, cancel_event=None):
            return [f"[{src}->{tgt}] {t}" for t in texts]
    monkeypatch.setattr(nllb, "get_translator", lambda: _Tr())
    shown = []
    mb = QtWidgets.QMessageBox
    monkeypatch.setattr(mb, "information", staticmethod(lambda *a, **k: shown.append(a[2])))
    monkeypatch.setattr(mb, "warning", staticmethod(lambda *a, **k: shown.append(a[2])))
    page = hub_window.MainHubWindow().settings_page
    page._test_nllb()
    assert shown and "ukr_Cyrl → eng_Latn" in shown[0] and "[eng_Latn->ukr_Cyrl]" in shown[0]
    assert threading.active_count() >= 1


def test_actions_have_icons_and_categories(qapp):
    from modules.workspace.workspace_page import GROUP_CATS, WorkspacePage
    page = WorkspacePage()
    for a in page.actions:
        assert a.icon, a.id
        assert a.group in GROUP_CATS, a.id
        b = page.action_buttons[a.id]
        assert not b.icon().isNull()
        assert b.property("cat") == GROUP_CATS[a.group]
    assert not page.btn_settings.icon().isNull()
    assert not page.btn_run.icon().isNull()


def test_window_opens_maximized_by_default_then_remembers(qapp):
    import hub_window
    from modules.common.settings import app_settings
    app_settings().remove("window/geometry")
    w = hub_window.MainHubWindow()
    w.show_initial()
    assert w.isMaximized()
    w.close()
    w2 = hub_window.MainHubWindow()
    w2.show_initial()
    assert w2.isMaximized()           # розгорнутий стан запамʼятовано
    w2.showNormal()
    w2.resize(1111, 777)
    w2.close()
    w3 = hub_window.MainHubWindow()
    w3.show_initial()
    assert not w3.isMaximized()
    app_settings().remove("window/geometry")

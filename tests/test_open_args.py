import os

import pymupdf
from PyQt5 import QtCore

from modules.common import single_instance as si


def make_pdf(path, pages=1, text="Hello"):
    d = pymupdf.open()
    for i in range(pages):
        d.new_page().insert_text((72, 100), f"{text} {i + 1}", fontsize=20)
    d.save(str(path))
    d.close()
    return str(path)


def test_paths_from_argv_filters_and_accepts_file_urls(tmp_path):
    a = make_pdf(tmp_path / "a b.pdf", 1, "x")
    junk = tmp_path / "x.exe"
    junk.write_bytes(b"1")
    uri = "file://" + str(a).replace(" ", "%20")
    got = si.paths_from_argv(["--flag", str(a), str(junk), str(tmp_path / "немає.pdf"), uri])
    assert got == [os.path.abspath(a)]


def test_second_launch_hands_file_to_running_instance(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(si, "server_name", lambda: f"suviy-test-{os.getpid()}")
    a = make_pdf(tmp_path / "a.pdf", 1, "x")
    got = []
    server = si.OpenServer()
    server.paths_received.connect(got.extend)
    assert server.ok
    assert si.send_to_running([str(a)], timeout_ms=1500)
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(500, loop.quit)
    loop.exec_()
    assert got == [str(a)]
    server.server.close()
    assert not si.send_to_running([str(a)], timeout_ms=200)         # сервера немає - запускаємось самі


def test_open_paths_selects_single_file_and_shows_it(qapp, tmp_path):
    from hub_window import MainHubWindow
    a = make_pdf(tmp_path / "a.pdf", 2, "x")
    win = MainHubWindow()
    win.open_paths([str(a)])
    wp = win.workspace_page
    assert [f.path for f in wp.model.files] == [str(a)]
    assert wp.preview.wf is not None and wp.preview.wf.path == str(a)
    win.open_paths([str(a)])                                          # повторно: без дубліката
    assert len(wp.model.files) == 1


def test_paths_from_argv_joins_unquoted_path_with_spaces(tmp_path):
    d = tmp_path / "Мої документи"
    d.mkdir()
    a = make_pdf(d / "звіт 2026.pdf", 1, "x")
    # так приходить шлях, коли команда файлової асоціації записана без лапок: Suviy.exe %1
    parts = str(a).split(" ")
    assert len(parts) > 1
    assert si.paths_from_argv(parts) == [os.path.abspath(a)]
    assert si.paths_from_argv(['"' + str(a) + '"']) == [os.path.abspath(a)]      # лапки зайві

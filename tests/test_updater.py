import hashlib
import io
import json
import threading

import pytest

from modules.updater import core
from modules.updater.core import (
    ReleaseInfo, UpdateError, is_newer, parse_release, parse_sums, parse_version,
)


def _release_json(tag="v1.2.0", **extra):
    base = {
        "tag_name": tag, "draft": False, "prerelease": False, "body": "Нове",
        "html_url": "https://github.com/reeperetter/Suviy/releases/tag/" + tag,
        "assets": [
            {"name": core.WIN_SETUP, "size": 10,
             "browser_download_url": core.DOWNLOAD_PREFIX + f"{tag}/{core.WIN_SETUP}"},
            {"name": core.SUMS_NAME, "size": 1,
             "browser_download_url": core.DOWNLOAD_PREFIX + f"{tag}/{core.SUMS_NAME}"},
        ],
    }
    base.update(extra)
    return base


def test_version_parsing_and_comparison():
    assert parse_version("v1.2.3") == (1, 2, 3)
    assert parse_version("1.2") == (1, 2, 0)
    assert parse_version("nonsense") is None
    assert is_newer("v1.10.0", "1.9.9")
    assert not is_newer("1.0.0", "1.0.0")
    assert not is_newer("0.9", "1.0.0")
    assert not is_newer("garbage", "1.0.0")


def test_version_files_in_sync():
    import tomllib
    from pathlib import Path

    from version import __version__
    root = Path(__file__).resolve().parent.parent
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == __version__


def test_parse_release_filters_drafts_and_prereleases():
    rel = parse_release(_release_json())
    assert rel.version == "1.2.0" and core.WIN_SETUP in rel.assets
    assert parse_release(_release_json(draft=True)) is None
    assert parse_release(_release_json(prerelease=True)) is None
    assert parse_release(_release_json(tag="weird")) is None
    assert parse_release([]) is None


def test_parse_sums():
    h = "a" * 64
    out = parse_sums(f"{h}  Suviy-Setup.exe\n{h.upper()} *file two.zip\nbad line\n")
    assert out == {"Suviy-Setup.exe": h, "file two.zip": h}


def test_asset_for_kinds():
    assert core.asset_for("windows-installed") == core.WIN_SETUP
    assert core.asset_for("appimage") == core.LINUX_APPIMAGE
    assert core.asset_for("source") is None
    assert core.asset_for("windows-portable") is None


def test_install_kind_source():
    assert core.install_kind() == "source"      # тести запускаються не із збірки


def test_should_check_respects_toggle_and_interval(qapp):
    from modules.common.settings import app_settings
    s = app_settings()
    s.remove(core.KEY_ENABLED)
    s.remove(core.KEY_LAST_CHECK)
    assert core.should_check(s, now=1_000_000)            # за замовчуванням увімкнено
    core.mark_checked(s, now=1_000_000)
    assert not core.should_check(s, now=1_000_000 + 600)          # щойно перевіряли
    assert core.should_check(s, now=1_000_000 + core.CHECK_INTERVAL_SEC + 1)
    assert core.CHECK_INTERVAL_SEC <= 3600                        # регресія: колись було 20 год
    s.setValue(core.KEY_ENABLED, False)
    assert not core.should_check(s, now=9_999_999_999)
    s.remove(core.KEY_ENABLED)
    s.remove(core.KEY_LAST_CHECK)


def test_fetch_latest_handles_404_and_errors(monkeypatch):
    import urllib.error

    def make(code):
        def fake(url, timeout):
            raise urllib.error.HTTPError(url, code, "x", {}, None)
        return fake
    monkeypatch.setattr(core, "_request", make(404))
    assert core.fetch_latest() is None
    monkeypatch.setattr(core, "_request", make(500))
    with pytest.raises(UpdateError):
        core.fetch_latest()

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(core, "_request",
                        lambda url, timeout: Resp(json.dumps(_release_json()).encode()))
    assert core.fetch_latest().version == "1.2.0"


class _FakeResp(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _serve(monkeypatch, files):
    def fake(url, timeout):
        for name, data in files.items():
            if url.endswith("/" + name):
                return _FakeResp(data)
        raise OSError("404")
    monkeypatch.setattr(core, "_request", fake)


def test_download_verified_ok_and_tampered(monkeypatch, tmp_path):
    payload = b"installer-bytes" * 1000
    good = hashlib.sha256(payload).hexdigest()
    rel = parse_release(_release_json())
    dest = str(tmp_path / "Setup.exe")

    _serve(monkeypatch, {core.WIN_SETUP: payload,
                         core.SUMS_NAME: f"{good}  {core.WIN_SETUP}\n".encode()})
    seen = []
    core.download_verified(rel, core.WIN_SETUP, dest, progress=lambda d, t: seen.append((d, t)))
    assert open(dest, "rb").read() == payload and seen and seen[-1][0] == len(payload)

    _serve(monkeypatch, {core.WIN_SETUP: payload + b"x",
                         core.SUMS_NAME: f"{good}  {core.WIN_SETUP}\n".encode()})
    with pytest.raises(UpdateError, match="Контрольна сума"):
        core.download_verified(rel, core.WIN_SETUP, dest)
    assert not (tmp_path / "Setup.exe").exists()          # підмінений файл видалено


def test_download_refuses_foreign_host_and_missing_sums(monkeypatch, tmp_path):
    with pytest.raises(UpdateError, match="не належить"):
        core.download("https://evil.example/Setup.exe", str(tmp_path / "x"))
    rel = ReleaseInfo("1.2.0", "v1.2.0", "", "u",
                      {core.WIN_SETUP: (core.DOWNLOAD_PREFIX + "v1.2.0/" + core.WIN_SETUP, 1)})
    with pytest.raises(UpdateError, match="SHA256SUMS"):
        core.download_verified(rel, core.WIN_SETUP, str(tmp_path / "x"))


def test_download_can_be_cancelled(monkeypatch, tmp_path):
    _serve(monkeypatch, {"f.bin": b"z" * 5_000_000})
    ev = threading.Event()
    ev.set()
    with pytest.raises(UpdateError, match="Скасовано"):
        core.download(core.DOWNLOAD_PREFIX + "v1/f.bin", str(tmp_path / "f.bin"), cancel=ev)
    assert not list(tmp_path.iterdir())                    # .part прибрано


def test_apply_appimage_replaces_file(monkeypatch, tmp_path):
    target = tmp_path / "Suviy.AppImage"
    target.write_bytes(b"old")
    new = tmp_path / "new.part"
    new.write_bytes(b"new")
    started = []
    monkeypatch.setattr(core.subprocess, "Popen", lambda *a, **k: started.append(a[0]))
    core.apply_appimage(str(new), str(target))
    assert target.read_bytes() == b"new" and target.stat().st_mode & 0o111
    assert started == [[str(target)]]


def test_banner_and_settings_flow(qapp, monkeypatch):
    """Знайдена нова версія -> банер; 'Пропустити' ховає її до наступної версії."""
    import hub_window
    from modules.common.settings import app_settings
    s = app_settings()
    s.remove(core.KEY_SKIPPED)
    w = hub_window.MainHubWindow()
    w.show()
    assert not w.update_banner.isVisible()
    rel = parse_release(_release_json(tag="v9.0.0"))
    monkeypatch.setattr(core, "fetch_latest", lambda timeout=8: rel)
    w.updater._on_result(rel, "", True)
    assert w.update_banner.isVisible() and "9.0.0" in w.update_banner.label.text()
    assert "9.0.0" in w.settings_page.update_status.text()
    w.update_banner.btn_skip.click()
    assert not w.update_banner.isVisible()
    assert s.value(core.KEY_SKIPPED) == "9.0.0"
    w.updater._on_result(rel, "", False)                 # тиха перевірка: версію пропущено
    assert not w.update_banner.isVisible()
    w.updater._on_result(rel, "", True)                  # ручна перевірка показує знову
    assert w.update_banner.isVisible()
    w.updater._on_result(None, "", True)                 # релізів немає -> "остання версія"
    assert "остання" in w.settings_page.update_status.text()
    s.remove(core.KEY_SKIPPED)
    w.close()


def test_settings_toggle_persists(qapp):
    from modules.common.settings import app_settings
    from settings_page import SettingsPage
    page = SettingsPage()
    app_settings().remove(core.KEY_ENABLED)
    page.refresh()
    assert page.chk_updates.isChecked()                  # за замовчуванням увімкнено
    page.chk_updates.setChecked(False)
    assert not core.should_check(app_settings(), now=9e12)
    app_settings().remove(core.KEY_ENABLED)

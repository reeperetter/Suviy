"""Перевірка та встановлення оновлень (без Qt - легко тестується).

Принципи:
- Програма НІКОЛИ не оновлюється без згоди користувача.
- Єдиний мережевий запит для перевірки - GET до GitHub Releases API
  (у запиті лише User-Agent з версією програми; жодних ідентифікаторів).
- Завантажене перевіряється за SHA-256 з файлу SHA256SUMS.txt того ж релізу;
  завантаження дозволене лише з github.com/<репозиторій>/releases/download/.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field

from modules.common import net
from version import RELEASES_URL, REPO, __version__  # noqa: F401 (RELEASES_URL використовує ui)

API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"

# Стабільні імена файлів релізу (на них же ведуть посилання в README).
WIN_SETUP = "Suviy-Setup.exe"
WIN_PORTABLE = "Suviy-windows-portable.zip"
LINUX_APPIMAGE = "Suviy-x86_64.AppImage"
LINUX_PORTABLE = "Suviy-linux-portable.zip"
SUMS_NAME = "SHA256SUMS.txt"

CHECK_INTERVAL_SEC = 3600               # тиха перевірка при запуску - не частіше, ніж раз на годину
KEY_ENABLED = "updates/check_on_start"
KEY_LAST_CHECK = "updates/last_check"
KEY_SKIPPED = "updates/skipped_version"


class UpdateError(Exception):
    """Зрозуміла користувачу помилка оновлення."""


@dataclass
class ReleaseInfo:
    version: str
    tag: str
    notes: str
    page_url: str
    assets: dict = field(default_factory=dict)   # name -> (url, size)


# ----------------------------------------------------------- версії --
def parse_version(text):
    """'v1.2.3' / '1.2' -> (1, 2, 3). Для нерозпізнаного повертає None."""
    m = re.match(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[.-].*)?$", str(text or "").strip())
    if not m:
        return None
    return tuple(int(x or 0) for x in m.groups())


def is_newer(remote, local=None):
    r, l_ = parse_version(remote), parse_version(local or __version__)
    return bool(r and l_ and r > l_)


# ----------------------------------------------------- спосіб установки --
def install_kind():
    """Як встановлено програму: від цього залежить, як її оновлювати.

    'windows-installed' - через Setup.exe (поруч unins000.exe) -> тихий інсталятор
    'windows-portable'  - розпакований zip -> відкриваємо сторінку завантаження
    'appimage'          - AppImage -> заміна файлу на місці
    'linux-portable'    - zip/тека на Linux -> сторінка завантаження
    'source'            - запуск з вихідного коду -> лише повідомлення
    """
    if not getattr(sys, "frozen", False):
        return "source"
    if sys.platform == "win32":
        exe_dir = os.path.dirname(sys.executable)
        installed = any(n.lower().startswith("unins") and n.lower().endswith(".exe")
                        for n in _listdir(exe_dir))
        return "windows-installed" if installed else "windows-portable"
    if os.environ.get("APPIMAGE"):
        return "appimage"
    return "linux-portable"


def _listdir(path):
    try:
        return os.listdir(path)
    except OSError:
        return []


def asset_for(kind):
    return {"windows-installed": WIN_SETUP, "appimage": LINUX_APPIMAGE}.get(kind)


# ------------------------------------------------------------ запит --
def parse_release(data):
    """JSON відповіді GitHub -> ReleaseInfo (або None, якщо чернетка/pre-release)."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag = str(data.get("tag_name") or "")
    if not parse_version(tag):
        return None
    assets = {}
    for a in data.get("assets") or []:
        name, url = a.get("name"), a.get("browser_download_url")
        if name and url:
            assets[name] = (url, int(a.get("size") or 0))
    return ReleaseInfo(
        version=".".join(str(x) for x in parse_version(tag)),
        tag=tag,
        notes=str(data.get("body") or ""),
        page_url=str(data.get("html_url") or f"https://github.com/{REPO}/releases"),
        assets=assets,
    )


def _request(url, timeout):
    req = urllib.request.Request(url, headers={
        "User-Agent": f"Suviy/{__version__}",
        "Accept": "application/vnd.github+json",
    })
    return net.urlopen(req, timeout=timeout)


def fetch_latest(timeout=8):
    """Останній стабільний реліз або None (релізів ще немає)."""
    import urllib.error
    try:
        with _request(API_LATEST, timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise UpdateError(f"GitHub відповів помилкою {e.code}") from e
    except Exception as e:
        raise UpdateError(f"Не вдалося звʼязатися з GitHub: {e}") from e
    return parse_release(data)


def should_check(settings, now=None):
    """Чи час для тихої перевірки при запуску (увімкнено і минула доба)."""
    enabled = str(settings.value(KEY_ENABLED, True)).lower() not in ("false", "0")
    if not enabled:
        return False
    try:
        last = float(settings.value(KEY_LAST_CHECK, 0) or 0)
    except (TypeError, ValueError):
        last = 0
    return ((now if now is not None else time.time()) - last) >= CHECK_INTERVAL_SEC


def mark_checked(settings, now=None):
    settings.setValue(KEY_LAST_CHECK, now if now is not None else time.time())


# ----------------------------------------------------- завантаження --
def parse_sums(text):
    """SHA256SUMS.txt ('<hash>  <name>' або '<hash> *<name>') -> {name: hash}."""
    out = {}
    for line in str(text).splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m:
            out[m.group(2)] = m.group(1).lower()
    return out


def _check_url(url):
    if not url.startswith(DOWNLOAD_PREFIX):
        raise UpdateError("Адреса завантаження не належить репозиторію програми - зупинено.")


def download(url, dest, progress=None, cancel=None, timeout=30):
    """Завантажує url у dest; повертає sha256 (hex). cancel - threading.Event."""
    _check_url(url)
    h = hashlib.sha256()
    tmp = dest + ".part"
    try:
        with _request(url, timeout) as resp, open(tmp, "wb") as f:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if cancel is not None and cancel.is_set():
                    raise UpdateError("Скасовано")
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        os.replace(tmp, dest)
    except UpdateError:
        _silent_remove(tmp)
        raise
    except Exception as e:
        _silent_remove(tmp)
        raise UpdateError(f"Помилка завантаження: {e}") from e
    return h.hexdigest()


def _silent_remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def fetch_expected_hash(release, name, timeout=15):
    """SHA-256 файлу name зі SHA256SUMS.txt релізу; без нього оновлення не ставимо."""
    if SUMS_NAME not in release.assets:
        raise UpdateError("У релізі немає файлу SHA256SUMS.txt - оновлення не можна перевірити.")
    url = release.assets[SUMS_NAME][0]
    _check_url(url)
    try:
        with _request(url, timeout) as resp:
            sums = parse_sums(resp.read().decode("utf-8", "replace"))
    except Exception as e:
        raise UpdateError(f"Не вдалося отримати контрольні суми: {e}") from e
    if name not in sums:
        raise UpdateError(f"Для {name} немає контрольної суми.")
    return sums[name]


def download_verified(release, name, dest, progress=None, cancel=None):
    """Завантажує asset релізу й звіряє його SHA-256. Повертає dest."""
    if name not in release.assets:
        raise UpdateError(f"У релізі немає файлу {name}.")
    expected = fetch_expected_hash(release, name)
    actual = download(release.assets[name][0], dest, progress, cancel)
    if actual != expected:
        _silent_remove(dest)
        raise UpdateError("Контрольна сума не збігається - файл пошкоджено або підмінено. "
                          "Оновлення скасовано.")
    return dest


# --------------------------------------------------------- установка --
def apply_windows_installer(setup_path):
    """Запускає інсталятор у тихому режимі (програма має одразу завершитись)."""
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        [setup_path, "/SILENT", "/SUPPRESSMSGBOXES", "/NOCANCEL", "/CLOSEAPPLICATIONS"],
        creationflags=flags, close_fds=True)


def appimage_target():
    path = os.environ.get("APPIMAGE")
    if not path or not os.path.isfile(path):
        raise UpdateError("Не вдалося визначити файл AppImage.")
    if not os.access(os.path.dirname(path) or ".", os.W_OK):
        raise UpdateError("Немає прав запису в теку з AppImage.")
    return path


def apply_appimage(new_file, target):
    """Атомарно підміняє AppImage новим файлом і запускає його."""
    os.chmod(new_file, 0o755)
    os.replace(new_file, target)
    subprocess.Popen([target], close_fds=True, start_new_session=True)

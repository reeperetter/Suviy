"""Клієнт eSCL (AirScan) - сканування на МФП/сканерах без драйверів.

eSCL - відкритий протокол Mopria/AirPrint: сканер сам віддає свої
можливості по HTTP і сам вмикається за командою. Підтримується більшістю
мережевих МФП останніх років (HP, Canon, Epson, Brother, Xerox, Ricoh...).
Працює однаково на Windows і Linux, без WIA/TWAIN/SANE.

  discover()                      - пошук сканерів у мережі (mDNS/Bonjour)
  scanner_from_address("ip")      - додати вручну за адресою
  scanner.capabilities()          - джерела (скло/АДП), роздільності, кольори
  scan(scanner, settings, ...)    - сканування -> список (bytes, mime)

Усе мережеве - у стандартному urllib; для пошуку потрібен пакет zeroconf.
"""
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from modules.common.crashlog import logger

SERVICE_TYPES = ("_uscan._tcp.local.", "_uscans._tcp.local.")
ESCL_NS = "http://schemas.hp.com/imaging/escl/2011/05/03"
PWG_NS = "http://www.pwg.org/schemas/2010/12/sm"

SOURCE_PLATEN = "Platen"        # скло
SOURCE_FEEDER = "Feeder"        # АДП, одностороннє
SOURCE_DUPLEX = "FeederDuplex"  # АДП, двостороннє (внутрішнє позначення)

SOURCE_TITLES = {
    SOURCE_PLATEN: "Скло планшета",
    SOURCE_FEEDER: "Автоподавач (АДП), одностороннє",
    SOURCE_DUPLEX: "Автоподавач (АДП), двостороннє",
}
COLOR_TITLES = {
    "RGB24": "Кольоровий",
    "Grayscale8": "Відтінки сірого",
    "BlackAndWhite1": "Чорно-білий",
}
# Розміри аркушів у 1/300 дюйма (одиниці eSCL).
PAPER_SIZES = {
    "A4": (2481, 3507), "A5": (1748, 2480), "A6": (1240, 1748),
    "Letter": (2550, 3300), "Legal": (2550, 4200),
}
STANDARD_DPI = (75, 100, 150, 200, 300, 400, 600, 1200)


class ScanError(RuntimeError):
    pass


# ------------------------------------------------------------ дані --
@dataclass
class SourceCaps:
    max_width: int = 2550
    max_height: int = 3507
    min_width: int = 0
    min_height: int = 0
    resolutions: list = field(default_factory=list)
    color_modes: list = field(default_factory=list)
    formats: list = field(default_factory=list)


@dataclass
class Capabilities:
    make_model: str = ""
    sources: dict = field(default_factory=dict)  # SOURCE_* -> SourceCaps


@dataclass
class Scanner:
    name: str
    base_url: str   # напр. http://192.168.1.5:80/eSCL (без / в кінці)

    def capabilities(self, timeout=15):
        return parse_capabilities(_http("GET", self.base_url + "/ScannerCapabilities",
                                        timeout=timeout)[1])


@dataclass
class ScanSettings:
    source: str = SOURCE_PLATEN
    color_mode: str = "RGB24"
    dpi: int = 300
    paper: str = "A4"            # ключ PAPER_SIZES або "max"
    document_format: str = "image/jpeg"


# ------------------------------------------------------------ HTTP --
_CTX = ssl.create_default_context()
_CTX.check_hostname = False          # МФП мають самопідписані сертифікати,
_CTX.verify_mode = ssl.CERT_NONE     # а звертаємось ми лише до мережі користувача


def _http(method, url, data=None, headers=None, timeout=30):
    """-> (status, body, headers). 4xx/5xx теж повертаються, не кидаються."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read() if e.fp else b"", e.headers
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as e:
        raise ScanError(f"Немає зв'язку зі сканером ({url}): {e}") from e


# ------------------------------------------------------- можливості --
def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _texts(elem, name):
    return [(e.text or "").strip() for e in elem.iter() if _local(e.tag) == name and (e.text or "").strip()]


def _child(elem, name):
    for e in elem.iter():
        if _local(e.tag) == name:
            return e
    return None


def _int(elem, name, default):
    vals = _texts(elem, name) if elem is not None else []
    try:
        return int(vals[0]) if vals else default
    except ValueError:
        return default


def _parse_source(caps_elem):
    sc = SourceCaps(
        max_width=_int(caps_elem, "MaxWidth", 2550),
        max_height=_int(caps_elem, "MaxHeight", 3507),
        min_width=_int(caps_elem, "MinWidth", 0),
        min_height=_int(caps_elem, "MinHeight", 0))
    sc.color_modes = list(dict.fromkeys(_texts(caps_elem, "ColorMode")))
    discrete = [int(x) for x in _texts(caps_elem, "XResolution") if x.isdigit()]
    rng = _child(caps_elem, "ResolutionRange")
    if rng is not None:
        lo = _int(_child(rng, "XResolution"), "Min", 75)
        hi = _int(_child(rng, "XResolution"), "Max", 600)
        discrete = [d for d in STANDARD_DPI if lo <= d <= hi] or discrete
        discrete = [d for d in discrete if lo <= d <= hi] or discrete
    sc.resolutions = sorted(set(discrete))
    sc.formats = list(dict.fromkeys(
        _texts(caps_elem, "DocumentFormat") + _texts(caps_elem, "DocumentFormatExt")))
    return sc


def parse_capabilities(xml_bytes):
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise ScanError(f"Сканер повернув некоректні можливості: {e}") from e
    caps = Capabilities(make_model=(_texts(root, "MakeAndModel") or [""])[0])
    for e in root:
        n = _local(e.tag)
        if n == "Platen":
            caps.sources[SOURCE_PLATEN] = _parse_source(e)
        elif n == "Adf":
            for sub in e:
                sn = _local(sub.tag)
                if sn == "AdfSimplexInputCaps":
                    caps.sources[SOURCE_FEEDER] = _parse_source(sub)
                elif sn == "AdfDuplexInputCaps":
                    caps.sources[SOURCE_DUPLEX] = _parse_source(sub)
    if not caps.sources:
        raise ScanError("Сканер не повідомив жодного джерела (скло чи АДП).")
    return caps


# ------------------------------------------------------ налаштування --
def region_for(settings, source_caps):
    """Ширина/висота області сканування в 1/300 дюйма, обмежені можливостями."""
    if settings.paper in PAPER_SIZES:
        w, h = PAPER_SIZES[settings.paper]
    else:
        w, h = source_caps.max_width, source_caps.max_height
    w, h = min(w, source_caps.max_width), min(h, source_caps.max_height)
    return max(w, source_caps.min_width), max(h, source_caps.min_height)


def build_settings_xml(settings, source_caps):
    w, h = region_for(settings, source_caps)
    feeder = settings.source in (SOURCE_FEEDER, SOURCE_DUPLEX)
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<scan:ScanSettings xmlns:pwg="{PWG_NS}" xmlns:scan="{ESCL_NS}">',
        "<pwg:Version>2.1</pwg:Version>",
        "<pwg:ScanRegions><pwg:ScanRegion>"
        "<pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits>"
        f"<pwg:XOffset>0</pwg:XOffset><pwg:YOffset>0</pwg:YOffset>"
        f"<pwg:Width>{w}</pwg:Width><pwg:Height>{h}</pwg:Height>"
        "</pwg:ScanRegion></pwg:ScanRegions>",
        f"<pwg:InputSource>{'Feeder' if feeder else 'Platen'}</pwg:InputSource>",
        f"<scan:ColorMode>{settings.color_mode}</scan:ColorMode>",
        f"<scan:XResolution>{settings.dpi}</scan:XResolution>",
        f"<scan:YResolution>{settings.dpi}</scan:YResolution>",
        f"<pwg:DocumentFormat>{settings.document_format}</pwg:DocumentFormat>",
    ]
    if feeder:
        parts.append(f"<scan:Duplex>{'true' if settings.source == SOURCE_DUPLEX else 'false'}</scan:Duplex>")
    parts.append("</scan:ScanSettings>")
    return "".join(parts)


def choose_format(source_caps, color_mode):
    """Формат файлу від сканера: JPEG для кольору/сірого, PNG для ч/б (JPEG
    для 1-бітних зображень поганий); PDF - лише якщо нічого іншого немає."""
    fmts = source_caps.formats or ["image/jpeg"]
    order = (["image/png", "image/jpeg"] if color_mode == "BlackAndWhite1"
             else ["image/jpeg", "image/png"]) + ["application/pdf"]
    for f in order:
        if f in fmts:
            return f
    return fmts[0]


# --------------------------------------------------------- адреси --
def normalize_address(text):
    """'192.168.1.5' / 'printer.local:8080' / 'https://ip/eSCL' -> base_url."""
    text = text.strip()
    if not text:
        raise ScanError("Порожня адреса.")
    if "://" not in text:
        text = "http://" + text
    u = urllib.parse.urlparse(text)
    if not u.hostname:
        raise ScanError(f"Некоректна адреса: {text}")
    path = u.path.rstrip("/") or "/eSCL"
    netloc = u.netloc
    return f"{u.scheme}://{netloc}{path}"


def scanner_from_address(text, timeout=10):
    """Додати сканер вручну; перевіряє, що він відповідає за eSCL."""
    base = normalize_address(text)
    status, body, _ = _http("GET", base + "/ScannerCapabilities", timeout=timeout)
    if status != 200:
        raise ScanError(f"Сканер за адресою {base} не підтримує eSCL (HTTP {status}).")
    caps = parse_capabilities(body)
    return Scanner(caps.make_model or urllib.parse.urlparse(base).hostname, base)


# ------------------------------------------------------------ пошук --
def discover(timeout=4.0, cancel_event=None):
    """Шукає сканери в локальній мережі через mDNS. -> [Scanner]."""
    try:
        from zeroconf import ServiceBrowser, Zeroconf
    except ImportError as e:
        raise ScanError("Не встановлено пакет zeroconf (потрібен для пошуку сканерів).") from e
    found = {}
    lock = threading.Lock()
    zc = Zeroconf()

    class Listener:
        def add_service(self, zc_, type_, name):
            try:
                info = zc_.get_service_info(type_, name, timeout=2000)
                if info is None:
                    return
                addrs = [a for a in info.parsed_addresses() if ":" not in a]  # IPv4
                if not addrs:
                    return
                props = {k.decode(): (v or b"").decode(errors="replace")
                         for k, v in (info.properties or {}).items()}
                root = (props.get("rs") or "eSCL").strip("/")
                scheme = "https" if "uscans" in type_ else "http"
                title = props.get("ty") or name.split("._")[0]
                with lock:
                    found[name] = Scanner(
                        title, f"{scheme}://{addrs[0]}:{info.port}/{root}")
            except Exception:
                logger.exception("mDNS: помилка обробки %s", name)

        def update_service(self, *a):
            pass

        def remove_service(self, *a):
            pass

    try:
        browser = ServiceBrowser(zc, list(SERVICE_TYPES), Listener())
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cancel_event is not None and cancel_event.is_set():
                break
            time.sleep(0.1)
        browser.cancel()
    finally:
        zc.close()
    # Один фізичний пристрій може рекламувати і http, і https - лишаємо унікальні.
    unique = {}
    for s in found.values():
        host = urllib.parse.urlparse(s.base_url).hostname
        if host not in unique or s.base_url.startswith("https"):
            unique[host] = s
    return sorted(unique.values(), key=lambda s: s.name.lower())


# ----------------------------------------------------------- скан --
def scan(scanner, settings, source_caps, cancel_event=None, on_page=None,
         page_timeout=180):
    """Виконує завдання сканування. Для скла - одна сторінка, для АДП - усі
    аркуші. on_page(bytes, mime, n) викликається після кожної сторінки.
    -> [(bytes, mime), ...]"""
    xml = build_settings_xml(settings, source_caps).encode("utf-8")
    logger.info("eSCL: POST %s/ScanJobs %s", scanner.base_url, settings)
    status, body, headers = _http(
        "POST", scanner.base_url + "/ScanJobs", data=xml,
        headers={"Content-Type": "text/xml"})
    if status == 503:
        raise ScanError("Сканер зайнятий або не готовий (HTTP 503). Спробуйте за хвилину.")
    if status == 409:
        raise ScanError("Сканер у стані помилки: перевірте кришку, папір в АДП чи завислий аркуш (HTTP 409).")
    if status not in (200, 201):
        raise ScanError(f"Сканер відхилив завдання (HTTP {status}): {body[:200]!r}")
    location = headers.get("Location")
    if not location:
        raise ScanError("Сканер не повернув адресу завдання (немає заголовка Location).")
    job_url = urllib.parse.urljoin(scanner.base_url + "/", location).rstrip("/")

    pages = []
    flatbed = settings.source == SOURCE_PLATEN
    busy_retries = 0
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                break
            status, body, headers = _http("GET", job_url + "/NextDocument", timeout=page_timeout)
            if status == 200:
                mime = (headers.get("Content-Type") or settings.document_format).split(";")[0].strip()
                pages.append((body, mime))
                busy_retries = 0
                logger.info("eSCL: отримано сторінку %d (%d байт, %s)", len(pages), len(body), mime)
                if on_page:
                    on_page(body, mime, len(pages))
                if flatbed:
                    break
            elif status == 404:
                break  # аркушів більше немає
            elif status == 503 and busy_retries < 30:
                busy_retries += 1
                time.sleep(1.0)  # сканер ще прогрівається / тягне аркуш
            elif status == 409 and pages:
                break  # АДП порожній після останнього аркуша
            else:
                raise ScanError(f"Помилка отримання сторінки (HTTP {status}).")
    finally:
        try:
            _http("DELETE", job_url, timeout=5)
        except ScanError:
            pass
    if not pages and not (cancel_event is not None and cancel_event.is_set()):
        raise ScanError("Сканер не віддав жодної сторінки. Перевірте, чи покладено документ.")
    return pages



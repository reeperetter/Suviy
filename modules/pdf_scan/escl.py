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
import http.client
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
        hi = _int(_child(rng, "XResolution"), "Max", 1200)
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
# Порти, на яких МФП віддають eSCL: 80/443 (більшість), 8080/8443 і нестандартні
# (9095, 8000) - деякі виробники, зокрема Kyocera, не використовують 80.
PROBE_PORTS = (80, 443, 8080, 8443, 9095, 8000)
ESCL_PATH = "/eSCL"
MAX_RANGE_HOSTS = 4096
# mDNS: прямі оголошення сканерів + принтерні сервіси (за ними шукаємо eSCL на тих самих IP).
HINT_SERVICE_TYPES = ("_ipp._tcp.local.", "_ipps._tcp.local.", "_printer._tcp.local.")


class DiscoveryResult(list):
    """Список знайдених сканерів + текстовий звіт про те, як шукали."""
    report = ""


def expand_targets(text):
    """'192.168.1.5' | '192.168.1.0/24' | '192.168.1.10-50' | '10.0.0.1-10.0.0.20' -> [ip, ...]."""
    import ipaddress
    text = text.strip()
    try:
        if "/" in text:
            net = ipaddress.ip_network(text, strict=False)
            _check_count(net.num_addresses)
            hosts = [str(h) for h in net.hosts()]
        elif "-" in text:
            left, right = (x.strip() for x in text.split("-", 1))
            start = ipaddress.ip_address(left)
            if "." not in right:                       # 192.168.1.10-50
                right = ".".join(left.split(".")[:3] + [right])
            end = ipaddress.ip_address(right)
            if end < start:
                start, end = end, start
            _check_count(int(end) - int(start) + 1)
            hosts = [str(ipaddress.ip_address(i)) for i in range(int(start), int(end) + 1)]
        else:
            return [str(ipaddress.ip_address(text))]
    except ValueError as e:
        raise ScanError(f"Некоректна адреса чи діапазон: {text} ({e})") from e
    return hosts


def _check_count(n):
    if n > MAX_RANGE_HOSTS:
        raise ScanError(f"Забагато адрес ({n}); максимум {MAX_RANGE_HOSTS}.")


def is_range(text):
    """Чи це діапазон/мережа ('10.0.0.0/24', '10.0.0.1-50'), а не одна адреса."""
    import re
    return bool(re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2}|-\d{1,3}(?:\.\d{1,3}){0,3})",
                             text.strip()))


def local_subnets(max_hosts=1024):
    """IPv4-підмережі локальних інтерфейсів (приватні, без loopback/link-local)."""
    import ipaddress
    nets = []
    try:
        import ifaddr
        pairs = [(ip.ip, ip.network_prefix) for ad in ifaddr.get_adapters()
                 for ip in ad.ips if ip.is_IPv4]
    except Exception:
        try:
            pairs = [(socket.gethostbyname(socket.gethostname()), 24)]
        except OSError:
            pairs = []
    for addr, prefix in pairs:
        try:
            net = ipaddress.ip_network(f"{addr}/{prefix}", strict=False)
            if not (net.is_private and not net.is_loopback and not net.is_link_local):
                continue
            if net.num_addresses > max_hosts:            # напр. /16 -> лише /24 навколо нас
                net = ipaddress.ip_network(f"{addr}/24", strict=False)
        except ValueError:
            continue
        if net not in nets:
            nets.append(net)
    return nets


def _port_open(ip, port, timeout):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


# Хости, що не віддали eSCL (для звіту): ip -> [відкриті порти].
_MISSES = {}
# Що відповів хост без eSCL (код, Server, заголовок сторінки) - щоб розпізнати модель за журналом.
_MISS_INFO = {}
# Хости, де /eSCL відповів 401/403 (потрібен пароль або доступ заборонено): ip -> код.
_DENIED = {}


def probe_host(ip, ports=PROBE_PORTS, connect_timeout=0.6, http_timeout=4.0):
    """Перевіряє, чи відповідає ip за eSCL на типових портах -> Scanner | None."""
    # Порти перевіряємо паралельно: закритий порт не гальмує пошук (6 портів - не 6x0.6 с).
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(ports)) as pool:
        opened = list(pool.map(lambda p: _port_open(ip, p, connect_timeout), ports))
    tried = []
    for port, is_open in zip(ports, opened):
        if not is_open:
            continue
        for scheme in (("https", "http") if port in (443, 8443) else ("http", "https")):
            base = f"{scheme}://{ip}:{port}{ESCL_PATH}"
            try:
                status, body, _ = _http("GET", base + "/ScannerCapabilities", timeout=http_timeout)
                if status == 200 and b"ScannerCapabilities" in body:
                    caps = parse_capabilities(body)
                    return Scanner(caps.make_model or ip, base)
                tried.append((scheme, port, status))
                if status in (401, 403):
                    _DENIED[ip] = status
            except ScanError:
                continue
            except (http.client.HTTPException, OSError, ValueError) as e:
                logger.debug("eSCL probe %s: %s", base, e)     # звичайно: не той протокол/порт
                continue
            except Exception:
                logger.exception("eSCL probe %s", base)
                continue
    _MISSES[ip] = [p for p, o in zip(ports, opened) if o]
    if tried:
        _MISS_INFO[ip] = _describe_host(ip, tried, http_timeout)
    return None


def _describe_host(ip, tried, timeout):
    """'https:443 /eSCL→404; Server=…; «Назва сторінки»' для журналу."""
    import re
    parts = [f"{s}:{p} /eSCL→{st}" for s, p, st in tried[:3]]
    scheme, port, _ = tried[0]
    try:
        status, body, headers = _http("GET", f"{scheme}://{ip}:{port}/", timeout=min(timeout, 3))
        server = headers.get("Server") if headers else None
        m = re.search(rb"<title[^>]*>(.*?)</title>", body[:20000], re.I | re.S)
        title = m.group(1).decode("utf-8", "replace").strip()[:60] if m else ""
        parts.append(f"/→{status}" + (f", Server={server}" if server else "")
                     + (f", «{title}»" if title else ""))
    except Exception as e:
        logger.debug("describe %s: %s", ip, e)
    return "; ".join(parts)


def probe_hosts(hosts, cancel_event=None, progress=None, workers=64):
    """Паралельно перевіряє список IP на eSCL -> [Scanner]."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    out, done = [], 0
    hosts = list(dict.fromkeys(hosts))
    if not hosts:
        return out
    with ThreadPoolExecutor(max_workers=min(workers, len(hosts))) as pool:
        futs = {pool.submit(probe_host, h): h for h in hosts}
        for f in as_completed(futs):
            done += 1
            if cancel_event is not None and cancel_event.is_set():
                for g in futs:
                    g.cancel()
                break
            try:
                sc = f.result()
            except Exception:
                sc = None
            if sc:
                out.append(sc)
            if progress and done % 32 == 0:
                progress(f"Перевірено адрес: {done}/{len(hosts)}, знайдено: {len(out)}")
    return out


# Підсумок останнього mDNS-пошуку для звіту (оголошено / не відповіли на запит).
_MDNS_STATS = {"announced": 0, "failed": []}


def _discover_mdns(timeout, cancel_event, found, hint_hosts, lock):
    """mDNS: сканери (_uscan) + підказки (IP принтерів). Розпізнавання - паралельно."""
    from concurrent.futures import ThreadPoolExecutor
    from zeroconf import ServiceBrowser, Zeroconf
    zc = Zeroconf()
    pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="mdns-resolve")
    futures = []
    seen = set()

    def resolve(type_, name):
        # Повільні МФП відповідають по 1-3 с, тому кілька спроб; обробник
        # браузера при цьому не блокується (раніше ресурс "їли" перші пристрої).
        info = None
        for _ in range(2):
            info = zc.get_service_info(type_, name, timeout=3000)
            if info is not None:
                break
        if info is None:
            logger.info("mDNS: %s не відповів на запит", name)
            if type_ in SERVICE_TYPES:
                with lock:
                    _MDNS_STATS["failed"].append(name.split("._")[0])
            return
        addrs = [a for a in info.parsed_addresses() if ":" not in a]      # IPv4
        if not addrs:
            return
        if type_ in HINT_SERVICE_TYPES:
            with lock:
                hint_hosts.update(addrs)
            return
        props = {k.decode(errors="replace"): (v or b"").decode(errors="replace")
                 for k, v in (info.properties or {}).items()}
        root = (props.get("rs") or "eSCL").strip("/")
        scheme = "https" if "uscans" in type_ else "http"
        title = props.get("ty") or name.split("._")[0]
        key = f"{addrs[0]}:{info.port}"       # не за назвою: однакові МФП можуть мати однакову назву
        with lock:
            found[key] = Scanner(title, f"{scheme}://{addrs[0]}:{info.port}/{root}")

    class Listener:
        def add_service(self, zc_, type_, name):
            if (type_, name) not in seen:
                seen.add((type_, name))
                if type_ in SERVICE_TYPES:
                    with lock:
                        _MDNS_STATS["announced"] += 1
                futures.append(pool.submit(resolve, type_, name))

        def update_service(self, zc_, type_, name):
            self.add_service(zc_, type_, name)

        def remove_service(self, *a):
            pass

    try:
        browser = ServiceBrowser(zc, list(SERVICE_TYPES + HINT_SERVICE_TYPES), Listener())
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cancel_event is not None and cancel_event.is_set():
                break
            time.sleep(0.1)
        # Дочекатись тих, що вже розпізнаються (ще до 4 с).
        grace = time.monotonic() + 4.0
        for f in list(futures):
            try:
                f.result(timeout=max(0.1, grace - time.monotonic()))
            except Exception:
                pass
        browser.cancel()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        zc.close()


def discover(timeout=6.0, cancel_event=None, deep=True, extra_targets=None, progress=None):
    """Шукає сканери: mDNS + (deep) активна перевірка локальних підмереж по eSCL.

    mDNS не проходить через маршрутизатори/VLAN і ненадійний у Wi-Fi, тому
    додатково кожну IP-адресу локальних підмереж перевіряємо напряму.
    extra_targets - рядки "IP", "IP/маска", "IP-IP" для інших підмереж.
    -> DiscoveryResult (список [Scanner] + .report).
    """
    found, hint_hosts, lock = {}, set(), threading.Lock()
    notes, errors = [], []
    _MDNS_STATS["announced"], _MDNS_STATS["failed"] = 0, []
    _MISSES.clear()
    _DENIED.clear()
    _MISS_INFO.clear()

    mdns_thread = None
    try:
        import zeroconf  # noqa: F401
        mdns_thread = threading.Thread(
            target=lambda: _safe(_discover_mdns, errors, timeout, cancel_event,
                                 found, hint_hosts, lock),
            daemon=True, name="scan-mdns")
        mdns_thread.start()
    except ImportError:
        notes.append("mDNS пропущено: немає пакета zeroconf")

    probed = []
    if deep or extra_targets:
        hosts = []
        subnets = local_subnets() if deep else []
        for net in subnets:
            hosts += [str(h) for h in net.hosts()]
        for t in extra_targets or []:
            hosts += expand_targets(t)
        own = {ip for ip in _own_ips()}
        hosts = [h for h in dict.fromkeys(hosts) if h not in own]
        if subnets:
            notes.append("підмережі: " + ", ".join(str(n) for n in subnets))
        probed = probe_hosts(hosts, cancel_event, progress)

    if mdns_thread:
        mdns_thread.join(timeout + 10)
        # Принтерні сервіси - це підказка: перевіряємо ці IP на eSCL, якщо ще не знайдені.
        with lock:
            known = {urllib.parse.urlparse(s.base_url).hostname for s in found.values()}
            extra = [h for h in hint_hosts if h not in known
                     and h not in {urllib.parse.urlparse(s.base_url).hostname for s in probed}]
        if extra:
            probed += probe_hosts(extra, cancel_event)

    denied = sorted(f"{ip} ({code})" for ip, code in _DENIED.items())
    if denied:
        notes.append("eSCL вимагає пароль або заборонено: " + ", ".join(denied[:5]))
    if _MISSES:
        logger.info("Хости з відкритими портами без eSCL: %s", "; ".join(
            f"{ip}:{','.join(map(str, ports))}" for ip, ports in sorted(_MISSES.items()) if ports)[:1500])
        for ip, info in sorted(_MISS_INFO.items()):
            logger.info("Хост без eSCL %s: %s", ip, info)

    # Пристрої, оголошені як принтери (IPP), але без відповіді eSCL: показуємо у звіті.
    have = {urllib.parse.urlparse(s.base_url).hostname for s in list(found.values()) + probed}
    for ip in sorted(h for h in hint_hosts if h in _MISSES and h not in have)[:5]:
        ports = _MISSES[ip]
        notes.append(f"{ip}: оголошено як принтер, але eSCL не відповідає ("
                     + (f"відкриті порти: {', '.join(map(str, ports))}" if ports
                        else "жоден із портів eSCL не відкритий") + ")")

    # Об'єднуємо: mDNS-записи мають перевагу (точні назва/порт/шлях).
    by_host = {}
    for s in probed:
        by_host[urllib.parse.urlparse(s.base_url).hostname] = s
    from_mdns = set()
    for s in found.values():
        host = urllib.parse.urlparse(s.base_url).hostname
        # mDNS точніший за перебір (назва, порт, шлях); якщо оголошено і http, і https - https.
        if host not in from_mdns or s.base_url.startswith("https"):
            by_host[host] = s
            from_mdns.add(host)
    result = DiscoveryResult(sorted(by_host.values(), key=lambda s: (s.name.lower(), s.base_url)))
    mdns_n = len({urllib.parse.urlparse(s.base_url).hostname for s in found.values()})
    mdns_txt = f"mDNS: {mdns_n}"
    if _MDNS_STATS["announced"]:
        mdns_txt += f" (оголошень {_MDNS_STATS['announced']}"
        if _MDNS_STATS["failed"]:
            mdns_txt += f", без відповіді: {', '.join(_MDNS_STATS['failed'])}"
        mdns_txt += ")"
    report = [mdns_txt, f"перевірка адрес: {len(probed)}"] + notes + errors
    result.report = "; ".join(report)
    logger.info("Пошук сканерів: %d (%s)", len(result), result.report)
    return result


def _safe(fn, errors, *args):
    try:
        fn(*args)
    except Exception as e:      # mDNS не повинен ламати пошук по підмережах
        logger.exception("mDNS")
        errors.append(f"mDNS помилка: {e}")


def _own_ips():
    try:
        import ifaddr
        return [ip.ip for ad in ifaddr.get_adapters() for ip in ad.ips if ip.is_IPv4]
    except Exception:
        return []


# ----------------------------------------------------------- скан --
def scan(scanner, settings, source_caps, cancel_event=None, on_page=None,
         page_timeout=180):
    """Виконує завдання сканування. Для скла - одна сторінка, для АДП - усі
    аркуші. on_page(bytes, mime, n) викликається після кожної сторінки.
    -> [(bytes, mime), ...]"""
    if hasattr(scanner, "scan_pages"):               # USB/WIA-сканер (modules/pdf_scan/wia.py)
        return scanner.scan_pages(settings, source_caps, cancel_event, on_page)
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



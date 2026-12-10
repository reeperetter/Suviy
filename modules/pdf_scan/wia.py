"""Сканування через WIA (Windows Image Acquisition) - для USB-сканерів і МФП.

WIA вбудована в Windows: працює з пристроями, для яких встановлено драйвер
(Windows ставить його сама для більшості моделей), права адміністратора не
потрібні. Мережеві пристрої, додані в Windows (WSD), теж видно через WIA.

Інтерфейс збігається з eSCL-сканером (escl.Scanner): ``name``, ``base_url``,
``capabilities()`` і ``scan_pages(...)``, тож віджет сканування працює з обома
однаково. COM викликається через pywin32 (пізнє зв'язування, без typelib);
кожен потік ініціалізує COM сам.

Окремі пояснення:
  * властивості WIA задаються за назвами ("Horizontal Resolution" тощо);
  * розміри області сканування - у пікселях при вибраній роздільності;
  * для автоподавача кожен Transfer повертає одну сторінку, поки WIA не
    повідомить, що папір закінчився (0x80210003).
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile

from modules.common.crashlog import logger

from . import escl

WIA_PREFIX = "wia:"

# Формати зображень WIA (GUID).
FMT_JPEG = "{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}"
FMT_PNG = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"
FMT_BMP = "{B96B3CAB-0728-11D3-9D7B-0000F81EF32E}"

DEVICE_TYPE_SCANNER = 1
# Document Handling Capabilities / Select
HANDLING_FEEDER, HANDLING_FLATBED, HANDLING_DUPLEX = 1, 2, 4
# Current Intent / Data Type
INTENT = {"RGB24": 1, "Grayscale8": 2, "BlackAndWhite1": 4}
DATA_TYPE = {"RGB24": 3, "Grayscale8": 2, "BlackAndWhite1": 0}

ERR_PAPER_EMPTY = 0x80210003
ERR_PAPER_JAM = 0x80210002
ERR_COVER_OPEN = 0x80210016
ERR_OFFLINE = 0x80210005
ERR_BUSY = 0x80210006
ERR_WARMING_UP = 0x80210007
ERR_USER_INTERVENTION = 0x80210008

DEFAULT_RESOLUTIONS = [150, 200, 300, 600, 1200]


def available():
    """WIA є лише у Windows і потребує pywin32."""
    if sys.platform != "win32":
        return False
    try:
        import win32com.client  # noqa: F401
        return True
    except ImportError:
        return False


# --------------------------------------------------------------- COM --
def _dispatch(progid):
    import win32com.client
    return win32com.client.Dispatch(progid)


@contextlib.contextmanager
def _com():
    """COM у поточному потоці (потоки Qt/Python його самі не ініціалізують)."""
    try:
        import pythoncom
    except ImportError:
        yield
        return
    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


DISP_E_EXCEPTION = 0x80020009


def _hresult(exc):
    """Справжній код помилки WIA. pywin32 віддає загальний DISP_E_EXCEPTION, а код драйвера
    (напр. 0x80210003 - папір закінчився) лежить в args[2][5] (scode)."""
    try:
        code = exc.args[0] & 0xFFFFFFFF
        if code == DISP_E_EXCEPTION and len(exc.args) > 2 and exc.args[2]:
            scode = exc.args[2][5]
            if scode:
                return scode & 0xFFFFFFFF
        return code
    except Exception:
        return None


def _explain(exc):
    code = _hresult(exc)
    known = {
        ERR_PAPER_JAM: "Застряг папір у сканері.",
        ERR_COVER_OPEN: "Відкрита кришка сканера.",
        ERR_OFFLINE: "Сканер вимкнено або не підключено.",
        ERR_BUSY: "Сканер зайнятий іншою програмою. Спробуйте за хвилину.",
        ERR_WARMING_UP: "Сканер прогрівається. Спробуйте за хвилину.",
        ERR_USER_INTERVENTION: "Сканер просить втручання (папір, кришка або повідомлення на його екрані).",
    }
    if code in known:
        return known[code]
    return f"Помилка WIA ({exc})" + (f" [0x{code:08X}]" if code is not None else "")


def _prop(props, name):
    """Властивість WIA за назвою або None, якщо драйвер її не підтримує."""
    try:
        return props.Item(name)
    except Exception:
        return None


def _value(props, name, default=None):
    p = _prop(props, name)
    if p is None:
        return default
    try:
        return p.Value
    except Exception:
        return default


def _set(props, name, value):
    p = _prop(props, name)
    if p is None:
        logger.info("WIA: властивості «%s» немає", name)
        return False
    try:
        p.Value = value
        return True
    except Exception as e:
        logger.info("WIA: не вдалося задати «%s»=%s: %s", name, value, e)
        return False


# ------------------------------------------------------------- дані --
class WiaScanner:
    """USB/WIA-сканер. Має ті самі поля, що й escl.Scanner."""
    display = "USB (WIA)"

    def __init__(self, name, device_id):
        self.name = name
        self.device_id = device_id
        self.base_url = WIA_PREFIX + device_id

    def __repr__(self):
        return f"WiaScanner({self.name!r})"

    # -- підключення --
    def _connect(self):
        mgr = _dispatch("WIA.DeviceManager")
        for info in mgr.DeviceInfos:
            if info.DeviceID == self.device_id:
                return info.Connect()
        raise escl.ScanError(f"Сканер «{self.name}» не знайдено: можливо, його відключено.")

    # -- можливості --
    def capabilities(self, timeout=15):
        with _com():
            try:
                dev = self._connect()
                return _build_capabilities(self.name, dev)
            except escl.ScanError:
                raise
            except Exception as e:
                raise escl.ScanError(_explain(e)) from e

    # -- сканування --
    def scan_pages(self, settings, source_caps, cancel_event=None, on_page=None):
        with _com():
            try:
                dev = self._connect()
                item = pick_item(dev, settings.source)
                return _scan(dev, item, settings, source_caps, cancel_event, on_page)
            except escl.ScanError:
                raise
            except Exception as e:
                logger.exception("WIA сканування")
                raise escl.ScanError(_explain(e)) from e


FEEDER_WORDS = ("feeder", "adf", "document feeder")
PLATEN_WORDS = ("flatbed", "platen", "glass")


def _items(dev):
    """Елементи пристрою (скло/автоподавач) у порядку драйвера."""
    coll = dev.Items
    return [coll(i) for i in range(1, int(coll.Count) + 1)]


def _is(item, words):
    name = str(_value(item.Properties, "Item Name", "") or "").lower()
    return any(w in name for w in words)


def pick_item(dev, source):
    """Елемент WIA для джерела. Драйвери WIA 2.0 часто віддають скло й автоподавач
    окремими елементами (Flatbed / Feeder), старіші - один елемент і перемикач
    «Document Handling Select»."""
    items = _items(dev)
    if not items:
        raise escl.ScanError("Драйвер сканера не повідомив жодного елемента для сканування.")
    if source == escl.SOURCE_PLATEN:
        for it in items:
            if _is(it, PLATEN_WORDS):
                return it
        for it in items:
            if not _is(it, FEEDER_WORDS):
                return it
    else:
        for it in items:
            if _is(it, FEEDER_WORDS):
                return it
    return items[0]


def _resolutions(item):
    p = _prop(item.Properties, "Horizontal Resolution")
    out = []
    if p is not None:
        try:
            sub = p.SubType
            if sub == 2:                                   # ListSubType
                vals = p.SubTypeValues
                try:
                    out = [int(v) for v in vals]
                except TypeError:
                    out = [int(vals.Item(i + 1)) for i in range(vals.Count)]
            elif sub == 1:                                 # RangeSubType
                lo, hi = int(p.SubTypeMin), int(p.SubTypeMax)
                out = [d for d in escl.STANDARD_DPI if lo <= d <= hi]
        except Exception as e:
            logger.info("WIA: роздільності не прочитано: %s", e)
    return sorted(set(out)) or list(DEFAULT_RESOLUTIONS)


def _bed_size(dev):
    """Розмір скла в 1/300 дюйма (WIA віддає в 1/1000) або A4 за замовчуванням."""
    w = _value(dev.Properties, "Horizontal Bed Size")
    h = _value(dev.Properties, "Vertical Bed Size")
    try:
        return int(int(w) * 300 / 1000), int(int(h) * 300 / 1000)
    except (TypeError, ValueError):
        return 2550, 3507


def _build_capabilities(name, dev):
    caps = escl.Capabilities(make_model=name)
    items = _items(dev)
    mask = _value(dev.Properties, "Document Handling Capabilities")
    try:
        mask = int(mask)
    except (TypeError, ValueError):
        mask = 0
    # Окремі елементи Feeder/Flatbed теж означають наявність джерела.
    if any(_is(it, FEEDER_WORDS) for it in items):
        mask |= HANDLING_FEEDER
    if any(_is(it, PLATEN_WORDS) for it in items):
        mask |= HANDLING_FLATBED
    if not mask & (HANDLING_FLATBED | HANDLING_FEEDER):
        mask |= HANDLING_FLATBED
    logger.info("WIA: %s, елементи %s, можливості 0x%X",
                name, [str(_value(it.Properties, "Item Name", "?")) for it in items], mask)
    item = pick_item(dev, escl.SOURCE_PLATEN)
    width, height = _bed_size(dev)
    resolutions = _resolutions(item)

    def source():
        return escl.SourceCaps(
            max_width=width, max_height=height, resolutions=list(resolutions),
            color_modes=["RGB24", "Grayscale8", "BlackAndWhite1"],
            formats=["image/jpeg", "image/png"])

    if mask & HANDLING_FLATBED:
        caps.sources[escl.SOURCE_PLATEN] = source()
    if mask & HANDLING_FEEDER:
        caps.sources[escl.SOURCE_FEEDER] = source()
        if mask & HANDLING_DUPLEX:
            caps.sources[escl.SOURCE_DUPLEX] = source()
    return caps


def handling_select(source):
    if source == escl.SOURCE_PLATEN:
        return HANDLING_FLATBED
    if source == escl.SOURCE_DUPLEX:
        return HANDLING_FEEDER | HANDLING_DUPLEX
    return HANDLING_FEEDER


def _apply_settings(dev, item, settings, source_caps):
    """Режим, роздільність, область. Порядок важливий: від роздільності залежать межі області."""
    _set(dev.Properties, "Document Handling Select", handling_select(settings.source))
    _set(dev.Properties, "Pages", 1)
    ip = item.Properties
    _set(ip, "Current Intent", INTENT.get(settings.color_mode, 1))
    _set(ip, "Data Type", DATA_TYPE.get(settings.color_mode, 3))
    _set(ip, "Horizontal Resolution", settings.dpi)
    _set(ip, "Vertical Resolution", settings.dpi)
    w300, h300 = escl.region_for(settings, source_caps)
    px_w, px_h = round(w300 * settings.dpi / 300), round(h300 * settings.dpi / 300)
    for prop, want in (("Horizontal Extent", px_w), ("Vertical Extent", px_h)):
        p = _prop(ip, prop)
        limit = None
        try:
            limit = int(p.SubTypeMax) if p is not None and p.SubTypeMax else None
        except Exception:
            pass
        _set(ip, prop, min(want, limit) if limit else want)
    _set(ip, "Horizontal Start Position", 0)
    _set(ip, "Vertical Start Position", 0)


def _mime_for(ext):
    ext = (ext or "").lower().lstrip(".")
    return {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}.get(ext)


def _transfer(item, color_mode, tmpdir, n):
    """Одна сторінка -> (bytes, mime). BMP/TIFF перетворюємо на PNG."""
    fmt = FMT_PNG if color_mode == "BlackAndWhite1" else FMT_JPEG
    img = item.Transfer(fmt)
    ext = str(getattr(img, "FileExtension", "") or "").lstrip(".")
    path = os.path.join(tmpdir, f"page{n}.{ext or 'bin'}")
    img.SaveFile(path)
    with open(path, "rb") as f:
        data = f.read()
    mime = _mime_for(ext)
    if mime is None:
        from PIL import Image
        buf = io.BytesIO()
        Image.open(io.BytesIO(data)).convert("RGB" if color_mode != "BlackAndWhite1" else "L").save(buf, "PNG")
        data, mime = buf.getvalue(), "image/png"
    return data, mime


def _scan(dev, item, settings, source_caps, cancel_event, on_page):
    logger.info("WIA: сканування %s", settings)
    _apply_settings(dev, item, settings, source_caps)
    flatbed = settings.source == escl.SOURCE_PLATEN
    logger.info("WIA: елемент «%s», стан подавача %s", _value(item.Properties, "Item Name", "?"),
                _value(dev.Properties, "Document Handling Status", "н/д"))
    pages = []
    tmpdir = tempfile.mkdtemp(prefix="suviy-wia-")
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                data, mime = _transfer(item, settings.color_mode, tmpdir, len(pages) + 1)
            except Exception as e:
                if _hresult(e) == ERR_PAPER_EMPTY:
                    break
                raise
            pages.append((data, mime))
            logger.info("WIA: отримано сторінку %d (%d байт, %s)", len(pages), len(data), mime)
            if on_page:
                on_page(data, mime, len(pages))
            if flatbed:
                break
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if not pages and not (cancel_event is not None and cancel_event.is_set()):
        raise escl.ScanError("Сканер не віддав жодної сторінки. Перевірте, чи покладено документ.")
    return pages


# ------------------------------------------------------------ пошук --
def discover():
    """USB/WIA-сканери, видимі Windows -> [WiaScanner]. Порожньо, якщо WIA недоступна."""
    if not available():
        return []
    out = []
    with _com():
        try:
            mgr = _dispatch("WIA.DeviceManager")
            for info in mgr.DeviceInfos:
                try:
                    if int(info.Type) != DEVICE_TYPE_SCANNER:
                        continue
                    name = str(_value(info.Properties, "Name", "") or "Сканер")
                    out.append(WiaScanner(name, str(info.DeviceID)))
                except Exception as e:
                    logger.info("WIA: пристрій пропущено: %s", e)
        except Exception as e:
            logger.info("WIA недоступна: %s", e)
    logger.info("WIA: знайдено сканерів %d", len(out))
    return out

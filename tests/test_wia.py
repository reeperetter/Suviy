"""WIA-бекенд перевіряємо на підробленій COM-моделі (справжня WIA є лише у Windows)."""
import io
import threading

import pytest

from modules.pdf_scan import escl, wia


class Prop:
    def __init__(self, value=None, sub=0, values=None, lo=0, hi=0):
        self.Value, self.SubType, self.SubTypeValues = value, sub, values
        self.SubTypeMin, self.SubTypeMax = lo, hi


class Props:
    def __init__(self, **items):
        self.d = items

    def Item(self, name):                                   # noqa: N802 (COM-стиль)
        return self.d[name]


class ComError(Exception):
    """Як pywintypes.com_error: перший аргумент - HRESULT (зі знаком)."""


def com_error(code):
    return ComError(code - (1 << 32) if code & 0x80000000 else code, "помилка")


class Image:
    def __init__(self, data, ext):
        self.data, self.FileExtension = data, ext

    def SaveFile(self, path):                                # noqa: N802
        with open(path, "wb") as f:
            f.write(self.data)


class Item:
    def __init__(self, pages=None, ext="jpg", fail=None, name="Flatbed"):
        self.Properties = Props(**{
            "Current Intent": Prop(1), "Data Type": Prop(3),
            "Horizontal Resolution": Prop(300, 2, [150, 300, 600]),
            "Vertical Resolution": Prop(300),
            "Horizontal Extent": Prop(0, 1, hi=2550), "Vertical Extent": Prop(0, 1, hi=3507),
            "Horizontal Start Position": Prop(0), "Vertical Start Position": Prop(0)})
        self.Properties.d["Item Name"] = Prop(name)
        self.pages = list(pages) if pages is not None else [b"\xff\xd8jpeg"]
        self.ext, self.fail, self.formats = ext, fail, []

    def Transfer(self, fmt):                                 # noqa: N802
        self.formats.append(fmt)
        if self.fail:
            raise self.fail
        if not self.pages:
            raise com_error(wia.ERR_PAPER_EMPTY)
        return Image(self.pages.pop(0), self.ext)


class ItemsColl:
    def __init__(self, items):
        self.items = items
        self.Count = len(items)

    def __call__(self, i):
        return self.items[i - 1]


class Device:
    def __init__(self, item, mask=2, extra=()):
        self.Properties = Props(**{
            "Document Handling Capabilities": Prop(mask), "Document Handling Status": Prop(1),
            "Document Handling Select": Prop(2), "Pages": Prop(1),
            "Horizontal Bed Size": Prop(8500), "Vertical Bed Size": Prop(11690)})
        self.Items = ItemsColl([item, *extra])               # noqa: N815


class Info:
    def __init__(self, dev_id, name, dev, kind=1):
        self.DeviceID, self.Type = dev_id, kind
        self.Properties = Props(Name=Prop(name))
        self._dev = dev

    def Connect(self):                                       # noqa: N802
        return self._dev


@pytest.fixture
def com(monkeypatch):
    state = {"infos": []}

    class Mgr:
        @property
        def DeviceInfos(self):                               # noqa: N802
            return state["infos"]
    monkeypatch.setattr(wia, "_dispatch", lambda progid: Mgr())
    monkeypatch.setattr(wia, "available", lambda: True)
    return state


def _scanner(com, item=None, mask=2):
    item = item or Item()
    dev = Device(item, mask)
    com["infos"] = [Info("{ID}\\0001", "Canon LiDE", dev)]
    return wia.WiaScanner("Canon LiDE", "{ID}\\0001"), item, dev


def test_discover_only_scanners(com):
    com["infos"] = [Info("a", "Скан", Device(Item())), Info("b", "Камера", Device(Item()), kind=2)]
    found = wia.discover()
    assert [s.name for s in found] == ["Скан"] and found[0].base_url == "wia:a"


def test_discover_empty_without_wia(monkeypatch):
    monkeypatch.setattr(wia, "available", lambda: False)
    assert wia.discover() == []


def test_capabilities_sources_resolutions_and_size(com):
    sc, _, _ = _scanner(com, mask=1 | 2 | 4)
    caps = sc.capabilities()
    assert set(caps.sources) == {escl.SOURCE_PLATEN, escl.SOURCE_FEEDER, escl.SOURCE_DUPLEX}
    p = caps.sources[escl.SOURCE_PLATEN]
    assert p.resolutions == [150, 300, 600]
    assert (p.max_width, p.max_height) == (2550, 3507)       # 8.5x11.69 дюйма -> 1/300
    assert "RGB24" in p.color_modes and "image/jpeg" in p.formats


def test_capabilities_without_handling_property_means_flatbed(com):
    sc, _, dev = _scanner(com)
    del dev.Properties.d["Document Handling Capabilities"]
    assert list(sc.capabilities().sources) == [escl.SOURCE_PLATEN]


def test_flatbed_scan_sets_dpi_and_extent(com):
    sc, item, dev = _scanner(com)
    caps = sc.capabilities().sources[escl.SOURCE_PLATEN]
    st = escl.ScanSettings(source=escl.SOURCE_PLATEN, color_mode="RGB24", dpi=150, paper="A4")
    got = []
    pages = escl.scan(sc, st, caps, on_page=lambda d, m, n: got.append((m, n)))
    assert pages == [(b"\xff\xd8jpeg", "image/jpeg")] and got == [("image/jpeg", 1)]
    ip = item.Properties.d
    assert ip["Horizontal Resolution"].Value == 150
    assert ip["Horizontal Extent"].Value == 1240            # A4 2481/300*150
    assert ip["Vertical Extent"].Value == 1754
    assert dev.Properties.d["Document Handling Select"].Value == wia.HANDLING_FLATBED
    assert item.formats == [wia.FMT_JPEG]


def test_black_white_uses_png(com):
    sc, item, _ = _scanner(com, Item(pages=[b"\x89PNG"], ext="png"))
    caps = sc.capabilities().sources[escl.SOURCE_PLATEN]
    st = escl.ScanSettings(color_mode="BlackAndWhite1", dpi=300)
    pages = escl.scan(sc, st, caps)
    assert item.formats == [wia.FMT_PNG] and pages[0][1] == "image/png"
    assert item.Properties.d["Current Intent"].Value == 4


def test_feeder_scans_until_paper_empty(com):
    sc, item, dev = _scanner(com, Item(pages=[b"\xff\xd81", b"\xff\xd82", b"\xff\xd83"]), mask=1 | 2)
    caps = sc.capabilities().sources[escl.SOURCE_FEEDER]
    st = escl.ScanSettings(source=escl.SOURCE_FEEDER, dpi=300)
    seen = []
    pages = escl.scan(sc, st, caps, on_page=lambda d, m, n: seen.append(n))
    assert len(pages) == 3 and seen == [1, 2, 3]
    assert dev.Properties.d["Document Handling Select"].Value == wia.HANDLING_FEEDER


def test_duplex_select(com):
    assert wia.handling_select(escl.SOURCE_DUPLEX) == wia.HANDLING_FEEDER | wia.HANDLING_DUPLEX


def test_feeder_empty_tray_is_an_error(com):
    sc, item, dev = _scanner(com, Item(pages=[]), mask=1)
    caps = sc.capabilities().sources[escl.SOURCE_FEEDER]
    with pytest.raises(escl.ScanError, match="покладено документ"):
        escl.scan(sc, escl.ScanSettings(source=escl.SOURCE_FEEDER), caps)


def test_cancel_stops_before_next_page(com):
    sc, _, _ = _scanner(com, Item(pages=[b"\xff\xd81", b"\xff\xd82"]), mask=1)
    caps = sc.capabilities().sources[escl.SOURCE_FEEDER]
    cancel = threading.Event()

    def on_page(d, m, n):
        cancel.set()
    pages = escl.scan(sc, escl.ScanSettings(source=escl.SOURCE_FEEDER), caps, cancel, on_page)
    assert len(pages) == 1


def test_errors_are_explained(com):
    sc, _, _ = _scanner(com, Item(fail=com_error(wia.ERR_COVER_OPEN)))
    caps = sc.capabilities().sources[escl.SOURCE_PLATEN]
    with pytest.raises(escl.ScanError, match="кришка"):
        escl.scan(sc, escl.ScanSettings(), caps)


def test_missing_device_message(com):
    sc, _, _ = _scanner(com)
    com["infos"] = []
    with pytest.raises(escl.ScanError, match="не знайдено"):
        sc.capabilities()


def test_bmp_is_converted_to_png(com):
    from PIL import Image as PilImage
    buf = io.BytesIO()
    PilImage.new("RGB", (4, 4), "white").save(buf, "BMP")
    sc, _, _ = _scanner(com, Item(pages=[buf.getvalue()], ext="bmp"))
    caps = sc.capabilities().sources[escl.SOURCE_PLATEN]
    data, mime = escl.scan(sc, escl.ScanSettings(), caps)[0]
    assert mime == "image/png" and data.startswith(b"\x89PNG")


def test_feeder_uses_separate_feeder_item(com):
    flat, feeder = Item(pages=[b"\xff\xd8flat"], name="Flatbed"), Item(pages=[b"\xff\xd8f1", b"\xff\xd8f2"], name="Feeder")
    com["infos"] = [Info("{ID}", "МФП", Device(flat, 0, extra=[feeder]))]
    sc = wia.WiaScanner("МФП", "{ID}")
    caps = sc.capabilities()
    assert set(caps.sources) == {escl.SOURCE_PLATEN, escl.SOURCE_FEEDER}     # з імен елементів, без маски
    pages = escl.scan(sc, escl.ScanSettings(source=escl.SOURCE_FEEDER), caps.sources[escl.SOURCE_FEEDER])
    assert len(pages) == 2 and flat.formats == []                            # скло не чіпали
    pages = escl.scan(sc, escl.ScanSettings(source=escl.SOURCE_PLATEN), caps.sources[escl.SOURCE_PLATEN])
    assert len(pages) == 1 and feeder.formats and len(flat.formats) == 1


def test_feeder_is_scanned_even_if_status_not_ready(com):
    """Драйвер може не виставляти «папір готовий» - все одно просимо сторінку у сканера."""
    sc, item, dev = _scanner(com, Item(pages=[b"\xff\xd81"]), mask=1)
    dev.Properties.d["Document Handling Status"] = Prop(0)
    caps = sc.capabilities().sources[escl.SOURCE_FEEDER]
    assert len(escl.scan(sc, escl.ScanSettings(source=escl.SOURCE_FEEDER), caps)) == 1


def disp_error(scode):
    """Як справжня pywintypes.com_error з Windows: код драйвера схований в excepinfo."""
    return ComError(-2147352567, "Ошибка.", (0, None, "текст", None, 0, scode - (1 << 32)), None)


def test_paper_empty_wrapped_in_dispatch_exception_ends_scan_normally(com):
    class Feeder(Item):
        def Transfer(self, fmt):                             # noqa: N802
            if not self.pages:
                raise disp_error(wia.ERR_PAPER_EMPTY)
            return super().Transfer(fmt)
    sc, _, _ = _scanner(com, Feeder(pages=[b"\xff\xd81", b"\xff\xd82", b"\xff\xd83"]), mask=1)
    caps = sc.capabilities().sources[escl.SOURCE_FEEDER]
    pages = escl.scan(sc, escl.ScanSettings(source=escl.SOURCE_FEEDER), caps)
    assert len(pages) == 3                                   # кінець паперу - не помилка


def test_wrapped_driver_errors_are_still_explained(com):
    sc, _, _ = _scanner(com, Item(fail=disp_error(wia.ERR_COVER_OPEN)))
    caps = sc.capabilities().sources[escl.SOURCE_PLATEN]
    with pytest.raises(escl.ScanError, match="кришка"):
        escl.scan(sc, escl.ScanSettings(), caps)

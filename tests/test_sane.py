"""SANE-бекенд: scanimage підмінюємо підробками (його може не бути в системі)."""
import os
import re
import threading

import pytest

from modules.pdf_scan import escl, sane

HELP = """Usage: scanimage [OPTION]...

Options specific to device `genesys:libusb:001:004':
  Scan Mode:
    --mode Color|Gray|Lineart [Gray]
    --source Flatbed|Transparency Adapter [Flatbed]
    --resolution 75|100|150|200|300|600|1200|2400dpi [75]
  Geometry:
    -l 0..215.9mm [0]
    -t 0..297.18mm [0]
    -x 0..215.9mm [215.9]
    -y 0..297.18mm [297.18]
"""
HELP_ADF = HELP.replace("--source Flatbed|Transparency Adapter [Flatbed]",
                        "--source Flatbed|ADF|ADF Duplex [Flatbed]") \
              .replace("75|100|150|200|300|600|1200|2400dpi", "50..1200dpi (in steps of 1)")


def test_parse_devices_skips_airscan_and_names():
    out = ("genesys:libusb:001:004|Canon|LiDE 220|flatbed scanner\n"
           "airscan:e0:HP Printer|HP|Printer|network\n"
           "hpaio:/usb/Laser|HP|LaserJet MFP|multi-function peripheral\n\n")
    got = sane.parse_devices(out)
    assert [s.name for s in got] == ["Canon LiDE 220", "HP LaserJet MFP"]
    assert got[0].base_url == "sane:genesys:libusb:001:004"


def test_discover_without_scanimage(monkeypatch):
    monkeypatch.setattr(sane, "available", lambda: False)
    assert sane.discover() == []


def test_discover_uses_scanimage(monkeypatch):
    monkeypatch.setattr(sane, "available", lambda: True)
    monkeypatch.setattr(sane, "_run", lambda args, timeout=30: (0, "dev:1|Epson|V39|flatbed\n", ""))
    assert [s.name for s in sane.discover()] == ["Epson V39"]


def test_parse_help_flatbed():
    o = sane.parse_help(HELP)
    assert o["modes"] == ["Color", "Gray", "Lineart"]
    assert o["sources"] == ["Flatbed", "Transparency Adapter"]
    assert o["resolutions"] == [75, 100, 150, 200, 300, 600, 1200, 2400]
    assert o["max_mm"] == (215.9, 297.18)


def test_capabilities_sources_modes_resolution_range(monkeypatch):
    sc = sane.SaneScanner("Brother", "brother4:net1")
    monkeypatch.setattr(sane, "_run", lambda args, timeout=20: (0, HELP_ADF, ""))
    caps = sc.capabilities()
    assert set(caps.sources) == {escl.SOURCE_PLATEN, escl.SOURCE_FEEDER, escl.SOURCE_DUPLEX}
    p = caps.sources[escl.SOURCE_PLATEN]
    assert p.resolutions == [75, 100, 150, 200, 300, 400, 600, 1200]
    assert set(p.color_modes) == {"RGB24", "Grayscale8", "BlackAndWhite1"}
    assert (p.max_width, p.max_height) == (2550, 3510)


def test_capabilities_error_is_explained(monkeypatch):
    sc = sane.SaneScanner("X", "dev")
    monkeypatch.setattr(sane, "_run", lambda args, timeout=20: (1, "", "scanimage: open of device dev failed: Invalid argument"))
    with pytest.raises(escl.ScanError, match="групи"):
        sc.capabilities()


class FakeProc:
    """scanimage, який пише сторінки у --batch і закінчується з вказаним кодом."""
    def __init__(self, args, pages, code=0, err=""):
        pattern = next(a for a in args if a.startswith("--batch="))[len("--batch="):]
        for i, data in enumerate(pages, 1):
            with open(pattern % i, "wb") as f:
                f.write(data)
        self.returncode, self._err, self.args = code, err, args

    def poll(self):
        return self.returncode

    def communicate(self, timeout=None):
        return "", self._err

    def terminate(self):
        pass


def _scanner(monkeypatch, help_text=HELP_ADF):
    sc = sane.SaneScanner("Brother", "dev")
    monkeypatch.setattr(sane, "_run", lambda args, timeout=20: (0, help_text, ""))
    caps = sc.capabilities()
    return sc, caps


def test_flatbed_scan_command_and_page(monkeypatch):
    sc, caps = _scanner(monkeypatch)
    seen = {}

    def popen(args):
        seen["args"] = args
        return FakeProc(args, [b"\xff\xd8jpeg"])
    monkeypatch.setattr(sane, "_popen", popen)
    st = escl.ScanSettings(source=escl.SOURCE_PLATEN, color_mode="RGB24", dpi=300, paper="A4")
    got = []
    pages = escl.scan(sc, st, caps.sources[escl.SOURCE_PLATEN], on_page=lambda d, m, n: got.append(n))
    a = seen["args"]
    assert pages == [(b"\xff\xd8jpeg", "image/jpeg")] and got == [1]
    assert a[a.index("--mode") + 1] == "Color" and a[a.index("--resolution") + 1] == "300"
    assert a[a.index("--source") + 1] == "Flatbed" and "--batch-count=1" in a and "--format=jpeg" in a
    assert a[a.index("-x") + 1] == "210.0" and a[a.index("-y") + 1] == "296.9"   # A4 у мм


def test_feeder_pages_until_no_docs_is_not_an_error(monkeypatch):
    sc, caps = _scanner(monkeypatch)
    monkeypatch.setattr(sane, "_popen", lambda args: FakeProc(
        args, [b"\xff\xd81", b"\xff\xd82", b"\xff\xd83"], code=sane.EXIT_NO_DOCS,
        err="scanimage: sane_start: Document feeder out of documents"))
    st = escl.ScanSettings(source=escl.SOURCE_FEEDER, color_mode="BlackAndWhite1", dpi=300)
    pages = escl.scan(sc, st, caps.sources[escl.SOURCE_FEEDER])
    assert len(pages) == 3 and pages[0][1] == "image/png"


def test_empty_feeder_gives_clear_error(monkeypatch):
    sc, caps = _scanner(monkeypatch)
    monkeypatch.setattr(sane, "_popen", lambda args: FakeProc(args, [], code=sane.EXIT_NO_DOCS))
    with pytest.raises(escl.ScanError, match="покладено документ"):
        escl.scan(sc, escl.ScanSettings(source=escl.SOURCE_FEEDER), caps.sources[escl.SOURCE_FEEDER])


def test_scan_error_is_explained(monkeypatch):
    sc, caps = _scanner(monkeypatch)
    monkeypatch.setattr(sane, "_popen", lambda args: FakeProc(args, [], code=1, err="scanimage: Device busy"))
    with pytest.raises(escl.ScanError, match="зайнятий"):
        escl.scan(sc, escl.ScanSettings(), caps.sources[escl.SOURCE_PLATEN])


def test_cancel_terminates_scanimage(monkeypatch):
    sc, caps = _scanner(monkeypatch)
    state = {"terminated": False}

    class Slow(FakeProc):
        def __init__(self, args):
            super().__init__(args, [])
            self.returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            state["terminated"] = True
            self.returncode = -15
    monkeypatch.setattr(sane, "_popen", Slow)
    cancel = threading.Event()
    cancel.set()
    assert escl.scan(sc, escl.ScanSettings(), caps.sources[escl.SOURCE_PLATEN], cancel) == []
    assert state["terminated"]


def test_mode_names_of_other_backends(monkeypatch):
    help_text = HELP.replace("Color|Gray|Lineart", "Black & White|Grayscale|True Color")
    sc, caps = _scanner(monkeypatch, help_text)
    assert sc._modes == {"RGB24": "True Color", "Grayscale8": "Grayscale", "BlackAndWhite1": "Black & White"}


def test_tmp_files_are_removed(monkeypatch, tmp_path):
    sc, caps = _scanner(monkeypatch)
    dirs = []

    def popen(args):
        dirs.append(os.path.dirname(next(a for a in args if a.startswith("--batch="))[8:]))
        return FakeProc(args, [b"\xff\xd8x"])
    monkeypatch.setattr(sane, "_popen", popen)
    escl.scan(sc, escl.ScanSettings(), caps.sources[escl.SOURCE_PLATEN])
    assert not os.path.exists(dirs[0]) and re.search(r"suviy-sane-", dirs[0])

import io
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pymupdf
import pytest
from PIL import Image

from modules.pdf_scan import assemble, escl

CAPS = b"""<?xml version="1.0"?>
<scan:ScannerCapabilities xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm"
  xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03">
 <pwg:Version>2.6</pwg:Version><pwg:MakeAndModel>Test MFP 3000</pwg:MakeAndModel>
 <scan:Platen><scan:PlatenInputCaps>
  <scan:MinWidth>16</scan:MinWidth><scan:MaxWidth>2550</scan:MaxWidth>
  <scan:MinHeight>16</scan:MinHeight><scan:MaxHeight>3507</scan:MaxHeight>
  <scan:SettingProfiles><scan:SettingProfile>
   <scan:ColorModes><scan:ColorMode>BlackAndWhite1</scan:ColorMode><scan:ColorMode>Grayscale8</scan:ColorMode><scan:ColorMode>RGB24</scan:ColorMode></scan:ColorModes>
   <scan:DocumentFormats><pwg:DocumentFormat>application/pdf</pwg:DocumentFormat><pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat></scan:DocumentFormats>
   <scan:SupportedResolutions><scan:DiscreteResolutions>
     <scan:DiscreteResolution><scan:XResolution>200</scan:XResolution><scan:YResolution>200</scan:YResolution></scan:DiscreteResolution>
     <scan:DiscreteResolution><scan:XResolution>300</scan:XResolution><scan:YResolution>300</scan:YResolution></scan:DiscreteResolution>
   </scan:DiscreteResolutions></scan:SupportedResolutions>
  </scan:SettingProfile></scan:SettingProfiles>
 </scan:PlatenInputCaps></scan:Platen>
 <scan:Adf>
  <scan:AdfSimplexInputCaps><scan:MaxWidth>2550</scan:MaxWidth><scan:MaxHeight>4200</scan:MaxHeight>
   <scan:SettingProfiles><scan:SettingProfile><scan:ColorModes><scan:ColorMode>RGB24</scan:ColorMode></scan:ColorModes>
   <scan:SupportedResolutions><scan:ResolutionRange><scan:XResolution><scan:Min>75</scan:Min><scan:Max>600</scan:Max></scan:XResolution></scan:ResolutionRange></scan:SupportedResolutions>
   </scan:SettingProfile></scan:SettingProfiles></scan:AdfSimplexInputCaps>
  <scan:AdfDuplexInputCaps><scan:MaxWidth>2550</scan:MaxWidth><scan:MaxHeight>4200</scan:MaxHeight></scan:AdfDuplexInputCaps>
 </scan:Adf>
</scan:ScannerCapabilities>"""


def jpeg(color, size=(120, 160)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG", dpi=(300, 300))
    return buf.getvalue()


@pytest.fixture
def fake_mfp():
    state = {"posted": [], "deleted": 0, "sheets": 2, "served": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.endswith("/ScannerCapabilities"):
                self._send(200, CAPS, "text/xml")
            elif self.path.endswith("/NextDocument"):
                if state["served"] < state["sheets"]:
                    state["served"] += 1
                    self._send(200, jpeg((200, 10 * state["served"], 10)), "image/jpeg")
                else:
                    self._send(404, b"")
            else:
                self._send(404, b"")

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            state["posted"].append(self.rfile.read(n).decode())
            self.send_response(201)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/eSCL/ScanJobs/1")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_DELETE(self):
            state["deleted"] += 1
            self._send(200, b"")

        def _send(self, code, body, ctype="text/plain"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{srv.server_port}", state
    srv.shutdown()


def test_capabilities_parsed():
    caps = escl.parse_capabilities(CAPS)
    assert caps.make_model == "Test MFP 3000"
    assert set(caps.sources) == {escl.SOURCE_PLATEN, escl.SOURCE_FEEDER, escl.SOURCE_DUPLEX}
    platen = caps.sources[escl.SOURCE_PLATEN]
    assert platen.resolutions == [200, 300]
    assert platen.color_modes == ["BlackAndWhite1", "Grayscale8", "RGB24"]
    assert caps.sources[escl.SOURCE_FEEDER].resolutions == [75, 100, 150, 200, 300, 400, 600]
    assert escl.choose_format(platen, "RGB24") == "image/jpeg"
    assert escl.choose_format(platen, "BlackAndWhite1") == "image/jpeg"  # PNG недоступний
    with pytest.raises(escl.ScanError):
        escl.parse_capabilities(b"<x/>")


def test_settings_xml_region_and_feeder():
    caps = escl.parse_capabilities(CAPS)
    s = escl.ScanSettings(source=escl.SOURCE_DUPLEX, color_mode="Grayscale8", dpi=200, paper="Legal")
    xml = escl.build_settings_xml(s, caps.sources[escl.SOURCE_DUPLEX])
    assert "<pwg:InputSource>Feeder</pwg:InputSource>" in xml and "<scan:Duplex>true</scan:Duplex>" in xml
    assert "<pwg:Height>4200</pwg:Height>" in xml and "<scan:XResolution>200</scan:XResolution>" in xml
    # скло обмежує область можливостями (Legal 4200 > 3507)
    xml = escl.build_settings_xml(escl.ScanSettings(paper="Legal"), caps.sources[escl.SOURCE_PLATEN])
    assert "<pwg:Height>3507</pwg:Height>" in xml and "Duplex" not in xml


def test_normalize_address():
    assert escl.normalize_address("192.168.1.5") == "http://192.168.1.5/eSCL"
    assert escl.normalize_address("https://mfp.local:443/eSCL/") == "https://mfp.local:443/eSCL"
    assert escl.normalize_address("10.0.0.2:8080") == "http://10.0.0.2:8080/eSCL"
    with pytest.raises(escl.ScanError):
        escl.normalize_address("  ")


def test_scan_flatbed_and_adf_against_fake_mfp(fake_mfp, tmp_path):
    addr, state = fake_mfp
    scanner = escl.scanner_from_address(addr)
    assert scanner.name == "Test MFP 3000"
    caps = scanner.capabilities()

    got = []
    pages = escl.scan(scanner, escl.ScanSettings(), caps.sources[escl.SOURCE_PLATEN],
                      on_page=lambda d, m, n: got.append(n))
    assert len(pages) == 1 and got == [1] and state["deleted"] == 1  # скло: одна сторінка

    state["served"] = 0
    pages = escl.scan(scanner, escl.ScanSettings(source=escl.SOURCE_FEEDER),
                      caps.sources[escl.SOURCE_FEEDER])
    assert len(pages) == 2 and state["deleted"] == 2  # АДП: усі аркуші до 404
    assert "<pwg:InputSource>Feeder</pwg:InputSource>" in state["posted"][-1]

    out = tmp_path / "scan.pdf"
    assemble.pages_to_pdf([(d, m, 0) for d, m in pages] + [(pages[0][0], pages[0][1], 90)], str(out))
    with pymupdf.open(str(out)) as doc:
        assert len(doc) == 3
        assert round(doc[0].rect.width) == round(120 / 300 * 72)
        assert doc[2].rect.width > doc[2].rect.height  # поворот на 90 поміняв сторони


def test_cancel_before_first_page(fake_mfp):
    addr, state = fake_mfp
    scanner = escl.scanner_from_address(addr)
    ev = threading.Event()
    ev.set()
    assert escl.scan(scanner, escl.ScanSettings(), scanner.capabilities().sources["Platen"],
                     cancel_event=ev) == []
    assert state["deleted"] == 1  # завдання знято зі сканера


def test_widget_populates_options_and_saves(qapp, fake_mfp, tmp_path):
    from PyQt5 import QtTest
    from modules.pdf_scan.scan_widget import ScanWidget
    addr, state = fake_mfp
    w = ScanWidget()
    w._add_scanner(escl.scanner_from_address(addr))
    QtTest.QTest.qWait(300)
    for _ in range(40):
        qapp.processEvents()
        if w.caps:
            break
        QtTest.QTest.qWait(50)
    assert w.caps and w.source_combo.count() == 3 and w.btn_scan.isEnabled()
    assert [w.dpi_combo.itemData(i) for i in range(w.dpi_combo.count())] == [200, 300]
    assert w.dpi_combo.currentData() == 300
    w.start_scan()
    for _ in range(60):
        qapp.processEvents()
        if not w._scanning:
            break
        QtTest.QTest.qWait(50)
    assert len(w.pages) == 1 and w.btn_save.isEnabled()
    w._rotate_selected()  # без виділення - нічого не ламає
    w.page_list.item(0).setSelected(True)
    w._rotate_selected()
    assert w.pages[0]["rot"] == 90
    out = tmp_path / "w.pdf"
    w.save_pdf(str(out))
    with pymupdf.open(str(out)) as doc:
        assert len(doc) == 1


def test_scans_dir_is_configurable(qapp, tmp_path):
    from modules.common.settings import app_settings
    from modules.pdf_scan.scan_widget import ScanWidget
    w = ScanWidget(workspace_mode=True)
    old = app_settings().value("scan/dir", "")
    try:
        target = tmp_path / "мої скани"
        app_settings().setValue("scan/dir", str(target))
        assert w.scans_dir() == str(target) and target.is_dir()
        w._refresh_scan_dir_label()
        assert w.scan_dir_label.text() == str(target)
    finally:
        app_settings().setValue("scan/dir", old)


# ------------------------------------------------------------ пошук --
def test_expand_targets_and_is_range():
    assert escl.expand_targets("10.0.0.5") == ["10.0.0.5"]
    assert escl.expand_targets("10.0.0.0/30") == ["10.0.0.1", "10.0.0.2"]
    assert escl.expand_targets("10.0.0.8-10") == ["10.0.0.8", "10.0.0.9", "10.0.0.10"]
    assert escl.expand_targets("10.0.0.2-10.0.0.3") == ["10.0.0.2", "10.0.0.3"]
    with pytest.raises(escl.ScanError):
        escl.expand_targets("10.0.0.0/8")           # забагато адрес
    with pytest.raises(escl.ScanError):
        escl.expand_targets("not-an-ip")
    assert escl.is_range("192.168.1.0/24") and escl.is_range("192.168.1.10-50")
    assert not escl.is_range("192.168.1.5") and not escl.is_range("printer.local")


def test_local_subnets_filters_non_private(monkeypatch):
    import ifaddr

    class IP:
        def __init__(self, ip, prefix, v4=True):
            self.ip, self.network_prefix, self.is_IPv4 = ip, prefix, v4

    class Ad:
        ips = [IP("192.168.1.20", 24), IP("127.0.0.1", 8), IP("169.254.3.3", 16),
               IP("8.8.8.8", 24), IP("10.1.2.3", 16), IP("fe80::1", 64, v4=False)]

    monkeypatch.setattr(ifaddr, "get_adapters", lambda: [Ad()])
    nets = [str(n) for n in escl.local_subnets()]
    assert nets[0] == "192.168.1.0/24"
    assert "10.1.2.0/24" in nets                     # /16 звужено до /24 навколо нас
    assert "127.0.0.0/8" not in nets and "8.8.8.0/24" not in nets and not any(
        n.startswith("169.254") for n in nets)


def test_probe_finds_escl_and_ignores_others(fake_mfp):
    addr, _state = fake_mfp
    host, port = addr.split(":")
    found = escl.probe_host(host, ports=(int(port),))
    assert found and found.name == "Test MFP 3000"
    assert found.base_url == f"http://127.0.0.1:{port}/eSCL"
    assert escl.probe_host(host, ports=(1,), connect_timeout=0.2) is None     # порт закритий


def test_discover_by_range_without_mdns(fake_mfp, monkeypatch):
    addr, _state = fake_mfp
    port = int(addr.split(":")[1])
    monkeypatch.setattr(escl, "_discover_mdns", lambda *a: None)
    monkeypatch.setattr(escl, "_own_ips", lambda: [])
    monkeypatch.setattr(escl, "probe_host",
                        lambda ip, ports=(port,), **k: _orig_probe(ip, ports=(port,), **k))
    res = escl.discover(timeout=0.2, deep=False, extra_targets=["127.0.0.1"])
    assert len(res) == 1 and res[0].name == "Test MFP 3000"
    assert "перевірка адрес: 1" in res.report


_orig_probe = escl.probe_host


def test_discover_dedups_mdns_and_probe(fake_mfp, monkeypatch):
    addr, _state = fake_mfp
    port = int(addr.split(":")[1])
    def fake_mdns(timeout, cancel, found, hints, lock):
        found["127.0.0.1:80"] = escl.Scanner("Kyocera ECOSYS M2040dn", "http://127.0.0.1:80/eSCL")
        hints.add("127.0.0.1")
    monkeypatch.setattr(escl, "_discover_mdns", fake_mdns)
    monkeypatch.setattr(escl, "_own_ips", lambda: [])
    monkeypatch.setattr(escl, "probe_host",
                        lambda ip, ports=(port,), **k: _orig_probe(ip, ports=(port,), **k))
    res = escl.discover(timeout=0.2, deep=False, extra_targets=["127.0.0.1"])
    assert len(res) == 1 and res[0].name == "Kyocera ECOSYS M2040dn"     # один пристрій, назва з mDNS


def test_probe_ports_cover_non_standard_escl_ports():
    assert 9095 in escl.PROBE_PORTS and 80 in escl.PROBE_PORTS and 443 in escl.PROBE_PORTS


def test_probe_checks_ports_in_parallel(monkeypatch):
    import time as _t
    monkeypatch.setattr(escl, "_port_open", lambda ip, p, t: (_t.sleep(0.3), False)[1])
    t0 = _t.monotonic()
    assert escl.probe_host("10.255.255.1") is None
    assert _t.monotonic() - t0 < 0.9      # 6 портів по 0.3 с послідовно було б 1.8 с


def test_report_mentions_unresolved_mdns(monkeypatch):
    def fake_mdns(timeout, cancel, found, hints, lock):
        escl._MDNS_STATS["announced"] = 2
        escl._MDNS_STATS["failed"].append("Kyocera ECOSYS M2040dn")
    monkeypatch.setattr(escl, "_discover_mdns", fake_mdns)
    monkeypatch.setattr(escl, "_own_ips", lambda: [])
    res = escl.discover(timeout=0.1, deep=False)
    assert "оголошень 2" in res.report and "без відповіді: Kyocera ECOSYS M2040dn" in res.report


def test_report_lists_printers_without_escl(monkeypatch):
    """МФП оголошено як принтер, але eSCL не віддає - звіт має це показати."""
    def fake_mdns(timeout, cancel, found, hints, lock):
        hints.add("192.168.1.77")
    monkeypatch.setattr(escl, "_discover_mdns", fake_mdns)
    monkeypatch.setattr(escl, "_own_ips", lambda: [])
    monkeypatch.setattr(escl, "_port_open", lambda ip, p, t: p == 631)
    res = escl.discover(timeout=0.1, deep=False)
    assert "192.168.1.77: оголошено як принтер, але eSCL не відповідає" in res.report


def test_probe_ignores_wrong_protocol_quietly(monkeypatch, caplog):
    import http.client
    monkeypatch.setattr(escl, "_port_open", lambda ip, p, t: p == 443)

    def boom(*a, **k):
        raise http.client.BadStatusLine("")
    monkeypatch.setattr(escl, "_http", boom)
    with caplog.at_level("ERROR"):
        assert escl.probe_host("10.0.0.9") is None
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_report_mentions_denied_escl(monkeypatch):
    monkeypatch.setattr(escl, "_discover_mdns", lambda *a: None)
    monkeypatch.setattr(escl, "_own_ips", lambda: [])
    monkeypatch.setattr(escl, "_port_open", lambda ip, p, t: p == 80)
    monkeypatch.setattr(escl, "_http", lambda *a, **k: (401, b"", {}))
    res = escl.discover(timeout=0.1, deep=False, extra_targets=["10.0.0.5"])
    assert "вимагає пароль" in res.report and "10.0.0.5 (401)" in res.report


def test_host_without_escl_is_described_in_log(monkeypatch, caplog):
    monkeypatch.setattr(escl, "_port_open", lambda ip, p, t: p == 80)

    def fake_http(method, url, **k):
        if url.endswith("/ScannerCapabilities"):
            return 404, b"", {}
        return 200, b"<html><title>Ricoh Web Image Monitor</title>", {"Server": "Web-Server/3.0"}
    monkeypatch.setattr(escl, "_http", fake_http)
    assert escl.probe_host("10.0.0.7") is None
    info = escl._MISS_INFO["10.0.0.7"]
    assert "http:80 /eSCL→404" in info and "Web-Server/3.0" in info and "Ricoh Web Image Monitor" in info


def test_default_resolutions_reach_1200():
    from modules.pdf_scan import sane, wia
    assert wia.DEFAULT_RESOLUTIONS[-1] == 1200 and sane.DEFAULT_RESOLUTIONS[-1] == 1200
    caps = escl.parse_capabilities("""<scan:ScannerCapabilities xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm"><scan:Platen><scan:PlatenInputCaps>
      <scan:SupportedResolutions><scan:ResolutionRange><scan:XResolution><scan:Min>75</scan:Min></scan:XResolution></scan:ResolutionRange></scan:SupportedResolutions>
      </scan:PlatenInputCaps></scan:Platen></scan:ScannerCapabilities>""") if hasattr(escl, "parse_capabilities") else None
    if caps is not None:
        assert caps.sources[escl.SOURCE_PLATEN].resolutions[-1] == 1200

"""Сканування USB-сканерів і МФП у Linux через SANE (команда ``scanimage``).

Потрібен пакет ``sane-utils`` (на Linux Mint/Ubuntu він зазвичай уже є разом із
«Простим скануванням»; на Fedora/Nobara - ``sane-backends``). Програма лише
викликає системний ``scanimage``, тому в AppImage нічого не вбудовується.

Інтерфейс збігається з escl.Scanner / wia.WiaScanner: ``name``, ``base_url``,
``capabilities()`` і ``scan_pages(...)``. Мережеві пристрої бекенду airscan
пропускаємо - їх уже знаходить власний клієнт eSCL.
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from modules.common.crashlog import logger

from . import escl

SANE_PREFIX = "sane:"
EXIT_NO_DOCS = 7                      # SANE_STATUS_NO_DOCS: автоподавач порожній
SKIP_BACKENDS = ("airscan:", "escl:")  # мережеві eSCL - у нашого клієнта eSCL

COLOR_NAMES = ("color", "colour", "true color", "24bit color", "rgb")
GRAY_NAMES = ("gray", "grey", "grayscale", "greyscale")
BW_NAMES = ("lineart", "black & white", "black and white", "binary", "halftone")
DEFAULT_RESOLUTIONS = [150, 200, 300, 600, 1200]
MM_PER_300TH = 25.4 / 300


def available():
    return sys.platform.startswith("linux") and shutil.which("scanimage") is not None


# ----------------------------------------------------------- виклики --
def _run(args, timeout=30):
    """-> (код, stdout, stderr). Винятки перетворюємо на ScanError."""
    try:
        p = subprocess.run(["scanimage", *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError as e:
        raise escl.ScanError("Не знайдено scanimage: встановіть пакет sane-utils.") from e
    except subprocess.TimeoutExpired as e:
        raise escl.ScanError("scanimage не відповів вчасно.") from e


def _popen(args):
    return subprocess.Popen(["scanimage", *args], stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True, errors="replace")


def explain(stderr):
    """Зрозуміле повідомлення за текстом помилки scanimage."""
    low = (stderr or "").lower()
    if "busy" in low:
        return "Сканер зайнятий іншою програмою. Спробуйте за хвилину."
    if "permission" in low or "access" in low or "invalid argument" in low:
        return ("Немає доступу до сканера. Додайте себе до групи «scanner» "
                "(sudo usermod -aG scanner $USER) і перезайдіть у систему.")
    if "cover" in low:
        return "Відкрита кришка сканера."
    if "jam" in low:
        return "Застряг папір у сканері."
    if "out of documents" in low or "no docs" in low:
        return "У податчику закінчився папір."
    last = next((ln.strip() for ln in reversed((stderr or "").splitlines()) if ln.strip()), "")
    return f"Помилка SANE: {last}" if last else "Невідома помилка SANE."


# -------------------------------------------------------------- дані --
class SaneScanner:
    display = "USB (SANE)"

    def __init__(self, name, device):
        self.name = name
        self.device = device
        self.base_url = SANE_PREFIX + device
        self._modes = {}      # RGB24/Grayscale8/BlackAndWhite1 -> назва режиму SANE
        self._sources = {}    # SOURCE_* -> назва джерела SANE
        self._max_mm = (215.9, 297.0)

    def __repr__(self):
        return f"SaneScanner({self.name!r})"

    def capabilities(self, timeout=20):
        code, out, err = _run(["-d", self.device, "--help"], timeout=timeout)
        text = out + "\n" + err
        if "--mode" not in text and "--resolution" not in text:
            raise escl.ScanError(explain(err) if err else "Сканер не повідомив своїх параметрів.")
        return self._parse(text)

    def _parse(self, text):
        opts = parse_help(text)
        caps = escl.Capabilities(make_model=self.name)
        self._modes = {}
        for key, names in (("RGB24", COLOR_NAMES), ("Grayscale8", GRAY_NAMES), ("BlackAndWhite1", BW_NAMES)):
            for n in opts["modes"]:
                if n.lower() in names:
                    self._modes[key] = n
                    break
        if not self._modes:
            self._modes = {"RGB24": opts["modes"][0]} if opts["modes"] else {}
        self._sources = classify_sources(opts["sources"])
        self._max_mm = opts["max_mm"]
        width, height = (int(v / MM_PER_300TH) for v in self._max_mm)
        resolutions = opts["resolutions"] or list(DEFAULT_RESOLUTIONS)

        def source():
            return escl.SourceCaps(
                max_width=width, max_height=height, resolutions=list(resolutions),
                color_modes=list(self._modes) or ["RGB24"], formats=["image/jpeg", "image/png"])
        if self._sources:
            for key in self._sources:
                caps.sources[key] = source()
        else:
            caps.sources[escl.SOURCE_PLATEN] = source()    # драйвер без вибору джерела: скло
        return caps

    def scan_pages(self, settings, source_caps, cancel_event=None, on_page=None):
        return _scan(self, settings, source_caps, cancel_event, on_page)


# ----------------------------------------------------------- розбір --
def parse_help(text):
    """Параметри сканера з виводу ``scanimage --help``."""
    def values(opt):
        m = re.search(rf"^\s+{re.escape(opt)} ([^\[\n]+?)\s*(?:\[[^\]\n]*\])?\s*$", text, re.M)
        return [v.strip() for v in m.group(1).split("|") if v.strip()] if m else []

    resolutions = []
    m = re.search(r"^\s+--resolution ([^\[\n]+?)\s*(?:\[[^\]\n]*\])?\s*$", text, re.M)
    if m:
        spec = re.sub(r"\(.*?\)", "", m.group(1)).replace("dpi", "").strip()
        if ".." in spec:
            lo, hi = (int(float(x)) for x in spec.split("..", 1))
            resolutions = [d for d in escl.STANDARD_DPI if lo <= d <= hi]
        else:
            resolutions = sorted({int(float(x)) for x in spec.split("|") if re.fullmatch(r"[\d.]+", x.strip())})

    def max_mm(opt, default):
        m2 = re.search(rf"^\s+{opt} [\d.]+\.\.([\d.]+)mm", text, re.M)
        return float(m2.group(1)) if m2 else default
    return {"modes": values("--mode"), "sources": values("--source"), "resolutions": resolutions,
            "max_mm": (max_mm("-x", 215.9), max_mm("-y", 297.0))}


def classify_sources(names):
    """Назви джерел SANE -> {SOURCE_*: назва}."""
    out = {}
    for n in names:
        low = n.lower()
        if "duplex" in low:
            out.setdefault(escl.SOURCE_DUPLEX, n)
        elif any(w in low for w in ("adf", "feeder", "document feeder")):
            out.setdefault(escl.SOURCE_FEEDER, n)
        elif any(w in low for w in ("flatbed", "platen", "glass")):
            out.setdefault(escl.SOURCE_PLATEN, n)
    return out


# ----------------------------------------------------------- пошук --
def parse_devices(output):
    """Рядки ``пристрій|виробник|модель|тип`` -> [SaneScanner]."""
    found = []
    for line in output.splitlines():
        parts = line.strip().split("|")
        if len(parts) < 3 or not parts[0] or parts[0].startswith(SKIP_BACKENDS):
            continue
        dev, vendor, model = parts[0], parts[1], parts[2]
        name = " ".join(x for x in (vendor, model) if x) or dev
        found.append(SaneScanner(name, dev))
    return found


def discover():
    """USB-сканери, які бачить SANE -> [SaneScanner]. Порожньо без scanimage."""
    if not available():
        return []
    try:
        code, out, err = _run(["-f", "%d|%v|%m|%t%n"], timeout=30)
    except escl.ScanError as e:
        logger.info("SANE: %s", e)
        return []
    found = parse_devices(out)
    logger.info("SANE: знайдено сканерів %d", len(found))
    return found


# ---------------------------------------------------------- сканування --
def _fmt_for(color_mode):
    return ("png", "png") if color_mode == "BlackAndWhite1" else ("jpeg", "jpg")


def build_command(scanner, settings, source_caps, tmpdir):
    mode = scanner._modes.get(settings.color_mode) or next(iter(scanner._modes.values()), None)
    w300, h300 = escl.region_for(settings, source_caps)
    w_mm = min(int(w300 * MM_PER_300TH * 10) / 10, scanner._max_mm[0])   # вниз до 0,1 мм: не вилазимо за аркуш
    h_mm = min(int(h300 * MM_PER_300TH * 10) / 10, scanner._max_mm[1])
    fmt, ext = _fmt_for(settings.color_mode)
    args = ["-d", scanner.device]
    if mode:
        args += ["--mode", mode]
    args += ["--resolution", str(settings.dpi)]
    src = scanner._sources.get(settings.source)
    if src:
        args += ["--source", src]
    args += ["-l", "0", "-t", "0", "-x", f"{w_mm:.1f}", "-y", f"{h_mm:.1f}",
             f"--format={fmt}", f"--batch={os.path.join(tmpdir, 'page%d.' + ext)}", "--batch-start=1"]
    if settings.source == escl.SOURCE_PLATEN:
        args.append("--batch-count=1")
    return args, ext


def _scan(scanner, settings, source_caps, cancel_event, on_page):
    tmpdir = tempfile.mkdtemp(prefix="suviy-sane-")
    pages, emitted = [], 0
    try:
        args, ext = build_command(scanner, settings, source_caps, tmpdir)
        logger.info("SANE: scanimage %s", " ".join(args))
        proc = _popen(args)
        mime = "image/png" if ext == "png" else "image/jpeg"

        def collect(final):
            """Готові сторінки: усі, крім останньої (її ще може дописувати scanimage)."""
            nonlocal emitted
            files = sorted(glob.glob(os.path.join(tmpdir, f"page*.{ext}")),
                           key=lambda p: int(re.findall(r"(\d+)\.", os.path.basename(p))[0]))
            ready = files if final else files[:-1]
            for path in ready[emitted:]:
                with open(path, "rb") as f:
                    data = f.read()
                if not data:
                    continue
                pages.append((data, mime))
                emitted += 1
                logger.info("SANE: отримано сторінку %d (%d байт)", len(pages), len(data))
                if on_page:
                    on_page(data, mime, len(pages))

        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                break
            collect(False)
            time.sleep(0.3)
        try:
            err = proc.communicate(timeout=10)[1] or ""
        except subprocess.TimeoutExpired:
            proc.kill()
            err = ""
        collect(True)
        cancelled = cancel_event is not None and cancel_event.is_set()
        code = proc.returncode
        if code not in (0, EXIT_NO_DOCS) and not cancelled:
            raise escl.ScanError(explain(err))
        if not pages and not cancelled:
            raise escl.ScanError("Сканер не віддав жодної сторінки. Перевірте, чи покладено документ.")
        return pages
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

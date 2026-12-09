"""Журнал роботи й аварій.

Збірка Windows запускається без консолі (--windowed), тому, коли процес
"вилітає" через помилку в нативній бібліотеці (CTranslate2, OpenMP, Qt),
користувач не бачить жодного повідомлення. Тут:

  * звичайний журнал у ``<тека даних>/logs/suviy.log`` (ротація);
  * faulthandler пише в ``crash.log`` трасування, якщо процес упав через
    segfault / abort (у тому числі зі всіх потоків);
  * необроблені винятки (головний потік і робочі потоки) теж потрапляють у журнал.
"""
import faulthandler
import logging
import logging.handlers
import os
import sys
import threading

_crash_file = None  # тримаємо відкритим, поки живе процес
logger = logging.getLogger("suviy")


def user_data_dir():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "Suviy")


def log_dir():
    return os.path.join(user_data_dir(), "logs")


def setup():
    """Вмикає журнал і перехоплення аварій. Безпечно викликати повторно."""
    global _crash_file
    if _crash_file is not None:
        return log_dir()
    try:
        d = log_dir()
        os.makedirs(d, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            os.path.join(d, "suviy.log"), maxBytes=1_000_000,
            backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(threadName)s] %(levelname)s %(message)s"))
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)

        _crash_file = open(os.path.join(d, "crash.log"), "a", encoding="utf-8")
        _crash_file.write(f"\n=== запуск, pid {os.getpid()} ===\n")
        _crash_file.flush()
        faulthandler.enable(file=_crash_file, all_threads=True)

        def _excepthook(tp, val, tb):
            logger.error("Необроблений виняток", exc_info=(tp, val, tb))
            sys.__excepthook__(tp, val, tb)

        def _thread_hook(args):
            logger.error("Виняток у потоці %s", getattr(args.thread, "name", "?"),
                         exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

        sys.excepthook = _excepthook
        threading.excepthook = _thread_hook
        logger.info("Запуск, Python %s, платформа %s", sys.version.split()[0], sys.platform)
        logger.info("Процесор: %s", cpu_text())
        logger.info("VC++ runtime: %s", vc_runtime_text())
        return d
    except Exception:
        return None  # журнал не критичний - програма працює й без нього


def cpu_text():
    """Назва процесора й підтримка AVX/AVX2/AVX512 - для діагностики аварій нативних бібліотек."""
    name, feats = "?", []
    try:
        if sys.platform == "win32":
            import ctypes
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                name = str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
            present = ctypes.windll.kernel32.IsProcessorFeaturePresent
            for label, num in (("SSE4.2", 38), ("AVX", 39), ("AVX2", 40), ("AVX512F", 41)):
                if present(num):
                    feats.append(label)
        else:
            with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
                text = f.read()
            for line in text.splitlines():
                if line.lower().startswith("model name"):
                    name = line.split(":", 1)[1].strip()
                    break
            flags = next((ln for ln in text.splitlines() if ln.startswith("flags")), "").split()
            feats = [lab for lab, fl in (("SSE4.2", "sse4_2"), ("AVX", "avx"), ("AVX2", "avx2"),
                                         ("AVX512F", "avx512f")) if fl in flags]
    except Exception:
        pass
    return f"{name}, ядер {os.cpu_count()}, набори інструкцій: {', '.join(feats) or 'невідомо'}"


def _file_version(path):
    """Версія файлу Windows (напр. 14.44.35211.0) або None."""
    import ctypes
    from ctypes import wintypes
    ver = ctypes.windll.version
    size = ver.GetFileVersionInfoSizeW(path, None)
    if not size:
        return None
    buf = ctypes.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(path, 0, size, buf):
        return None
    ptr, ln = ctypes.c_void_p(), wintypes.UINT()
    if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln)) or ln.value < 52:
        return None
    ms, ls = ctypes.c_uint32.from_address(ptr.value + 8).value, ctypes.c_uint32.from_address(ptr.value + 12).value
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


def vc_runtime_text():
    """Версії msvcp140.dll (системна й з теки програми) - старий runtime валить CTranslate2."""
    if sys.platform != "win32":
        return "н/д"
    try:
        import ctypes
        places = [("система", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32"))]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            places.append(("програма", meipass))
        out = []
        for label, d in places:
            v = _file_version(os.path.join(d, "msvcp140.dll"))
            out.append(f"{label}: {v or 'немає'}")
        buf = ctypes.create_unicode_buffer(520)
        h = ctypes.windll.kernel32.GetModuleHandleW("msvcp140.dll")
        if h and ctypes.windll.kernel32.GetModuleFileNameW(h, buf, 520):
            out.append(f"завантажено: {buf.value}")
        return "; ".join(out)
    except Exception as e:
        return f"помилка: {e}"


def hide_console():
    """Закриває випадкове консольне вікно (його може відкрити нативна бібліотека) у збірці Windows."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    try:
        import ctypes
        if ctypes.windll.kernel32.GetConsoleWindow():
            ctypes.windll.kernel32.FreeConsole()
    except Exception:
        pass


def memory_status():
    """(RSS процесу, вільна пам'ять системи) у МБ або None, якщо не вдалося."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class MEMSTAT(ctypes.Structure):
                _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            ms = MEMSTAT()
            ms.dwLength = ctypes.sizeof(ms)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            pmc = PMC()
            pmc.cb = ctypes.sizeof(pmc)
            h = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
            return pmc.WorkingSetSize // 1048576, ms.ullAvailPhys // 1048576
        rss = avail = None
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1]) // 1024
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    avail = int(line.split()[1]) // 1024
        return (rss, avail) if rss is not None and avail is not None else None
    except Exception:
        return None


def total_memory_mb():
    """Загальний обсяг оперативної пам'яті в МБ або None."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MEMSTAT(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = MEMSTAT()
            ms.dwLength = ctypes.sizeof(ms)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            return int(ms.ullTotalPhys // 1048576) or None
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except Exception:
        pass
    return None


def memory_text():
    m = memory_status()
    return f"RSS {m[0]} МБ, вільно {m[1]} МБ" if m else "пам'ять: н/д"

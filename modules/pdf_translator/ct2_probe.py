"""Безпечне завантаження моделі CTranslate2: пробний запуск в окремому процесі.

Проблема: на деяких комп'ютерах Windows CTranslate2 аварійно завершує процес
(`Windows fatal exception: access violation`) просто під час створення
`Translator` - програма зникає без жодного повідомлення. Такий збій не можна
перехопити в Python, але його можна пережити в ДОЧІРНЬОМУ процесі.

Тому перед першим завантаженням ми пробуємо створити Translator у дочірньому
процесі з набором налаштувань - від звичайних до найобережніших:

    int8 / усі потоки  ->  int8 / 1 потік  ->  int8_float32 / 1  ->  float32 / 1

Перший варіант, що не впав, запам'ятовується (для цієї моделі та версії
CTranslate2) і використовується в основному процесі. Якщо впали всі, користувач
отримує зрозуміле повідомлення з кодами завершення замість раптового зникнення.
Права адміністратора не потрібні.
"""
import faulthandler
import logging
import os
import subprocess
import sys
import tempfile

logger = logging.getLogger("suviy")

CACHE_KEY = "translate/ct2_config"
PROBE_FLAG = "--ct2-probe"
# (compute_type, потоків; None = типова кількість, ISA; "GENERIC" = без оптимізованих ядер)
LADDER = [("int8", None, ""), ("int8", 1, ""), ("int8_float32", 1, ""), ("float32", 1, ""),
          ("int8", 1, "GENERIC"), ("float32", 1, "GENERIC")]
ISA_ENV = "CT2_FORCE_CPU_ISA"
PROBE_TIMEOUT = 240           # повільні диски: читання моделі може тривати хвилину-дві
FLOAT32_MIN_FREE_MB = 3500


# ------------------------------------------------------------ дочірній процес --
def child_main(argv):
    """Точка входу дочірнього процесу: --ct2-probe <каталог моделі> <тип> <потоки> <файл звіту>."""
    model_dir, compute_type, threads, out_path = argv[0], argv[1], int(argv[2]), argv[3]
    out = open(out_path, "w", encoding="utf-8")
    faulthandler.enable(file=out, all_threads=True)      # при аварії трасування лишається у файлі
    try:
        out.write("stage: import ctranslate2\n")
        out.flush()
        import ctranslate2
        from modules.common.crashlog import vc_runtime_text
        out.write(f"stage: VC++ runtime: {vc_runtime_text()}\n")
        out.write(f"stage: ctranslate2 {getattr(ctranslate2, '__version__', '?')}, ISA {os.environ.get(ISA_ENV, 'auto')}\n"
                  "stage: створення Translator\n")
        out.flush()

        from modules.pdf_translator.nllb import ascii_safe_dir
        tr = ctranslate2.Translator(
            ascii_safe_dir(model_dir), device="cpu", compute_type=compute_type,
            inter_threads=1, intra_threads=threads)
        tr.translate_batch([["eng_Latn", "▁a", "</s>"]], target_prefix=[["ukr_Cyrl"]],
                           max_decoding_length=8)
        out.write("OK\n")
        out.flush()
        return 0
    except Exception as e:                                   # звичайна помилка, не аварія
        out.write(f"ERROR {type(e).__name__}: {e}\n")
        out.flush()
        return 2


# ----------------------------------------------------------- батьківський бік --
def _hex(code):
    return f"0x{code & 0xFFFFFFFF:08X}"


def _describe_exit(code):
    known = {0xC0000005: "access violation", 0xC000001D: "недопустима інструкція процесора",
             0xC0000409: "аварійне завершення (stack/heap)", 0xC00000FD: "переповнення стеку",
             0xC0000135: "не знайдено DLL", 0xC0000142: "помилка ініціалізації DLL"}
    return known.get(code & 0xFFFFFFFF, "")


def _child_command(model_dir, compute_type, threads, out_path):
    args = [PROBE_FLAG, model_dir, compute_type, str(threads), out_path]
    if getattr(sys, "frozen", False):
        return [sys.executable] + args
    main_py = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "main.py")
    return [sys.executable, main_py] + args


def apply_isa(isa):
    """Застосовує вибраний ISA до цього процесу (до створення Translator)."""
    if isa:
        os.environ[ISA_ENV] = isa


def run_child(model_dir, compute_type, threads, isa="", timeout=PROBE_TIMEOUT):
    """Один пробний запуск -> (код завершення, текст звіту дочірнього процесу)."""
    fd, out_path = tempfile.mkstemp(prefix="suviy-ct2-", suffix=".txt")
    os.close(fd)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            _child_command(model_dir, compute_type, threads, out_path),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=timeout, creationflags=flags,
            env={**os.environ, **({ISA_ENV: isa} if isa else {})})
        code = proc.returncode
    except subprocess.TimeoutExpired:
        code = -1
    except OSError as e:
        return -2, f"не вдалося запустити пробний процес: {e}"
    try:
        with open(out_path, encoding="utf-8", errors="replace") as f:
            report = f.read().strip()
    except OSError:
        report = ""
    try:
        os.remove(out_path)
    except OSError:
        pass
    return code, report


def _cache_id(model_dir, spec_id):
    try:
        import ctranslate2
        ver = getattr(ctranslate2, "__version__", "?")
    except Exception:
        ver = "?"
    try:
        stamp = int(os.path.getmtime(os.path.join(model_dir, "model.bin")))
    except OSError:
        stamp = 0
    return f"{spec_id}|{ver}|{stamp}"


def choose_config(model_dir, spec_id, default_threads, settings, free_mb=None, runner=run_child):
    """-> (compute_type, threads). Піднімає RuntimeError, якщо жоден варіант не працює."""
    cid = _cache_id(model_dir, spec_id)
    cached = str(settings.value(CACHE_KEY, "") or "").split("|")
    if len(cached) == 6 and "|".join(cached[:3]) == cid:
        apply_isa(cached[5])
        return cached[3], int(cached[4])

    attempts = []
    for compute_type, threads, isa in LADDER:
        t = threads or default_threads
        label = f"{compute_type}/{t}" + (f"/{isa}" if isa else "")
        if compute_type == "float32" and free_mb is not None and free_mb < FLOAT32_MIN_FREE_MB:
            attempts.append(f"{label}: пропущено (мало вільної пам'яті)")
            continue
        code, report = runner(model_dir, compute_type, t, isa)
        logger.info("Пробне завантаження моделі: %s -> код %s (%s) %s",
                    label, _hex(code), _describe_exit(code) or "-", report[-900:])
        if code == 0 and report.endswith("OK"):
            settings.setValue(CACHE_KEY, f"{cid}|{compute_type}|{t}|{isa}")
            apply_isa(isa)
            return compute_type, t
        reason = _describe_exit(code) or (report.splitlines()[-1] if report else f"код {_hex(code)}")
        attempts.append(f"{label}: {reason}")
    raise RuntimeError(
        "Модель перекладу не вдалося завантажити жодним способом: " + "; ".join(attempts)
        + ". Бібліотека перекладу (CTranslate2) аварійно завершується на цьому "
        "комп'ютері. Спробуйте: встановити «Microsoft Visual C++ Redistributable 2015-2022 x64» "
        "(на ПК без прав адміністратора - попросіть адміністратора), перезавантажити модель у "
        "Налаштуваннях і надіслати розробнику файли з теки журналів.")

import pytest

from modules.pdf_translator import ct2_probe


class FakeSettings(dict):
    def value(self, k, d=None):
        return self.get(k, d)

    def setValue(self, k, v):
        self[k] = v


def _runner(results, calls):
    def run(model_dir, compute_type, threads, isa="", timeout=0):
        calls.append((compute_type, threads, isa))
        return results.pop(0)
    return run


def test_first_working_config_is_used_and_cached(tmp_path):
    s, calls = FakeSettings(), []
    r = _runner([(0, "OK")], calls)
    assert ct2_probe.choose_config(str(tmp_path), "m", 4, s, runner=r) == ("int8", 4)
    # вдруге пробного запуску немає - береться з кешу
    assert ct2_probe.choose_config(str(tmp_path), "m", 4, s, runner=_runner([], calls)) == ("int8", 4)
    assert calls == [("int8", 4, "")]


def test_crash_falls_through_to_safer_config(tmp_path):
    s, calls = FakeSettings(), []
    r = _runner([(0xC0000005, ""), (0xC0000005, ""), (0, "OK")], calls)
    assert ct2_probe.choose_config(str(tmp_path), "m", 4, s, runner=r) == ("int8_float32", 1)
    assert calls == [("int8", 4, ""), ("int8", 1, ""), ("int8_float32", 1, "")]


def test_all_failed_gives_clear_message(tmp_path):
    s = FakeSettings()
    r = _runner([(0xC0000005, ""), (0xC000001D, ""), (2, "ERROR RuntimeError: bad"), (0xC0000005, ""), (0xC0000005, ""), (0xC0000005, "")], [])
    with pytest.raises(RuntimeError) as e:
        ct2_probe.choose_config(str(tmp_path), "m", 4, s, free_mb=8000, runner=r)
    msg = str(e.value)
    assert "access violation" in msg and "недопустима інструкція" in msg and "Redistributable" in msg
    assert not s                                  # невдалий результат не кешується


def test_float32_skipped_when_low_memory(tmp_path):
    s, calls = FakeSettings(), []
    r = _runner([(1, ""), (1, ""), (1, ""), (1, "")], calls)
    with pytest.raises(RuntimeError) as e:
        ct2_probe.choose_config(str(tmp_path), "m", 4, s, free_mb=1000, runner=r)
    assert not [c for c in calls if c[0] == "float32"] and "мало вільної пам'яті" in str(e.value)


def test_cache_invalidated_when_model_changes(tmp_path):
    (tmp_path / "model.bin").write_bytes(b"x")
    s, calls = FakeSettings(), []
    ct2_probe.choose_config(str(tmp_path), "m", 2, s, runner=_runner([(0, "OK")], calls))
    import os
    os.utime(tmp_path / "model.bin", (1, 1))     # модель замінено
    ct2_probe.choose_config(str(tmp_path), "m", 2, s, runner=_runner([(0, "OK")], calls))
    assert len(calls) == 2


def test_real_child_process_reports_error_not_crash(tmp_path):
    """Справжній дочірній процес на неіснуючій моделі: звичайна помилка (код 2), без зависання."""
    pytest.importorskip("ctranslate2")
    code, report = ct2_probe.run_child(str(tmp_path / "nope"), "int8", 1, timeout=120)
    assert code == 2 and "ERROR" in report


def test_describe_exit_codes():
    assert ct2_probe._describe_exit(0xC0000005) == "access violation"
    assert ct2_probe._describe_exit(-1073741819) == "access violation"   # той самий код зі знаком


def test_generic_isa_is_last_resort_and_applied(tmp_path, monkeypatch):
    monkeypatch.delenv("CT2_FORCE_CPU_ISA", raising=False)
    s, calls = FakeSettings(), []
    r = _runner([(0xC0000005, "")] * 4 + [(0, "OK")], calls)
    assert ct2_probe.choose_config(str(tmp_path), "m", 4, s, runner=r) == ("int8", 1)
    assert calls[-1] == ("int8", 1, "GENERIC")
    import os
    assert os.environ["CT2_FORCE_CPU_ISA"] == "GENERIC"
    monkeypatch.delenv("CT2_FORCE_CPU_ISA")
    ct2_probe.choose_config(str(tmp_path), "m", 4, s, runner=_runner([], calls))   # з кешу
    assert os.environ["CT2_FORCE_CPU_ISA"] == "GENERIC"
    monkeypatch.delenv("CT2_FORCE_CPU_ISA")

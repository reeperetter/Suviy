"""Запуск зовнішніх програм зі збірки PyInstaller на Linux.

Завантажувач PyInstaller підставляє в LD_LIBRARY_PATH теку ``_internal`` із
вбудованими бібліотеками (libstdc++, libssl тощо). Системні програми
(LibreOffice, Tesseract), які ми запускаємо як підпроцеси, успадковують цю
змінну й падають із помилкою на кшталт
``version `GLIBCXX_3.4.31' not found``, бо підхоплюють НАШУ, старішу
бібліотеку замість власної. Тому підпроцесам повертаємо оригінальне
значення змінної (PyInstaller зберігає його як LD_LIBRARY_PATH_ORIG).
"""
import os
import subprocess
import sys


def clean_env(env=None):
    env = dict(os.environ if env is None else env)
    orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig is not None:
        env["LD_LIBRARY_PATH"] = orig
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def install():
    """У "замороженій" збірці на Linux: підпроцеси без явного env отримують
    очищене середовище. Безпечно викликати повторно."""
    if not (getattr(sys, "frozen", False) and sys.platform.startswith("linux")):
        return False
    if getattr(subprocess.Popen, "_pdfmanager_patched", False):
        return True
    original = subprocess.Popen.__init__

    def patched(self, *args, **kwargs):
        if kwargs.get("env") is None:
            kwargs["env"] = clean_env()
        original(self, *args, **kwargs)

    subprocess.Popen.__init__ = patched
    subprocess.Popen._pdfmanager_patched = True
    return True

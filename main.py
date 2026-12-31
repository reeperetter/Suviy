# ruff: noqa: E402
import os
import sys

# Дві копії OpenMP-рантайму в одному процесі (ctranslate2 і інші бібліотеки)
# на Windows можуть аварійно завершити програму ("OMP: Error #15").
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
# Попередження OpenMP ("Cannot form a team...") у збірці без консолі відкривають чорне вікно.
os.environ.setdefault("KMP_WARNINGS", "0")
# Після паралельної ділянки потоки OpenMP не "крутяться" в очікуванні (за замовчуванням ~200 мс):
# на Windows це з'їдає ядра, і інтерфейс підвисає, поки йде переклад чи розпізнавання.
os.environ.setdefault("KMP_BLOCKTIME", "0")

# Пробний запуск CTranslate2 в окремому процесі (захист від аварій моделі): без Qt і журналу.
if len(sys.argv) > 1 and sys.argv[1] == "--ct2-probe":
    from modules.pdf_translator.ct2_probe import child_main
    sys.exit(child_main(sys.argv[2:]))

# Дані зі старої назви (PDF Manager) переносимо ДО створення нових тек і журналу.
from modules.common import migrate
migrate.migrate_all()

from modules.common import crashlog
crashlog.setup()
from modules.common import extproc
extproc.install()

from PyQt5 import QtCore, QtGui, QtWidgets

from hub_window import MainHubWindow
from modules.common import desktop_integration, single_instance
from modules.common.settings import app_settings
from ui_icons import create_vector_icon
from theme import apply_theme, install_wheel_guard, COLORS

# Шлях до файлу береться відносно __file__ цього модуля (а не поточної
# робочої теки) - такий самий підхід, що й у pdf_pipeline.py для
# DejaVuSans.ttf. PyInstaller у режимі --onedir відтворює цю ж структуру
# файлів усередині dist/Suviy/_internal/, тож шлях лишається
# правильним і в зібраному додатку (за умови, що Suviy.ico
# додається через --add-data у build.yml - це вже зроблено).
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
APP_ICON_PATH = os.path.join(SCRIPT_DIR, "Suviy.ico")
APP_ICON_PNG = os.path.join(SCRIPT_DIR, "Suviy.png")


def load_app_icon():
    """
    Іконка самого додатка (та, що видно у провіднику/на панелі задач/на
    стільниці) - береться з Suviy.ico в корені проєкту. Якщо файл
    раптом відсутній (наприклад, хтось випадково прибрав його локально
    або забув --add-data у build.yml), не падаємо, а повертаємось до
    попередньої векторної іконки, щоб застосунок все одно запускався.
    """
    for path in (APP_ICON_PATH, APP_ICON_PNG):   # .ico, а якщо Qt не читає - PNG
        if os.path.isfile(path):
            icon = QtGui.QIcon(path)
            if not icon.isNull():
                return icon
    return create_vector_icon("ocr", color=COLORS["accent"], size=64)


def offer_desktop_integration(window):
    """AppImage сам себе не реєструє в системі: пропонуємо ярлик з іконкою (раз)."""
    exe = desktop_integration.appimage_path()
    if not exe:
        return
    settings = app_settings()
    try:
        if desktop_integration.is_integrated():
            if not desktop_integration.is_integrated(exe):      # файл перенесли - оновлюємо мовчки
                desktop_integration.integrate(exe)
            return
        if str(settings.value("desktop/integration_asked", False)).lower() in ("true", "1"):
            return
        settings.setValue("desktop/integration_asked", True)
        answer = QtWidgets.QMessageBox.question(
            window, "Ярлик програми",
            "Додати Suviy в меню програм (з іконкою)?\n\n"
            "Без цього система показує стандартну іконку на панелі задач. "
            "Створюється лише ярлик у вашій домашній теці; прибрати його можна "
            "в Налаштуваннях або видаленням файлу suviy.desktop.")
        if answer == QtWidgets.QMessageBox.Yes:
            desktop_integration.integrate(exe)
    except Exception:
        crashlog.logger.exception("Інтеграція з робочим столом")


def main():
    app = QtWidgets.QApplication(sys.argv)
    open_paths = single_instance.paths_from_argv(sys.argv[1:])
    crashlog.logger.info("Аргументи запуску: %r -> файли для відкриття: %r", sys.argv[1:], open_paths)
    if open_paths and single_instance.send_to_running(open_paths):
        crashlog.logger.info("Файл передано працюючій копії, цей процес завершується")
        return                      # файл відкриє вже запущена копія
    if sys.platform.startswith("linux"):
        # Wayland зіставляє вікно з ярликом (.desktop) за цим іменем -> правильна іконка.
        app.setDesktopFileName(desktop_integration.APP_ID)
    apply_theme(app)
    install_wheel_guard(app)

    app_icon = load_app_icon()
    app.setWindowIcon(app_icon)

    window = MainHubWindow()
    # Іконку також виставляємо напряму головному вікну - на Windows саме
    # іконка топлевел-вікна (а не лише QApplication) використовується
    # для кнопки на панелі задач.
    window.setWindowIcon(app_icon)
    window.show_initial()
    # Тиха перевірка оновлень при запуску (не частіше за раз на годину; можна вимкнути в налаштуваннях):
    # лише сповіщення, без жодних дій без згоди користувача.
    QtCore.QTimer.singleShot(2500, window.updater.check)
    QtCore.QTimer.singleShot(800, lambda: offer_desktop_integration(window))
    server = single_instance.OpenServer(app)
    server.paths_received.connect(window.open_paths)
    if open_paths:                  # програма за замовчуванням для PDF / «Відкрити за допомогою»
        QtCore.QTimer.singleShot(0, lambda: window.open_paths(open_paths))

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()

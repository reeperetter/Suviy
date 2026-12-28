"""
theme.py
========
Єдине джерело правди для кольорової схеми та стилів усього застосунку
Suviy. Мета - щоб усі вікна (хаб, OCR/Переклад, Обрізка,
Стиснення, і будь-який новий модуль у майбутньому) виглядали
однаково, без "розповзання" кольорів по файлах.

ПРАВИЛА ДЛЯ БУДЬ-ЯКОГО НОВОГО МОДУЛЯ/ВІКНА
--------------------------------------------
1. НЕ хардкодь кольори (background-color: #xxxxxx, QColor(r, g, b))
   у файлах окремих модулів. Замість цього:

     - Для кнопок - став готовий objectName, стиль підтягнеться сам:
         btn.setObjectName("BtnPrimary")    - головна дія (зелений)
         btn.setObjectName("BtnDanger")     - деструктивна дія (червоний)
         btn.setObjectName("BtnSecondary")  - другорядна дія (сіро-брунатний)
       Звичайний QPushButton без objectName вже стилізований базово -
       додаткового setStyleSheet на кнопку не потрібно.

     - Для приглушеного дрібного тексту (підказки, примітки) -
         label.setObjectName("MutedLabel")

     - Для областей попереднього перегляду сторінки PDF
       (QGraphicsView / QLabel з рендером сторінки) -
         view.setObjectName("PagePreview")

     - Якщо потрібен колір для ручного малювання (QPainter,
       QGraphicsScene, рамки виділення тощо) - бери його з COLORS
       нижче або через accent_qcolor(), а не пиши новий hex.

2. Іконки - лише через ui_icons.create_vector_icon(...). Не малюй
   нових пікторграм вручну всередині окремого модуля.

3. apply_theme(app) викликається ОДИН РАЗ на рівні QApplication -
   у main.py, одразу після створення додатка, і (для можливості
   окремого запуску модуля під час розробки) у блоці
   `if __name__ == "__main__":` кожного модуля. Самі вікна/віджети
   НЕ повинні викликати self.setStyleSheet(...) з власною палітрою.

Якщо додаєш новий модуль - подивись на modules/pdf_compressor як на
приклад "чистого" модуля: жодного власного кольору, усе бере
глобальний стиль звідси.
"""

from PyQt5 import QtCore, QtWidgets
from PyQt5.QtGui import QColor

# ---------------------------------------------------------------------
# Палітра. Тепла бежево-коричнева схема з акцентом на цеглясто-брунатний.
# ---------------------------------------------------------------------
COLORS = {
    "bg": "#D9D2C9",
    "sidebar_bg": "#C8C0B5",
    "sidebar_border": "#B0A79A",
    "sidebar_hover": "#B8AEA2",
    "sidebar_active": "#A89B8C",

    "panel_bg": "#E2DBD2",
    "panel_border": "#BEB5A8",

    "input_bg": "#EAE4DC",
    "input_text": "#1A1512",

    "text": "#2C2621",
    "text_strong": "#1A1512",
    "text_heading": "#403831",
    "text_muted": "#5C534A",
    "text_faint": "#786F66",
    "text_on_accent": "#FFFFFF",

    "accent": "#8C4A1B",
    "accent_dark": "#6E3813",

    "success": "#2E7D32",
    "success_hover": "#388E3C",
    "success_pressed": "#1B5E20",
    "success_disabled_bg": "#A5D6A7",
    "success_disabled_text": "#E8F5E9",
    "success_disabled_border": "#81C784",

    "danger": "#B85C5C",
    "danger_hover": "#C76B6B",
    "danger_border": "#A04B4B",

    "secondary": "#6E6359",
    "secondary_hover": "#7E7267",
    "secondary_border": "#5A5148",

    "progress_chunk": "#B08259",

    "preview_bg": "#d0d0d0",
    "preview_border": "#cccccc",

    "border_hover": "#9E9486",
    "border_strong": "#8C7B70",
    "disabled_text": "#8C837A",
    "check_bg": "#F5F0EB",
}

LIGHT_COLORS = dict(COLORS)

# Темна схема: той самий теплий коричневий відтінок, але на темному тлі.
DARK_COLORS = {
    "bg": "#27221E",
    "sidebar_bg": "#1E1A17",
    "sidebar_border": "#3A332D",
    "sidebar_hover": "#322B26",
    "sidebar_active": "#473D35",

    "panel_bg": "#2E2824",
    "panel_border": "#463E37",

    "input_bg": "#37302A",
    "input_text": "#F0E8DE",

    "text": "#E4DBD0",
    "text_strong": "#F6EFE6",
    "text_heading": "#D8CDC0",
    "text_muted": "#B3A89B",
    "text_faint": "#8F8478",
    "text_on_accent": "#FFFFFF",

    "accent": "#B96A2E",
    "accent_dark": "#D88343",

    "success": "#2E7D32",
    "success_hover": "#388E3C",
    "success_pressed": "#1B5E20",
    "success_disabled_bg": "#2F4A31",
    "success_disabled_text": "#7E9A80",
    "success_disabled_border": "#3C5A3E",

    "danger": "#A94F4F",
    "danger_hover": "#BC6060",
    "danger_border": "#8C3F3F",

    "secondary": "#5A5048",
    "secondary_hover": "#6C6157",
    "secondary_border": "#4A4139",

    "progress_chunk": "#B96A2E",

    "preview_bg": "#3A3530",
    "preview_border": "#4A433C",

    "border_hover": "#7A6E62",
    "border_strong": "#6E6257",
    "disabled_text": "#7C7167",
    "check_bg": "#2A2420",
}


# Кольори категорій дій: за ними кнопки згруповані за призначенням.
CATEGORY_COLORS = {
    "pages": "#3A6EA5",    # сторінки: об'єднати, розділити, повернути
    "format": "#2F8089",   # вигляд і формат: обрізати, стиснути, конвертувати
    "text": "#7B4B94",     # текст: редагувати, розпізнати, перекласти
    "output": "#B0652A",   # вивід: друк
}
LIGHT_CATEGORY = dict(CATEGORY_COLORS)
DARK_CATEGORY = {"pages": "#5B93D1", "format": "#4DB0BB", "text": "#A877C2", "output": "#D8884A"}


def accent_qcolor(alpha=255):
    """QColor фірмового акцентного кольору - для ручного малювання
    (QPainter, QGraphicsScene, рамки виділення тощо), щоб модулі не
    хардкодили власний RGB."""
    c = QColor(COLORS["accent"])
    c.setAlpha(alpha)
    return c


def build_stylesheet():
    """Таблиця стилів за поточними значеннями COLORS / CATEGORY_COLORS."""
    return f"""
    QMainWindow, QWidget, QDialog {{
        background-color: {COLORS['bg']};
        color: {COLORS['text']};
        font-family: 'Segoe UI', Arial, sans-serif;
    }}

    /* ---- Бічна панель ---- */
    QFrame#Sidebar {{
        background-color: {COLORS['sidebar_bg']};
        border-right: 1px solid {COLORS['sidebar_border']};
    }}
    QLabel#SidebarTitle {{
        font-size: 20px;
        font-weight: bold;
        color: {COLORS['accent']};
        background: transparent;
    }}
    QLabel#SidebarSubtitle {{
        font-size: 11px;
        color: {COLORS['text_muted']};
        background: transparent;
    }}
    QLabel#VersionLabel {{
        font-size: 10px;
        color: {COLORS['text_faint']};
        background: transparent;
    }}

    QPushButton#NavButton {{
        background-color: transparent;
        color: {COLORS['text_heading']};
        border: none;
        border-radius: 8px;
        padding: 12px 16px;
        text-align: left;
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton#NavButton:hover {{
        background-color: {COLORS['sidebar_hover']};
        color: {COLORS['text_strong']};
    }}
    QPushButton#NavButton:checked {{
        background-color: {COLORS['sidebar_active']};
        color: #FFFFFF;
        font-weight: bold;
        border-left: 4px solid {COLORS['accent']};
    }}

    /* ---- Групування ---- */
    QGroupBox {{
        background-color: {COLORS['panel_bg']};
        border: 1px solid {COLORS['panel_border']};
        border-radius: 8px;
        margin-top: 10px;
        padding-top: 12px;
        font-weight: bold;
        color: {COLORS['text_heading']};
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        subcontrol-position: top left;
        padding: 0 6px;
        left: 10px;
        background-color: {COLORS['panel_bg']};
        color: {COLORS['accent']};
    }}

    /* ---- Звичайні кнопки ---- */
    QPushButton {{
        background-color: {COLORS['sidebar_bg']};
        color: {COLORS['text']};
        border: 1px solid {COLORS['sidebar_border']};
        border-radius: 6px;
        padding: 6px 12px;
        font-size: 12px;
        font-weight: 500;
    }}
    QPushButton:hover {{
        background-color: {COLORS['sidebar_hover']};
        border-color: {COLORS['border_hover']};
    }}
    QPushButton:pressed {{
        background-color: {COLORS['sidebar_active']};
        color: #FFFFFF;
        border-color: {COLORS['accent']};
    }}
    QPushButton:disabled {{
        background-color: {COLORS['bg']};
        color: {COLORS['disabled_text']};
        border-color: {COLORS['sidebar_bg']};
    }}

    QPushButton#BtnPrimary {{
        background-color: {COLORS['success']};
        color: {COLORS['text_on_accent']};
        font-weight: bold;
        font-size: 13px;
        padding: 10px;
        border: 1px solid {COLORS['success_pressed']};
        border-radius: 6px;
    }}
    QPushButton#BtnPrimary:hover {{
        background-color: {COLORS['success_hover']};
    }}
    QPushButton#BtnPrimary:pressed {{
        background-color: {COLORS['success_pressed']};
    }}
    QPushButton#BtnPrimary:disabled {{
        background-color: {COLORS['success_disabled_bg']};
        color: {COLORS['success_disabled_text']};
        border-color: {COLORS['success_disabled_border']};
    }}

    QPushButton#BtnDanger {{
        background-color: {COLORS['danger']};
        color: {COLORS['text_on_accent']};
        font-weight: 500;
        padding: 8px;
        border: 1px solid {COLORS['danger_border']};
    }}
    QPushButton#BtnDanger:hover {{
        background-color: {COLORS['danger_hover']};
    }}

    QPushButton#BtnSecondary {{
        background-color: {COLORS['secondary']};
        color: {COLORS['text_on_accent']};
        font-weight: 500;
        padding: 8px;
        border: 1px solid {COLORS['secondary_border']};
    }}
    QPushButton#BtnSecondary:hover {{
        background-color: {COLORS['secondary_hover']};
    }}
    QPushButton#BtnSecondary:checked {{
        background-color: {COLORS['accent']};
        border: 2px solid {COLORS['accent_dark']};
    }}
    QPushButton#BtnSecondary:disabled {{
        background-color: {COLORS['secondary_border']};
        color: {COLORS['input_bg']};
    }}
    QScrollBar:vertical {{ background: {COLORS['panel_bg']}; width: 12px; margin: 0; }}
    QScrollBar:horizontal {{ background: {COLORS['panel_bg']}; height: 12px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: {COLORS['secondary']}; min-height: 28px; border-radius: 5px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {COLORS['secondary']}; min-width: 28px; border-radius: 5px; margin: 2px; }}
    QScrollBar::handle:hover {{ background: {COLORS['secondary_hover']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; background: none; border: none; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
    QFrame#TopBar {{
        background-color: {COLORS['panel_bg']};
        border-bottom: 1px solid {COLORS['panel_border']};
    }}
    QFrame#Ribbon {{
        background-color: {COLORS['panel_bg']};
        border-bottom: 1px solid {COLORS['panel_border']};
    }}
    QPushButton#RibbonTab {{
        background: transparent;
        color: {COLORS['text_muted']};
        border: none;
        border-bottom: 3px solid transparent;
        border-radius: 0;
        padding: 6px 16px;
        font-weight: 700;
    }}
    QPushButton#RibbonTab:hover {{ color: {COLORS['text_strong']}; }}
    QPushButton#RibbonTab:checked {{
        color: {COLORS['accent']};
        border-bottom: 3px solid {COLORS['accent']};
    }}
    QTabBar#DocTabs::tab {{
        background: {COLORS['input_bg']};
        color: {COLORS['text_muted']};
        border: 1px solid {COLORS['panel_border']};
        border-bottom: none;
        border-top-left-radius: 6px;
        border-top-right-radius: 6px;
        padding: 5px 12px;
        margin-right: 2px;
        max-width: 220px;
        font-weight: 600;
    }}
    QTabBar#DocTabs::tab:selected {{
        background: {COLORS['panel_bg']};
        color: {COLORS['accent']};
        border-bottom: 2px solid {COLORS['accent']};
    }}
    QTabBar#DocTabs::tab:hover {{ color: {COLORS['text_strong']}; }}
    QToolButton#RibbonBtn {{
        background: transparent;
        color: {COLORS['text_strong']};
        border: 1px solid transparent;
        border-radius: 6px;
        padding: 2px 6px;
        font-weight: 600;
        font-size: 12px;
    }}
    QToolButton#RibbonBtn:hover {{
        background-color: {COLORS['input_bg']};
        border-color: {COLORS['panel_border']};
    }}
    QToolButton#RibbonBtn:disabled {{ color: {COLORS['text_faint']}; }}
    QToolButton#RibbonBtn:checked {{
        background-color: {COLORS['accent']};
        border-color: {COLORS['accent']};
        color: {COLORS['text_on_accent']};
    }}
    QToolButton#RibbonBtn[cat="pages"]:checked {{ background-color: {CATEGORY_COLORS['pages']}; border-color: {CATEGORY_COLORS['pages']}; }}
    QToolButton#RibbonBtn[cat="format"]:checked {{ background-color: {CATEGORY_COLORS['format']}; border-color: {CATEGORY_COLORS['format']}; }}
    QToolButton#RibbonBtn[cat="text"]:checked {{ background-color: {CATEGORY_COLORS['text']}; border-color: {CATEGORY_COLORS['text']}; }}
    QToolButton#RibbonBtn[cat="output"]:checked {{ background-color: {CATEGORY_COLORS['output']}; border-color: {CATEGORY_COLORS['output']}; }}
    QLabel#RibbonCaption {{
        color: {COLORS['text_faint']};
        background: transparent;
        font-size: 11px;
    }}
    QFrame#RibbonSep {{ color: {COLORS['panel_border']}; background: {COLORS['panel_border']}; max-width: 1px; }}
    QPushButton#RibbonSmall {{
        background: transparent;
        color: {COLORS['text_strong']};
        border: 1px solid {COLORS['panel_border']};
        border-radius: 5px;
        padding: 2px 8px;
        font-weight: 600;
        font-size: 12px;
        text-align: left;
        min-height: 16px;
        padding-top: 1px;
        padding-bottom: 1px;
    }}
    QPushButton#RibbonSmall:hover {{ background-color: {COLORS['input_bg']}; border-color: {COLORS['border_hover']}; }}
    QPushButton#RibbonSmall:disabled {{ color: {COLORS['text_faint']}; }}
    QPushButton#RibbonSmall:checked {{
        background-color: {CATEGORY_COLORS['format']};
        border-color: {CATEGORY_COLORS['format']};
        color: {COLORS['text_on_accent']};
    }}
    QFrame#SidePanel {{ background: transparent; }}
    QLabel#SideTitle {{
        color: {COLORS['text_heading']};
        background: transparent;
        font-size: 15px;
        font-weight: 800;
    }}
    QFrame#StatusBar {{
        background-color: {COLORS['panel_bg']};
        border-top: 1px solid {COLORS['panel_border']};
    }}
    QFrame#StatusBar QLabel {{ background: transparent; }}
    QFrame#UpdateBanner {{
        background-color: {COLORS['accent']};
        border-bottom: 1px solid {COLORS['panel_border']};
    }}
    QLabel#UpdateBannerText {{
        color: {COLORS['text_on_accent']};
        background: transparent;
        font-weight: 700;
    }}
    QFrame#TopBar QLabel {{
        background: transparent;
    }}
    QLabel#AppTitle {{
        font-size: 19px;
        font-weight: 800;
        color: {COLORS['accent']};
    }}
    QLabel#AppTagline {{
        color: {COLORS['text_muted']};
        font-size: 12px;
    }}
    QLabel#GroupCaption {{
        font-size: 11px;
        font-weight: 800;
        letter-spacing: 1px;
        padding-top: 4px;
        background: transparent;
    }}
    QPushButton#ActionBtn {{
        background-color: {COLORS['input_bg']};
        color: {COLORS['text_strong']};
        border: 1px solid {COLORS['panel_border']};
        border-left: 5px solid {COLORS['secondary']};
        border-radius: 6px;
        padding: 6px 10px;
        font-weight: 700;
        text-align: left;
    }}
    QPushButton#ActionBtn:hover {{
        background-color: {COLORS['bg']};
    }}
    QPushButton#ActionBtn:disabled {{
        background-color: {COLORS['panel_bg']};
        color: {COLORS['text_faint']};
        border-color: {COLORS['panel_border']};
        border-left-color: {COLORS['panel_border']};
    }}
    QPushButton#ActionBtn[cat="pages"] {{ border-left-color: {CATEGORY_COLORS['pages']}; }}
    QPushButton#ActionBtn[cat="pages"]:checked {{
        background-color: {CATEGORY_COLORS['pages']};
        border-color: {CATEGORY_COLORS['pages']};
        color: {COLORS['text_on_accent']};
    }}
    QLabel#GroupCaption[cat="pages"] {{ color: {CATEGORY_COLORS['pages']}; }}
    QPushButton#ActionBtn[cat="format"] {{ border-left-color: {CATEGORY_COLORS['format']}; }}
    QPushButton#ActionBtn[cat="format"]:checked {{
        background-color: {CATEGORY_COLORS['format']};
        border-color: {CATEGORY_COLORS['format']};
        color: {COLORS['text_on_accent']};
    }}
    QLabel#GroupCaption[cat="format"] {{ color: {CATEGORY_COLORS['format']}; }}
    QPushButton#ActionBtn[cat="text"] {{ border-left-color: {CATEGORY_COLORS['text']}; }}
    QPushButton#ActionBtn[cat="text"]:checked {{
        background-color: {CATEGORY_COLORS['text']};
        border-color: {CATEGORY_COLORS['text']};
        color: {COLORS['text_on_accent']};
    }}
    QLabel#GroupCaption[cat="text"] {{ color: {CATEGORY_COLORS['text']}; }}
    QPushButton#ActionBtn[cat="output"] {{ border-left-color: {CATEGORY_COLORS['output']}; }}
    QPushButton#ActionBtn[cat="output"]:checked {{
        background-color: {CATEGORY_COLORS['output']};
        border-color: {CATEGORY_COLORS['output']};
        color: {COLORS['text_on_accent']};
    }}
    QLabel#GroupCaption[cat="output"] {{ color: {CATEGORY_COLORS['output']}; }}

    /* ---- Поля вводу / списки / таблиці ---- */
    QListWidget, QGraphicsView, QLineEdit, QComboBox, QTextEdit,
    QPlainTextEdit, QTableWidget, QTextBrowser, QSpinBox {{
        background-color: {COLORS['input_bg']};
        color: {COLORS['input_text']};
        border: 1px solid {COLORS['panel_border']};
        border-radius: 6px;
        padding: 4px;
        selection-background-color: {COLORS['sidebar_active']};
        selection-color: #FFFFFF;
    }}

    QTableWidget {{
        gridline-color: {COLORS['panel_border']};
    }}
    QHeaderView::section {{
        background-color: {COLORS['panel_bg']};
        color: {COLORS['text']};
        border: none;
        border-bottom: 1px solid {COLORS['panel_border']};
        padding: 4px;
        font-weight: bold;
    }}

    QMenuBar {{
        background-color: {COLORS['sidebar_bg']};
        color: {COLORS['text']};
    }}
    QMenuBar::item:selected {{
        background-color: {COLORS['sidebar_hover']};
    }}
    QMenu {{
        background-color: {COLORS['input_bg']};
        color: {COLORS['text']};
        border: 1px solid {COLORS['panel_border']};
    }}
    QMenu::item:selected {{
        background-color: {COLORS['sidebar_active']};
        color: #FFFFFF;
    }}

    /* ---- CheckBox ---- */
    QCheckBox {{
        color: {COLORS['text']};
        background-color: transparent;
        spacing: 8px;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        background-color: {COLORS['input_bg']};
        border: 1px solid {COLORS['border_strong']};
        border-radius: 3px;
    }}
    QCheckBox::indicator:hover {{
        border-color: {COLORS['accent']};
        background-color: {COLORS['check_bg']};
    }}
    QCheckBox::indicator:checked {{
        background-color: {COLORS['accent']};
        border-color: {COLORS['accent_dark']};
        image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12'><path fill='none' stroke='white' stroke-width='2' stroke-linecap='round' stroke-linejoin='round' d='M2 6l3 3 5-5'/></svg>");
    }}
    QCheckBox::indicator:disabled {{
        background-color: {COLORS['bg']};
        border-color: {COLORS['panel_border']};
    }}

    /* ---- RadioButton ---- */
    /* Раніше тут не було стилю для ::indicator взагалі - кружечок
       рендерився нативним стилем ОС "як є", без жодного зв'язку з
       кольоровою схемою застосунку, і на деяких системах/темах був
       ледь помітний. Стилізуємо так само, як і QCheckBox вище (та сама
       мова дизайну: обведення, заливка акцентним кольором, біла мітка
       всередині при виборі), лише коло замість квадрата. */
    QRadioButton {{
        color: {COLORS['text']};
        background-color: transparent;
        spacing: 8px;
    }}
    QRadioButton::indicator {{
        width: 16px;
        height: 16px;
        border-radius: 8px;
        background-color: {COLORS['input_bg']};
        border: 1px solid {COLORS['border_strong']};
    }}
    QRadioButton::indicator:hover {{
        border-color: {COLORS['accent']};
        background-color: {COLORS['check_bg']};
    }}
    QRadioButton::indicator:checked {{
        background-color: {COLORS['accent']};
        border-color: {COLORS['accent_dark']};
        image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 16 16'><circle cx='8' cy='8' r='3.5' fill='white'/></svg>");
    }}
    QRadioButton::indicator:disabled {{
        background-color: {COLORS['bg']};
        border-color: {COLORS['panel_border']};
    }}

    QProgressBar {{
        border: 1px solid {COLORS['panel_border']};
        border-radius: 4px;
        text-align: center;
        background-color: {COLORS['input_bg']};
    }}
    QProgressBar::chunk {{
        background-color: {COLORS['progress_chunk']};
    }}

    QToolTip {{
        background-color: {COLORS['text_heading']};
        color: #FFFFFF;
        border: 1px solid {COLORS['accent']};
        padding: 4px;
    }}

    /* ---- Приглушений дрібний текст (підказки, примітки) ---- */
    QLabel#MutedLabel {{
        color: {COLORS['text_muted']};
        background: transparent;
        font-size: 11px;
    }}

    /* ---- Головна сторінка ---- */
    QLabel#HomeTitle {{
        font-size: 26px;
        font-weight: bold;
        color: {COLORS['accent']};
        background: transparent;
    }}
    QLabel#HomeSubtitle {{
        font-size: 13px;
        color: {COLORS['text_muted']};
        background: transparent;
    }}

    QFrame#ToolCard {{
        background-color: {COLORS['panel_bg']};
        border: 1px solid {COLORS['panel_border']};
        border-radius: 12px;
    }}
    QFrame#ToolCard:hover {{
        background-color: {COLORS['input_bg']};
        border: 1px solid {COLORS['accent']};
    }}
    QLabel#ToolCardIcon {{
        background: transparent;
    }}
    QLabel#ToolCardTitle {{
        font-size: 15px;
        font-weight: bold;
        color: {COLORS['text_heading']};
        background: transparent;
    }}
    QLabel#ToolCardDesc {{
        font-size: 12px;
        color: {COLORS['secondary']};
        background: transparent;
    }}
    QLabel#ToolCardOpen {{
        font-size: 12px;
        font-weight: bold;
        color: {COLORS['accent']};
        background: transparent;
    }}

    /* ---- Прев'ю сторінки PDF (Обрізка / Стиснення тощо) ---- */
    #PagePreview {{
        background-color: {COLORS['preview_bg']};
        border: 1px solid {COLORS['preview_border']};
        color: {COLORS['text_muted']};
    }}
"""


STYLESHEET = build_stylesheet()      # світла тема (для сумісності й тестів)

THEME_KEY = "ui/theme"                # "light" | "dark" | "auto"
THEME_MODES = ("light", "dark", "auto")
_state = {"mode": "light", "dark": False, "light_palette": None}
_refresh_callbacks = []


def is_dark():
    return _state["dark"]


def current_mode():
    return _state["mode"]


def on_theme_changed(callback):
    """Реєструє функцію, яка перебудовує елементи з «запеченими» кольорами (іконки тощо)."""
    _refresh_callbacks.append(callback)


def _system_prefers_dark(app):
    try:
        return app.palette().window().color().lightness() < 128 and \
            app.palette().windowText().color().lightness() > 128
    except Exception:
        return False


def _dark_palette():
    from PyQt5.QtGui import QPalette
    pal = QPalette()
    c = {k: QColor(v) for k, v in DARK_COLORS.items()}
    for role, key in ((QPalette.Window, "bg"), (QPalette.WindowText, "text"), (QPalette.Base, "input_bg"),
                      (QPalette.AlternateBase, "panel_bg"), (QPalette.Text, "input_text"),
                      (QPalette.Button, "secondary"), (QPalette.ButtonText, "text_on_accent"),
                      (QPalette.ToolTipBase, "panel_bg"), (QPalette.ToolTipText, "text"),
                      (QPalette.Highlight, "accent"), (QPalette.HighlightedText, "text_on_accent"),
                      (QPalette.Link, "accent_dark")):
        pal.setColor(role, c[key])
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, c["text_faint"])
    return pal


def resolve_mode(mode, app):
    if mode not in THEME_MODES:
        mode = "light"
    return mode, (mode == "dark" or (mode == "auto" and _system_prefers_dark(app)))


def set_theme(app, mode, save=True):
    """Перемикає тему: 'light' | 'dark' | 'auto'. Оновлює палітру, стилі й іконки без перезапуску."""
    if _state["light_palette"] is None:
        _state["light_palette"] = app.palette()
        _state["system_dark"] = _system_prefers_dark(app)
    if mode == "auto":
        dark = _state.get("system_dark", False)
    else:
        mode, dark = resolve_mode(mode, app)
    COLORS.clear()
    COLORS.update(DARK_COLORS if dark else LIGHT_COLORS)
    CATEGORY_COLORS.clear()
    CATEGORY_COLORS.update(DARK_CATEGORY if dark else LIGHT_CATEGORY)
    _state.update(mode=mode, dark=dark)
    app.setPalette(_dark_palette() if dark else _state["light_palette"])
    app.setStyleSheet(build_stylesheet())
    if save:
        try:
            from modules.common.settings import app_settings
            app_settings().setValue(THEME_KEY, mode)
        except Exception:
            pass
    for cb in list(_refresh_callbacks):
        try:
            cb()
        except RuntimeError:        # віджет уже знищено
            _refresh_callbacks.remove(cb)
    return dark


def apply_theme(app, mode=None):
    """Застосовує єдиний стиль до всього застосунку (тема береться із збережених налаштувань).

    Викликається ОДИН РАЗ, одразу після створення QApplication -
    у main.py (весь застосунок) і в блоці `if __name__ == "__main__":`
    кожного модуля (для окремого запуску під час розробки).
    """
    if mode is None:
        try:
            from modules.common.settings import app_settings
            mode = str(app_settings().value(THEME_KEY, "light"))
        except Exception:
            mode = "light"
    set_theme(app, mode, save=False)


class _WheelGuard(QtCore.QObject):
    """Колесо миші не перемикає значення випадаючих списків, коли курсор просто над ними
    (список прокручується лише у відкритому вигляді)."""

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Wheel and isinstance(obj, QtWidgets.QComboBox):
            parent = obj.parentWidget()
            if parent is not None:      # прокрутка йде до батьківської області, а не змінює вибір
                QtCore.QCoreApplication.sendEvent(parent, event)
            return True
        return False


def install_wheel_guard(app):
    guard = _WheelGuard(app)
    app.installEventFilter(guard)
    app._wheel_guard = guard
    return guard

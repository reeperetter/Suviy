import math
from PyQt5 import QtCore, QtGui
from theme import CATEGORY_COLORS, COLORS

def create_vector_icon(icon_type: str, color: str = None, size: int = 64) -> QtGui.QIcon:
    """Генерує векторні іконки через QPainter для стабільного відображення на всіх ОС.

    Якщо color не задано - використовується фірмовий акцентний колір
    із theme.py (єдине джерело кольорів застосунку)."""
    if color is None:
        color = COLORS["accent"]

    pix = QtGui.QPixmap(size, size)
    pix.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.scale(size / 32.0, size / 32.0)   # усі координати нижче - у сітці 32x32

    main_color = QtGui.QColor(color)
    pen = QtGui.QPen(main_color, 2.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    p.setPen(pen)

    if icon_type == "ocr":
        p.drawRoundedRect(6, 4, 20, 24, 3, 3)
        p.drawLine(10, 10, 22, 10)
        p.drawLine(16, 10, 16, 22)

    elif icon_type == "crop":
        p.drawLine(6, 6, 26, 26)
        p.drawLine(26, 6, 6, 26)
        p.drawEllipse(4, 4, 6, 6)
        p.drawEllipse(22, 4, 6, 6)

    elif icon_type == "play":
        path = QtGui.QPainterPath()
        path.moveTo(10, 6)
        path.lineTo(24, 16)
        path.lineTo(10, 26)
        path.closeSubpath()
        p.setBrush(main_color)
        p.drawPath(path)

    elif icon_type == "stop":
        p.setBrush(main_color)
        p.drawRoundedRect(7, 7, 18, 18, 4, 4)

    elif icon_type == "home":
        path = QtGui.QPainterPath()
        path.moveTo(4, 15)
        path.lineTo(16, 5)
        path.lineTo(28, 15)
        p.drawPath(path)
        p.drawRect(8, 15, 16, 12)
        p.drawRect(13, 20, 6, 7)

    elif icon_type == "compress":
        # Дві стрілки, що "стискають" вміст до центру, як символ архівації
        p.drawLine(6, 10, 6, 22)
        p.drawLine(26, 10, 26, 22)
        path_left = QtGui.QPainterPath()
        path_left.moveTo(6, 16)
        path_left.lineTo(13, 12)
        path_left.lineTo(13, 20)
        path_left.closeSubpath()
        p.setBrush(main_color)
        p.drawPath(path_left)

        path_right = QtGui.QPainterPath()
        path_right.moveTo(26, 16)
        path_right.lineTo(19, 12)
        path_right.lineTo(19, 20)
        path_right.closeSubpath()
        p.drawPath(path_right)

    elif icon_type == "rotate":
        # Дугова стрілка навколо прямокутника сторінки - символ повороту.
        p.drawRoundedRect(10, 10, 12, 16, 2, 2)
        rect = QtCore.QRectF(4, 4, 22, 22)
        p.drawArc(rect, 20 * 16, 280 * 16)
        arrow = QtGui.QPainterPath()
        arrow.moveTo(23, 5)
        arrow.lineTo(27, 8)
        arrow.lineTo(22, 11)
        arrow.closeSubpath()
        p.setBrush(main_color)
        p.drawPath(arrow)

    elif icon_type == "convert":
        # Дві протилежні стрілки - "конвертація туди й назад".
        p.drawLine(6, 11, 25, 11)
        p.drawLine(25, 11, 20, 6)
        p.drawLine(25, 11, 20, 16)
        p.drawLine(26, 21, 7, 21)
        p.drawLine(7, 21, 12, 16)
        p.drawLine(7, 21, 12, 26)

    elif icon_type == "doc":
        # Аркуш із загнутим кутом і рядками тексту.
        path = QtGui.QPainterPath()
        path.moveTo(8, 4)
        path.lineTo(20, 4)
        path.lineTo(26, 10)
        path.lineTo(26, 28)
        path.lineTo(8, 28)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(20, 4, 20, 10)
        p.drawLine(20, 10, 26, 10)
        p.drawLine(12, 16, 22, 16)
        p.drawLine(12, 20, 22, 20)
        p.drawLine(12, 24, 18, 24)

    elif icon_type == "text":
        p.drawRoundedRect(7, 4, 18, 24, 2, 2)
        p.drawLine(11, 10, 21, 10)
        p.drawLine(16, 10, 16, 22)

    elif icon_type == "sheet":
        p.drawRoundedRect(5, 6, 22, 20, 2, 2)
        p.drawLine(5, 13, 27, 13)
        p.drawLine(5, 20, 27, 20)
        p.drawLine(13, 6, 13, 26)

    elif icon_type == "slides":
        p.drawRoundedRect(4, 6, 24, 15, 2, 2)
        p.drawLine(16, 21, 16, 26)
        p.drawLine(10, 26, 22, 26)
        p.drawLine(9, 17, 9, 14)
        p.drawLine(14, 17, 14, 11)
        p.drawLine(19, 17, 19, 13)

    elif icon_type == "translate":
        # Дві "бульбашки" з літерами - символ перекладу між мовами.
        p.drawRoundedRect(4, 5, 15, 13, 2, 2)
        p.drawLine(8, 9, 15, 9)
        p.drawLine(11, 9, 11, 14)
        p.drawLine(8, 14, 14, 14)
        p.drawRoundedRect(13, 14, 15, 13, 2, 2)
        p.drawLine(17, 23, 20, 17)
        p.drawLine(20, 17, 23, 23)
        p.drawLine(18, 21, 22, 21)

    elif icon_type == "image":
        # Рамка "фото" з гірським пейзажем і сонцем - типова іконка
        # зображення/галереї.
        p.drawRoundedRect(4, 6, 24, 20, 3, 3)
        p.setBrush(main_color)
        p.drawEllipse(9, 11, 5, 5)
        p.setBrush(QtCore.Qt.NoBrush)
        path = QtGui.QPainterPath()
        path.moveTo(6, 23)
        path.lineTo(13, 15)
        path.lineTo(18, 20)
        path.lineTo(22, 16)
        path.lineTo(26, 21)
        p.drawPath(path)

    elif icon_type == "scan":
        # Планшетний сканер: корпус зі скляною кришкою і променем світла.
        p.drawRoundedRect(3, 15, 26, 11, 3, 3)
        path = QtGui.QPainterPath()
        path.moveTo(6, 15)
        path.lineTo(10, 7)
        path.lineTo(22, 7)
        path.lineTo(26, 15)
        p.drawPath(path)
        p.drawLine(7, 21, 25, 21)

    elif icon_type == "merge":
        # Дві сторінки, що зливаються в одну стрілкою.
        p.drawRoundedRect(3, 5, 11, 14, 2, 2)
        p.drawRoundedRect(18, 5, 11, 14, 2, 2)
        p.drawLine(8, 19, 8, 24)
        p.drawLine(24, 19, 24, 24)
        p.drawLine(8, 24, 24, 24)
        p.drawLine(16, 24, 16, 29)
        p.drawLine(16, 29, 13, 26)
        p.drawLine(16, 29, 19, 26)

    elif icon_type == "split":
        # Одна сторінка, що розходиться на дві.
        p.drawRoundedRect(9, 3, 14, 11, 2, 2)
        p.drawLine(16, 14, 16, 18)
        p.drawLine(16, 18, 8, 18)
        p.drawLine(16, 18, 24, 18)
        p.drawLine(8, 18, 8, 22)
        p.drawLine(24, 18, 24, 22)
        p.drawRoundedRect(3, 22, 11, 8, 2, 2)
        p.drawRoundedRect(18, 22, 11, 8, 2, 2)

    elif icon_type == "folder":
        path = QtGui.QPainterPath()
        path.moveTo(4, 8)
        path.lineTo(12, 8)
        path.lineTo(15, 11)
        path.lineTo(28, 11)
        path.lineTo(28, 24)
        path.lineTo(4, 24)
        path.closeSubpath()
        p.drawPath(path)

    elif icon_type == "settings":
        # Шестірня: коло, вісім зубців, отвір посередині
        p.drawEllipse(QtCore.QPointF(16, 16), 6, 6)
        p.drawEllipse(QtCore.QPointF(16, 16), 2, 2)
        for k in range(8):
            ang = k * math.pi / 4
            p.drawLine(QtCore.QPointF(16 + 9 * math.cos(ang), 16 + 9 * math.sin(ang)),
                       QtCore.QPointF(16 + 13 * math.cos(ang), 16 + 13 * math.sin(ang)))

    elif icon_type == "print":
        # Принтер: лоток із папером, корпус, аркуш на виході
        p.drawRect(10, 4, 12, 7)
        p.drawRoundedRect(4, 11, 24, 10, 2, 2)
        p.drawRect(10, 18, 12, 10)
        p.drawLine(13, 22, 19, 22)
        p.drawLine(13, 25, 19, 25)

    elif icon_type == "edit":
        # Олівець
        path = QtGui.QPainterPath()
        path.moveTo(6, 26)
        path.lineTo(7.5, 19.5)
        path.lineTo(21, 6)
        path.lineTo(26, 11)
        path.lineTo(12.5, 24.5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(18, 9, 23, 14)

    elif icon_type == "add_file":
        path = QtGui.QPainterPath()
        path.moveTo(8, 4)
        path.lineTo(19, 4)
        path.lineTo(25, 10)
        path.lineTo(25, 28)
        path.lineTo(8, 28)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(16, 14, 16, 23)
        p.drawLine(12, 19, 21, 19)

    elif icon_type == "trash":
        p.drawLine(6, 9, 26, 9)
        p.drawLine(12, 9, 12, 6)
        p.drawLine(12, 6, 20, 6)
        p.drawLine(20, 6, 20, 9)
        body = QtGui.QPainterPath()
        body.moveTo(9, 9)
        body.lineTo(10, 27)
        body.lineTo(22, 27)
        body.lineTo(23, 9)
        p.drawPath(body)
        p.drawLine(14, 13, 14, 23)
        p.drawLine(18, 13, 18, 23)

    elif icon_type == "clear":
        p.drawLine(8, 8, 24, 24)
        p.drawLine(24, 8, 8, 24)

    elif icon_type in ("arrow_up", "arrow_down"):
        up = icon_type == "arrow_up"
        y0, y1, h = (26, 7, 14) if up else (6, 25, 18)
        p.drawLine(16, y0, 16, y1)
        p.drawLine(9, h, 16, y1)
        p.drawLine(23, h, 16, y1)

    elif icon_type in ("chevron_left", "chevron_right"):
        left = icon_type == "chevron_left"
        a, b = (20, 11) if left else (12, 21)
        p.drawLine(a, 6, b, 16)
        p.drawLine(b, 16, a, 26)

    elif icon_type == "search":
        p.drawEllipse(QtCore.QPointF(14, 14), 8, 8)
        p.drawLine(20, 20, 27, 27)

    elif icon_type in ("zoom_in", "zoom_out"):
        p.drawEllipse(QtCore.QPointF(14, 14), 8, 8)
        p.drawLine(20, 20, 27, 27)
        p.drawLine(10, 14, 18, 14)
        if icon_type == "zoom_in":
            p.drawLine(14, 10, 14, 18)

    elif icon_type == "fit":
        for (x, y, dx, dy) in ((6, 6, 1, 1), (26, 6, -1, 1), (26, 26, -1, -1), (6, 26, 1, -1)):
            p.drawLine(x, y, x + 6 * dx, y)
            p.drawLine(x, y, x, y + 6 * dy)

    elif icon_type == "actual":
        p.drawRoundedRect(6, 6, 20, 20, 3, 3)
        p.drawLine(13, 12, 16, 9)
        p.drawLine(16, 9, 16, 23)

    elif icon_type == "back":
        p.drawLine(26, 16, 7, 16)
        p.drawLine(14, 9, 7, 16)
        p.drawLine(14, 23, 7, 16)

    elif icon_type == "undo":
        p.drawArc(QtCore.QRectF(8, 9, 17, 15), 0, 190 * 16)
        p.drawLine(8, 16, 4, 12)
        p.drawLine(8, 16, 12, 12)

    elif icon_type == "redo":
        p.drawArc(QtCore.QRectF(7, 9, 17, 15), 0 - 10 * 16, 190 * 16)
        p.drawLine(24, 16, 28, 12)
        p.drawLine(24, 16, 20, 12)

    elif icon_type == "check":
        p.drawLine(7, 17, 13, 23)
        p.drawLine(13, 23, 25, 9)

    elif icon_type == "download":
        p.drawLine(16, 5, 16, 20)
        p.drawLine(9, 13, 16, 20)
        p.drawLine(23, 13, 16, 20)
        p.drawLine(6, 25, 26, 25)

    elif icon_type == "view_scroll":                     # кілька сторінок одна під одною
        p.setBrush(main_color)
        for y in (3, 12, 21):
            p.drawRoundedRect(QtCore.QRectF(8, y, 16, 7), 1.2, 1.2)

    elif icon_type == "view_thumbs":                     # смуга мініатюр і сторінка
        p.setBrush(main_color)
        for y in (4, 13, 22):
            p.drawRoundedRect(QtCore.QRectF(4, y, 7, 6), 1, 1)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(QtCore.QRectF(14, 4, 13, 24), 1.5, 1.5)

    elif icon_type == "view_single":                     # одна сторінка
        p.setBrush(main_color)
        p.drawRoundedRect(QtCore.QRectF(8, 3, 16, 26), 1.5, 1.5)

    elif icon_type == "moon":
        path = QtGui.QPainterPath()
        path.moveTo(22, 20)
        path.arcTo(QtCore.QRectF(6, 5, 20, 20), 20, 280)
        path.arcTo(QtCore.QRectF(11, 5, 16, 18), 250, -170)
        p.drawPath(path)

    elif icon_type == "sun":
        p.drawEllipse(QtCore.QRectF(10, 10, 12, 12))
        for k in range(8):
            a = math.radians(k * 45)
            p.drawLine(QtCore.QPointF(16 + 10 * math.cos(a), 16 + 10 * math.sin(a)),
                       QtCore.QPointF(16 + 13.5 * math.cos(a), 16 + 13.5 * math.sin(a)))

    # --- значки редактора PDF ------------------------------------------------
    elif icon_type == "tool_select":                     # курсор-стрілка
        path = QtGui.QPainterPath()
        path.moveTo(9, 5)
        path.lineTo(9, 24)
        path.lineTo(14, 19)
        path.lineTo(18, 27)
        path.lineTo(21, 25.5)
        path.lineTo(17, 18)
        path.lineTo(24, 18)
        path.closeSubpath()
        p.setBrush(main_color)
        p.drawPath(path)

    elif icon_type == "tool_pen":                        # олівець
        path = QtGui.QPainterPath()
        path.moveTo(7, 25)
        path.lineTo(8.5, 19)
        path.lineTo(21, 6.5)
        path.lineTo(25.5, 11)
        path.lineTo(13, 23.5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(18, 10, 22, 14)

    elif icon_type == "tool_line":
        p.drawLine(7, 25, 25, 7)

    elif icon_type == "tool_arrow":
        p.drawLine(7, 25, 24, 8)
        p.drawLine(13, 8, 24, 8)
        p.drawLine(24, 8, 24, 19)

    elif icon_type == "tool_rect":
        p.drawRoundedRect(6, 8, 20, 16, 2, 2)

    elif icon_type == "tool_ellipse":
        p.drawEllipse(5, 8, 22, 16)

    elif icon_type == "tool_marker":                     # фломастер-маркер
        path = QtGui.QPainterPath()
        path.moveTo(11, 17)
        path.lineTo(20, 8)
        path.lineTo(25, 13)
        path.lineTo(16, 22)
        path.closeSubpath()
        p.setBrush(main_color)
        p.drawPath(path)
        p.drawLine(11, 17, 8, 24)
        p.drawLine(8, 24, 14, 22)
        p.drawLine(6, 27, 26, 27)

    elif icon_type == "tool_erase":                      # гумка
        path = QtGui.QPainterPath()
        path.moveTo(5, 19)
        path.lineTo(16, 8)
        path.lineTo(25, 17)
        path.lineTo(17, 25)
        path.lineTo(10, 25)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(11, 14, 20, 23)
        p.drawLine(18, 25, 27, 25)

    elif icon_type == "tool_highlight":                  # літера на смузі
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(main_color.red(), main_color.green(), main_color.blue(), 110))
        p.drawRoundedRect(QtCore.QRectF(4, 11, 24, 11), 2, 2)
        p.setPen(pen)
        p.drawLine(10, 24, 16, 7)
        p.drawLine(16, 7, 22, 24)
        p.drawLine(12, 19, 20, 19)

    elif icon_type == "tool_underline":
        p.drawLine(10, 6, 10, 15)
        p.drawArc(QtCore.QRectF(10, 12, 12, 11), 180 * 16, 180 * 16)
        p.drawLine(22, 6, 22, 17)
        p.drawLine(7, 27, 25, 27)

    elif icon_type == "tool_strike":
        p.drawArc(QtCore.QRectF(8, 5, 16, 10), 30 * 16, 240 * 16)
        p.drawArc(QtCore.QRectF(8, 15, 16, 11), 210 * 16, 240 * 16)
        p.drawLine(5, 16, 27, 16)

    elif icon_type == "tool_note":                       # стікер із загнутим кутом
        path = QtGui.QPainterPath()
        path.moveTo(6, 5)
        path.lineTo(26, 5)
        path.lineTo(26, 19)
        path.lineTo(19, 27)
        path.lineTo(6, 27)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(19, 27, 19, 19)
        p.drawLine(19, 19, 26, 19)
        p.drawLine(10, 11, 22, 11)
        p.drawLine(10, 16, 16, 16)

    elif icon_type == "ed_image":                        # пейзаж: рамка, сонце, гори
        p.drawRoundedRect(5, 6, 22, 20, 3, 3)
        p.drawEllipse(10, 10, 4, 4)
        path = QtGui.QPainterPath()
        path.moveTo(6, 23)
        path.lineTo(13, 17)
        path.lineTo(18, 21)
        path.lineTo(22, 17)
        path.lineTo(26, 21)
        p.drawPath(path)

    elif icon_type == "ed_signature":                    # розчерк і лінія підпису
        path = QtGui.QPainterPath()
        path.moveTo(5, 20)
        path.cubicTo(8, 8, 11, 8, 11, 15)
        path.cubicTo(11, 21, 14, 21, 16, 15)
        path.cubicTo(17, 12, 19, 12, 20, 16)
        path.cubicTo(21, 19, 24, 18, 27, 12)
        p.drawPath(path)
        p.drawLine(5, 26, 27, 26)

    elif icon_type == "ed_watermark":                    # крапля - знайомий значок водяного знака
        path = QtGui.QPainterPath()
        path.moveTo(16, 4)
        path.cubicTo(16, 4, 7, 14, 7, 19)
        path.arcTo(QtCore.QRectF(7, 11, 18, 17), 180, 180)
        path.cubicTo(25, 14, 16, 4, 16, 4)
        p.drawPath(path)

    elif icon_type == "ed_pagenum":                      # сторінка з номером внизу
        p.drawRoundedRect(7, 4, 18, 24, 2, 2)
        p.drawLine(12, 10, 20, 10)
        p.drawLine(12, 14, 20, 14)
        p.drawLine(13, 24, 19, 24)

    elif icon_type == "ed_copy":                         # два аркуші
        p.drawRoundedRect(11, 11, 15, 16, 2, 2)
        path = QtGui.QPainterPath()
        path.moveTo(8, 21)
        path.lineTo(6, 21)
        path.lineTo(6, 5)
        path.lineTo(20, 5)
        path.lineTo(20, 8)
        p.drawPath(path)

    elif icon_type == "ed_cut":                          # ножиці
        p.drawEllipse(5, 19, 7, 7)
        p.drawEllipse(20, 19, 7, 7)
        p.drawLine(9, 19, 22, 5)
        p.drawLine(23, 19, 10, 5)

    elif icon_type == "ed_paste":                        # буфер із аркушем
        p.drawRoundedRect(6, 7, 20, 20, 3, 3)
        p.setBrush(main_color)
        p.drawRoundedRect(QtCore.QRectF(11, 4, 10, 6), 2, 2)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawLine(11, 16, 21, 16)
        p.drawLine(11, 21, 18, 21)

    elif icon_type == "ed_duplicate":                    # плюс на копії
        p.drawRoundedRect(5, 9, 16, 18, 2, 2)
        p.drawLine(24, 4, 24, 14)
        p.drawLine(19, 9, 29, 9)

    elif icon_type == "ed_revert":                       # кругова стрілка проти годинникової
        p.drawArc(QtCore.QRectF(7, 7, 18, 18), 60 * 16, 270 * 16)
        ex, ey = 16 + 9 * math.cos(math.radians(330)), 16 - 9 * math.sin(math.radians(330))
        back = math.atan2(0.87, -0.5)                    # напрям "назад" уздовж дуги
        for d in (-0.6, 0.6):
            p.drawLine(QtCore.QPointF(ex, ey),
                       QtCore.QPointF(ex + 6 * math.cos(back + d), ey + 6 * math.sin(back + d)))

    p.end()
    return QtGui.QIcon(pix)


def action_icon(icon_type, category):
    """Іконка кнопки дії: кольорова у звичайному стані й біла, коли дія вибрана."""
    icon = QtGui.QIcon()
    normal = create_vector_icon(icon_type, CATEGORY_COLORS[category]).pixmap(64, 64)
    white = create_vector_icon(icon_type, "#FFFFFF").pixmap(64, 64)
    icon.addPixmap(normal, QtGui.QIcon.Normal, QtGui.QIcon.Off)
    icon.addPixmap(normal, QtGui.QIcon.Active, QtGui.QIcon.Off)
    icon.addPixmap(white, QtGui.QIcon.Normal, QtGui.QIcon.On)
    icon.addPixmap(white, QtGui.QIcon.Active, QtGui.QIcon.On)
    return icon


def set_icon(button, icon_type, color="#FFFFFF", size=18):
    """Іконка на кнопці (за замовчуванням біла - для кнопок із темним фоном)."""
    button.setIcon(create_vector_icon(icon_type, color))
    button.setIconSize(QtCore.QSize(size, size))
    return button

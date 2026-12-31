"""Відкриття файлів із командного рядка («Відкрити за допомогою», програма за замовчуванням для PDF).

- paths_from_argv: з аргументів запуску залишає існуючі файли підтримуваних типів (приймає й file://).
- Якщо Suviy уже запущено, а користувач відкрив ще один файл, новий процес передає шлях працюючому
  вікну через локальний сокет і завершується (send_to_running). Без файлів у аргументах запуск завжди
  звичайний - так перезапуск після оновлення не може «з'їсти» себе.
"""
import getpass
import json
import os
from urllib.parse import unquote, urlparse

from PyQt5 import QtCore, QtNetwork

from modules.workspace.files import ALL_EXT


def server_name():
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return f"suviy-open-{user}"


def _as_path(a):
    a = a.strip().strip('"')
    if a.startswith("file://"):
        a = unquote(urlparse(a).path)
        if os.name == "nt" and len(a) > 2 and a[0] == "/" and a[2] == ":":      # file:///C:/...
            a = a[1:]
    return os.path.abspath(a)


def _supported(p):
    return os.path.isfile(p) and os.path.splitext(p)[1].lower() in ALL_EXT


def paths_from_argv(argv):
    """Існуючі файли підтримуваних типів з аргументів запуску.

    Якщо жоден аргумент сам по собі не є файлом, пробуємо склеїти сусідні через пробіл: коли файл
    пов'язано з програмою командою без лапок (``Suviy.exe %1``), Windows розбиває шлях із пробілами
    (``C:\\Мої документи\\a.pdf``) на кілька аргументів."""
    args = [a for a in argv if not a.startswith("-")]
    out = []
    for a in args:
        p = _as_path(a)
        if _supported(p) and p not in out:
            out.append(p)
    if not out and len(args) > 1:
        for i in range(len(args)):
            for j in range(len(args), i + 1, -1):                 # найдовше склеювання - першим
                p = _as_path(" ".join(args[i:j]))
                if _supported(p):
                    return [p]
    return out


def send_to_running(paths, timeout_ms=700):
    """True, якщо працююча копія прийняла шляхи (тоді цей процес можна завершувати)."""
    sock = QtNetwork.QLocalSocket()
    sock.connectToServer(server_name())
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write(json.dumps(paths).encode("utf-8"))
    ok = sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    return ok


class OpenServer(QtCore.QObject):
    """Слухає локальний сокет; кожне з'єднання - це список шляхів, які треба відкрити."""
    paths_received = QtCore.pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.server = QtNetwork.QLocalServer(self)
        QtNetwork.QLocalServer.removeServer(server_name())          # залишок після аварійного завершення
        self.ok = self.server.listen(server_name())
        self.server.newConnection.connect(self._accept)

    def _accept(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            sock.setParent(self)
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)

    def _read(self, sock):
        data = bytes(sock.readAll()).decode("utf-8", "replace")
        try:
            paths = [p for p in json.loads(data) if isinstance(p, str) and os.path.isfile(p)]
        except ValueError:
            return
        if paths:
            self.paths_received.emit(paths)

"""Єдине джерело версії та адреси репозиторію.

Версію міняємо ТІЛЬКИ тут (і в pyproject.toml - їх звіряє тест). Реліз
робиться тегом `v<версія>`; CI перевіряє, що тег збігається з цим файлом.
"""
__version__ = "1.0.0"
REPO = "reeperetter/pdf-manager"
RELEASES_URL = f"https://github.com/{REPO}/releases"

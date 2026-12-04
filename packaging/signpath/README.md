# Конфігурації артефактів SignPath

Скопіюйте вміст XML у SignPath (проєкт -> Artifact configurations).
Slug-и мають збігатися з тими, що вказані в `.github/workflows/build.yml`:

| Файл | Slug | Що підписує |
|---|---|---|
| `app.xml` | `app` | `PDFManager.exe` усередині теки програми |
| `installer.xml` | `installer` | `PDFManager-Setup.exe` |

Політики підпису: `test-signing` (тестовий сертифікат) і `release-signing`
(реальний сертифікат SignPath Foundation, ручне схвалення).

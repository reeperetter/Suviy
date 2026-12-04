#!/usr/bin/env bash
# Збирає PDFManager-x86_64.AppImage з уже зібраної теки dist/PDFManager.
# Запуск з кореня репозиторію: bash packaging/linux/build_appimage.sh
set -euo pipefail

OUT="PDFManager-x86_64.AppImage"
rm -rf AppDir "$OUT"
mkdir -p AppDir/usr/lib/pdfmanager
cp -a dist/PDFManager/. AppDir/usr/lib/pdfmanager/
cp packaging/linux/AppRun AppDir/AppRun
chmod +x AppDir/AppRun
cp packaging/linux/PDFManager.desktop AppDir/PDFManager.desktop

# Іконка PNG з найбільшого кадру .ico
${PYTHON:-python3} - <<'PY'
from PIL import Image
im = Image.open("PDFManager.ico")
sizes = sorted(im.ico.sizes()) if hasattr(im, "ico") else [im.size]
im.size = sizes[-1]
im.load()
im.convert("RGBA").resize((256, 256)).save("AppDir/pdfmanager.png")
PY

if [ ! -x appimagetool ]; then
  curl -fsSL -o appimagetool \
    https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x appimagetool
fi
# На GitHub-раннерах немає FUSE - розпаковуємо інструмент замість монтування.
ARCH=x86_64 ./appimagetool --appimage-extract-and-run AppDir "$OUT"
chmod +x "$OUT"
ls -la "$OUT"

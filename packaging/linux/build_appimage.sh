#!/usr/bin/env bash
# Збирає Suviy-x86_64.AppImage з уже зібраної теки dist/Suviy.
# Запуск з кореня репозиторію: bash packaging/linux/build_appimage.sh
set -euo pipefail

OUT="Suviy-x86_64.AppImage"
rm -rf AppDir "$OUT"
mkdir -p AppDir/usr/lib/suviy
cp -a dist/Suviy/. AppDir/usr/lib/suviy/
cp packaging/linux/AppRun AppDir/AppRun
chmod +x AppDir/AppRun
cp packaging/linux/suviy.desktop AppDir/suviy.desktop

# Іконка (PNG 256x256 лежить у корені репозиторію)
cp Suviy.png AppDir/suviy.png

if [ ! -x appimagetool ]; then
  curl -fsSL -o appimagetool \
    https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x appimagetool
fi
# На GitHub-раннерах немає FUSE - розпаковуємо інструмент замість монтування.
ARCH=x86_64 ./appimagetool --appimage-extract-and-run AppDir "$OUT"
chmod +x "$OUT"
ls -la "$OUT"

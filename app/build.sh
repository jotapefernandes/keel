#!/bin/bash
# Compila e instala o app em ~/Applications. Uso: bash app/build.sh
set -euo pipefail
cd "$(dirname "$0")/.."
BUILD="$(mktemp -d)"
APP="$BUILD/Keel.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/engine/moodlesync"
swiftc -O -parse-as-library app/main.swift -o "$APP/Contents/MacOS/MoodleSync"
cp moodlesync/*.py "$APP/Contents/Resources/engine/moodlesync/"

cp app/assets/calm.png app/assets/offline.png app/assets/done.png app/assets/menubar-*.png "$APP/Contents/Resources/"
for f in app/assets/welcome-*.jpg; do
  if [ -f "$f" ]; then cp "$f" "$APP/Contents/Resources/"; fi
done
VERSION="$(cat VERSION)"
SET="$BUILD/AppIcon.iconset"; mkdir "$SET"
for s in 16 32 128 256 512; do
  sips -z $s $s app/assets/AppIcon.png --out "$SET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2)); sips -z $d $d app/assets/AppIcon.png --out "$SET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$SET" -o "$APP/Contents/Resources/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleDevelopmentRegion</key><string>en</string>
  <key>CFBundleLocalizations</key><array><string>en</string><string>pt-BR</string></array>
  <key>CFBundleIdentifier</key><string>local.moodlesync.app</string>
  <key>CFBundleName</key><string>Keel</string>
  <key>CFBundleExecutable</key><string>MoodleSync</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSCalendarsFullAccessUsageDescription</key><string>Show classes, rooms and exams from your school calendar. Keel only reads it.</string>
  <key>CFBundleURLTypes</key><array><dict>
    <key>CFBundleURLName</key><string>Keel</string>
    <key>CFBundleURLSchemes</key><array><string>moodlesync</string></array>
  </dict></array>
</dict></plist>
PLIST
# o macOS pede a permissao do Calendario no idioma do sistema
mkdir -p "$APP/Contents/Resources/en.lproj" "$APP/Contents/Resources/pt-BR.lproj"
echo '"NSCalendarsFullAccessUsageDescription" = "Show classes, rooms and exams from your school calendar. Keel only reads it.";' \
  > "$APP/Contents/Resources/en.lproj/InfoPlist.strings"
echo '"NSCalendarsFullAccessUsageDescription" = "Mostrar aulas, salas e provas do calendário da escola. O Keel só lê.";' \
  > "$APP/Contents/Resources/pt-BR.lproj/InfoPlist.strings"
# com o runtime protegido, o Calendario so abre com este direito na assinatura
cat > "$BUILD/keel.entitlements" <<ENT
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>com.apple.security.personal-information.calendars</key><true/></dict></plist>
ENT
codesign --force --options runtime --entitlements "$BUILD/keel.entitlements" --sign - "$APP"
mkdir -p "$HOME/Applications"
rm -rf "$HOME/Applications/Keel.app"
ditto "$APP" "$HOME/Applications/Keel.app"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$HOME/Applications/Keel.app"
rm -rf "$BUILD"
if [ -d .git ]; then echo "$VERSION" > .installed; fi
case "$(defaults read -g AppleLanguages 2>/dev/null | sed -n 2p)" in
  *pt*) echo "Instalado em $HOME/Applications/Keel.app" ;;
  *) echo "Installed at $HOME/Applications/Keel.app" ;;
esac

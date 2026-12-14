#!/bin/bash
# Build Unscripted.app (the see-through Mac window with your webcam and Record) and put it in ~/Applications.
#   bash mac/build.sh              # -> ~/Applications/Unscripted.app
#   bash mac/build.sh /some/dir    # -> /some/dir/Unscripted.app
# Open another talk: open -a Unscripted --args my-video
# Needs the Xcode Command Line Tools (xcode-select --install). The app runs listener.py from this folder,
# so keep the folder where it is, or build again after moving it.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
HOME_DIR="$(cd "$HERE/.." && pwd)"
DEST="${1:-$HOME/Applications}"
APP="$DEST/Unscripted.app"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/unscripted-build.XXXXXX")"

echo "1/4 compiling"
TMPDIR="$WORK" swiftc -O "$HERE/main.swift" -o "$WORK/Unscripted" -framework Cocoa -framework WebKit -framework AVFoundation

echo "2/4 icon"
PNG="$WORK/icon.png"
if command -v rsvg-convert >/dev/null 2>&1; then rsvg-convert -w 1024 -h 1024 "$HERE/icon.svg" -o "$PNG"
else qlmanage -t -s 1024 -o "$WORK" "$HERE/icon.svg" >/dev/null 2>&1 && mv "$WORK/icon.svg.png" "$PNG" || true; fi
if [ -f "$PNG" ]; then
  ICONSET="$WORK/Unscripted.iconset"; mkdir -p "$ICONSET"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$PNG" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
    d=$((s*2)); sips -z $d $d "$PNG" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$WORK/Unscripted.icns"
fi

echo "3/4 packaging"
NEW="$WORK/Unscripted.app"
mkdir -p "$NEW/Contents/MacOS" "$NEW/Contents/Resources"
cp "$WORK/Unscripted" "$NEW/Contents/MacOS/Unscripted"
[ -f "$WORK/Unscripted.icns" ] && cp "$WORK/Unscripted.icns" "$NEW/Contents/Resources/Unscripted.icns"
cat > "$NEW/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Unscripted</string>
  <key>CFBundleDisplayName</key><string>Unscripted</string>
  <key>CFBundleIdentifier</key><string>io.github.kalaniandrez.unscripted</string>
  <key>CFBundleExecutable</key><string>Unscripted</string>
  <key>CFBundleIconFile</key><string>Unscripted</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>CFBundleVersion</key><string>$(date +%Y%m%d%H%M)</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>UnscriptedHome</key><string>$HOME_DIR</string>
  <key>NSMicrophoneUsageDescription</key><string>Unscripted listens to what you say to check off your points, and records your voice when you press Record. Audio never leaves your Mac.</string>
  <key>NSCameraUsageDescription</key><string>Unscripted shows your camera beside your points and records it when you press Record.</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST
codesign --force --deep -s - "$NEW" >/dev/null 2>&1 || echo "  (not signed)"

echo "4/4 installing"
mkdir -p "$DEST"
[ -d "$APP" ] && mv "$APP" "$WORK/Unscripted-previous.app"   # the old build goes to the temp folder, which macOS clears
mv "$NEW" "$APP"
touch "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true
echo "done: $APP"

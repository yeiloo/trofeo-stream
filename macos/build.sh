#!/bin/zsh
# Build "Trofeo Stream.app" (universal) plus a .dmg and .zip in ../dist.
#   ./build.sh                 ad-hoc signature (macOS asks for screen recording again after each rebuild)
#   SIGN_IDENTITY="Developer ID Application: …" ./build.sh   sign with your certificate
#   NOTARY_PROFILE=… ./build.sh                              also notarize (xcrun notarytool store-credentials)
set -euo pipefail
cd "${0:A:h}"

VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ../trofeo_stream/__init__.py)
BUILD_NUMBER=$(git rev-list --count HEAD 2>/dev/null || echo 1)
DIST=../dist
APP="$DIST/Trofeo Stream.app"
WORK=.build/package

print "==> Self-test"
swift build --product trofeo-selftest
.build/debug/trofeo-selftest

print "==> Compile (arm64 + x86_64)"
swift build -c release --arch arm64 --arch x86_64 --product TrofeoStream
BIN=$(swift build -c release --arch arm64 --arch x86_64 --show-bin-path)/TrofeoStream

print "==> Icon"
rm -rf "$WORK" && mkdir -p "$WORK/AppIcon.iconset"
swift Tools/make-icon.swift "$WORK/icon-1024.png" 1024
for size in 16 32 128 256 512; do
    sips -z $size $size "$WORK/icon-1024.png" --out "$WORK/AppIcon.iconset/icon_${size}x${size}.png" >/dev/null
    sips -z $((size * 2)) $((size * 2)) "$WORK/icon-1024.png" --out "$WORK/AppIcon.iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$WORK/AppIcon.iconset" -o "$WORK/AppIcon.icns"

print "==> Bundle"
mkdir -p "$DIST"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/TrofeoStream"
# Drop debug symbols: they carry absolute build paths (user name, folders).
strip -S -x "$APP/Contents/MacOS/TrofeoStream"
cp "$WORK/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD_NUMBER/" Resources/Info.plist > "$APP/Contents/Info.plist"
plutil -lint "$APP/Contents/Info.plist" >/dev/null

print "==> Sign"
if [[ -n "${SIGN_IDENTITY:-}" ]]; then
    codesign --force --options runtime --timestamp --sign "$SIGN_IDENTITY" "$APP"
else
    codesign --force --sign - "$APP"
fi
codesign --verify --strict "$APP"

print "==> Package"
ZIP="$DIST/TrofeoStream-$VERSION-macos.zip"
DMG="$DIST/TrofeoStream-$VERSION-macos.dmg"
rm -f "$ZIP" "$DMG"
ditto -c -k --keepParent "$APP" "$ZIP"
STAGE="$WORK/dmg"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -quiet -volname "Trofeo Stream" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
if [[ -n "${SIGN_IDENTITY:-}" ]]; then
    codesign --force --sign "$SIGN_IDENTITY" "$DMG"
fi
if [[ -n "${NOTARY_PROFILE:-}" ]]; then
    xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$DMG"
fi
print "$APP\n$DMG\n$ZIP"

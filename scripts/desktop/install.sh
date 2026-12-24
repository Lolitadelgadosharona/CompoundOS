#!/bin/bash
# Puts a CompoundOS app on the desktop. Run it again after moving this folder.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
app=${1:-$HOME/Desktop/CompoundOS.app}
id=local.compoundos.desktop
case "$repo" in *[\"\\\|\&]*) echo "This folder's name has a character the app cannot use." >&2; exit 1 ;; esac
if [ -e "$app" ] && [ "$(defaults read "$app/Contents/Info" CFBundleIdentifier 2>/dev/null)" != "$id" ]; then
  echo "$app exists and was not made by this script." >&2
  exit 1
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
sed "s|@REPO@|$repo|" "$repo/scripts/desktop/CompoundOS.applescript" > "$work/app.applescript"
osacompile -s -o "$work/CompoundOS.app" "$work/app.applescript"

swift "$repo/scripts/desktop/icon.swift" "$work/icon.png"
mkdir "$work/icon.iconset"
for size in 16 32 128 256 512; do
  sips -z $size $size "$work/icon.png" --out "$work/icon.iconset/icon_${size}x${size}.png" >/dev/null
  sips -z $((size * 2)) $((size * 2)) "$work/icon.png" --out "$work/icon.iconset/icon_${size}x${size}@2x.png" >/dev/null
done
contents="$work/CompoundOS.app/Contents"
iconutil -c icns "$work/icon.iconset" -o "$contents/Resources/applet.icns"
rm -f "$contents/Resources/Assets.car"
plutil -remove CFBundleIconName "$contents/Info.plist" 2>/dev/null || true
plutil -replace CFBundleIdentifier -string "$id" "$contents/Info.plist"
plutil -replace CFBundleName -string CompoundOS "$contents/Info.plist"
xattr -cr "$work/CompoundOS.app"
codesign --force --sign - "$work/CompoundOS.app" 2>/dev/null

rm -rf "$app"
mv "$work/CompoundOS.app" "$app"
echo "$app"

#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
tool=${APPIMAGETOOL:-appimagetool}
arch=$(uname -m)
build="$root/build"
appdir="$build/LenovoM600sQi.AppDir"
output="$root/dist/Lenovo-M600s-Qi-$arch.AppImage"
share="$appdir/usr/share/lenovo-m600s-qi"

rm -rf -- "$appdir"
mkdir -p -- "$root/dist" "$appdir/usr/bin" "$share"

install -m755 "$root/m600s_app.py" "$share/m600s_app.py"
install -m644 "$root/m600s_dialogs.py" "$root/m600s_hid.py" "$root/99-lenovo-m600s-qi.rules" "$root/README.md" "$share/"
cp -a "$root/assets" "$share/"
install -m755 "$root/AppRun" "$appdir/AppRun"
ln -sfn ../../AppRun "$appdir/usr/bin/lenovo-m600s-qi"
install -m644 "$root/lenovo-m600s-qi.desktop" "$appdir/lenovo-m600s-qi.desktop"
install -m644 "$root/assets/app_icon.png" "$appdir/lenovo-m600s-qi.png"
ln -sfn lenovo-m600s-qi.png "$appdir/.DirIcon"

stage=$(mktemp -d "$root/dist/.package.XXXXXX")
staged="$stage/${output##*/}"
trap 'rm -f -- "$staged"; rmdir -- "$stage"' EXIT
ARCH="$arch" APPIMAGE_EXTRACT_AND_RUN=1 "$tool" --no-appstream "$appdir" "$staged"
chmod +x "$staged"
mv -fT -- "$staged" "$output"
echo "Built $output"

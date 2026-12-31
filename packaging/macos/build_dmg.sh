#!/usr/bin/env bash
# 构建 Open Personal Agent.app（常用名 Open-Pagent）并生成 macOS DMG 安装包。
# 用法：packaging/macos/build_dmg.sh [输出 DMG 路径]
# 环境变量：VERSION（默认读取 pyproject.toml）、SKIP_PYINSTALLER=1 复用已有 PyInstaller 产物。
set -euo pipefail

cd "$(dirname "$0")/../.."
REPO="$PWD"
BUILD="$REPO/packaging/macos/build"
APP="$BUILD/Open Personal Agent.app"
ASSETS="$BUILD/assets"
VERSION="${VERSION:-$(.venv/bin/python -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")}"
OUT_DMG="${1:-$REPO/Open-Pagent-${VERSION}-macOS-arm64.dmg}"
STAGING="$BUILD/dmg-staging"
RW_DMG="$BUILD/opa-rw.dmg"
MOUNT_POINT="$BUILD/dmg-mount"
VOL_NAME="Open-Pagent 安装器"

echo "==> 版本 $VERSION"
echo "==> 1/5 生成图标与安装背景"
.venv/bin/python packaging/macos/gen_assets.py "$ASSETS"

if [[ "${SKIP_PYINSTALLER:-0}" != "1" ]]; then
  echo "==> 2/5 PyInstaller 打包内置服务与节点 CLI"
  .venv/bin/pyinstaller --noconfirm --clean --onedir --name opaa-server \
    --distpath "$BUILD/pyinstaller-dist" \
    --workpath "$BUILD/pyinstaller-work" \
    --specpath "$BUILD" \
    --paths "$REPO" \
    --add-data "$REPO/apps/server/opaa/static:apps/server/opaa/static" \
    --add-data "$REPO/core/agent/builtin_skills:core/agent/builtin_skills" \
    --add-data "$REPO/runtime/cloud:runtime/cloud" \
    --add-data "$REPO/runtime/channels:runtime/channels" \
    --collect-submodules uvicorn \
    --hidden-import runtime.nodes.connector \
    --hidden-import pyautogui --hidden-import pyscreeze --hidden-import pytweening \
    --hidden-import mouseinfo --hidden-import pygetwindow --hidden-import pymsgbox \
    --hidden-import Quartz --hidden-import AppKit --hidden-import Foundation \
    --hidden-import objc --hidden-import ApplicationServices --hidden-import CoreFoundation \
    --hidden-import PIL --hidden-import PIL.Image --hidden-import PIL.ImageDraw --hidden-import PIL.ImageFilter \
    packaging/macos/server_entry.py > "$BUILD/pyinstaller.log" 2>&1
else
  echo "==> 2/5 复用已有 PyInstaller 产物"
fi

echo "==> 3/5 编译 Open Personal Agent.app（Swift + WKWebView）"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
swiftc -O -swift-version 5 packaging/macos/OPAAApp/main.swift \
  -o "$APP/Contents/MacOS/Open-Pagent" -framework Cocoa -framework WebKit

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key><string>zh_CN</string>
  <key>CFBundleDisplayName</key><string>Open Personal Agent</string>
  <key>CFBundleExecutable</key><string>Open-Pagent</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleIdentifier</key><string>com.opa.desktop</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>Open-Pagent</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleVersion</key><string>${VERSION}</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSMultipleInstancesProhibited</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSHumanReadableCopyright</key><string>Open Personal Agent · 开源个人智能体</string>
  <key>NSAppTransportSecurity</key>
  <dict><key>NSAllowsArbitraryLoads</key><true/></dict>
</dict>
</plist>
PLIST
printf 'APPL????' > "$APP/Contents/PkgInfo"
cp "$ASSETS/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
mkdir -p "$APP/Contents/Resources/server"
cp -R "$BUILD/pyinstaller-dist/opaa-server/." "$APP/Contents/Resources/server/"

echo "==> 4/5 Ad-hoc 签名并校验"
codesign --force --deep --sign - "$APP" > /dev/null
codesign --verify --deep --strict "$APP"
echo "    Open Personal Agent.app 大小：$(du -sh "$APP" | cut -f1)"

echo "==> 5/5 制作 DMG 并写入 Finder 安装布局"
# 先卸载同名旧卷，避免挂载名变成 “OPAA 安装器 1” 导致布局写错卷
for old_volume in /Volumes/"$VOL_NAME"*; do
  if [ -d "$old_volume" ]; then hdiutil detach "$old_volume" -force > /dev/null 2>&1 || true; fi
done
rm -rf "$STAGING" "$RW_DMG" "$OUT_DMG"
mkdir -p "$STAGING/.background"
cp -R "$APP" "$STAGING/$(basename "$APP")"
cp "$ASSETS/background.png" "$STAGING/.background/background.png"
ln -s /Applications "$STAGING/Applications"
SetFile -a V "$STAGING/.background" || true

hdiutil create -volname "$VOL_NAME" -srcfolder "$STAGING" -ov -format UDRW -fs HFS+ "$RW_DMG" > /dev/null
ATTACH_OUT=$(hdiutil attach -readwrite -noverify -noautoopen "$RW_DMG")
MOUNT_POINT=$(printf '%s\n' "$ATTACH_OUT" | tail -1 | awk -F '\t' '{print $NF}')
echo "    已挂载到：$MOUNT_POINT"
if [ "$(basename "$MOUNT_POINT")" != "$VOL_NAME" ]; then
  echo "错误：卷名不是预期的 $VOL_NAME，而是 $(basename "$MOUNT_POINT")，仍存在同名旧卷" >&2
  hdiutil detach "$MOUNT_POINT" -force > /dev/null 2>&1 || true
  exit 1
fi
sleep 1

osascript <<APPLESCRIPT
tell application "Finder"
  tell disk "$VOL_NAME"
    open
    set current view of container window to icon view
    delay 1
    set toolbar visible of container window to false
    set statusbar visible of container window to false
    set bounds of container window to {360, 150, 1080, 690}
    set viewOptions to the icon view options of container window
    set arrangement of viewOptions to not arranged
    set icon size of viewOptions to 128
    set text size of viewOptions to 14
    set background picture of viewOptions to file ".background:background.png"
    set position of item "Open Personal Agent.app" of container window to {170, 230}
    set position of item "Applications" of container window to {550, 230}
    update without registering applications
    delay 2
    close
  end tell
end tell
APPLESCRIPT

# Finder 写布局时会清掉 .VolumeIcon.icns，因此卷图标必须在布局完成后再写入
cp "$ASSETS/AppIcon.icns" "$MOUNT_POINT/.VolumeIcon.icns"
SetFile -a C "$MOUNT_POINT"
sync
sleep 1
hdiutil detach "$MOUNT_POINT" -force > /dev/null
hdiutil convert "$RW_DMG" -format UDZO -imagekey zlib-level=9 -o "$OUT_DMG" > /dev/null
rm -f "$RW_DMG"
rm -rf "$STAGING"

echo "==> 完成：${OUT_DMG}（$(du -h "${OUT_DMG}" | cut -f1)）"

#!/bin/bash
# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
#
# Build the program the macOS service starts: Python, running as "OpenEye".
#
# macOS asks once whether an app may reach devices on the local network, and
# ties the answer to the UUID inside the program file. A service that starts
# Homebrew's Python loses that permission when Homebrew updates Python: the new
# file has a new UUID but the same name, so macOS blocks it without asking and
# every network camera fails with "No route to host".
#
# The bundle identifier includes the UUID, so a rebuilt launcher is a new app to
# macOS, which asks again. A launcher that still works is kept for the same
# reason: replacing it would cost the user the permission they gave.
#
# Usage: build-service-launcher.sh <venv> <path of OpenEye.app to create>
# Start it with __PYVENV_LAUNCHER__=<venv>/bin/python3 in the environment.
# Exits non-zero, leaving nothing behind, if no launcher can be built.
set -euo pipefail

VENV="$1"
APP="$2"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$VENV/bin/python3"

runs_in_venv() {
    [ -x "$1" ] && __PYVENV_LAUNCHER__="$PYTHON" "$1" -c \
        'import os, sys; sys.exit(not os.path.samefile(sys.prefix, sys.argv[1]))' "$VENV" 2>/dev/null
}

if runs_in_venv "$APP/Contents/MacOS/OpenEye" && codesign --verify "$APP" 2>/dev/null; then
    exit 0
fi

LIBRARY="$("$PYTHON" -c 'import sys, sysconfig
name = sysconfig.get_config_var("PYTHONFRAMEWORK")
print(f"{sys.base_prefix}/{name}" if name else "")')"
INCLUDE="$("$PYTHON" -c 'import sysconfig; print(sysconfig.get_path("include"))')"
if [ -z "$LIBRARY" ] || [ ! -f "$LIBRARY" ]; then
    echo "this Python is not a macOS framework build" >&2
    exit 1
fi
# /usr/bin/clang exists without the developer tools, and then opens a dialog.
xcode-select -p >/dev/null 2>&1 || { echo "the Xcode command line tools are not installed" >&2; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
NEW="$WORK/OpenEye.app"
BIN="$NEW/Contents/MacOS/OpenEye"
mkdir -p "$NEW/Contents/MacOS"

clang -O1 "-I$INCLUDE" "$HERE/openeye_launcher.c" "$LIBRARY" -o "$BIN"
# Link through the path that stays valid when Homebrew updates Python.
LINKED="$(otool -L "$BIN" | awk 'NR > 1 && /Python/ { print $1; exit }')"
[ "$LINKED" = "$LIBRARY" ] || install_name_tool -change "$LINKED" "$LIBRARY" "$BIN" 2>/dev/null

UUID="$(otool -l "$BIN" | awk '$1 == "uuid" { print tolower($2); exit }')"
[ -n "$UUID" ] || { echo "the launcher has no UUID" >&2; exit 1; }
IDENTIFIER="com.smartindustries.openeye.service.$UUID"

cat > "$NEW/Contents/Info.plist" << PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>$IDENTIFIER</string>
  <key>CFBundleName</key><string>OpenEye</string>
  <key>CFBundleDisplayName</key><string>OpenEye</string>
  <key>CFBundleExecutable</key><string>OpenEye</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSUIElement</key><true/>
  <key>NSLocalNetworkUsageDescription</key><string>OpenEye connects to the cameras on your network.</string>
  <key>NSCameraUsageDescription</key><string>OpenEye records from cameras connected to this Mac.</string>
  <key>NSMicrophoneUsageDescription</key><string>OpenEye records sound with video when you turn that on.</string>
</dict></plist>
PLIST_EOF
codesign --force --sign - --identifier "$IDENTIFIER" "$NEW" 2>/dev/null

runs_in_venv "$BIN" || { echo "the launcher does not start" >&2; exit 1; }

mkdir -p "$(dirname "$APP")"
rm -rf "$APP"
mv "$NEW" "$APP"

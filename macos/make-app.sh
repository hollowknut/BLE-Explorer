#!/bin/bash
# Build "BLE Explorer.app" (in ~/Applications, or at $BLE_EXPLORER_APP): the
# small app the explorer runs inside on macOS.
#
# macOS stops a Bluetooth scan started from Terminal, because Terminal does not
# declare Bluetooth use (Python dies with "attempted to access privacy-sensitive
# data without a usage description"). An app that declares
# NSBluetoothAlwaysUsageDescription may scan once you click Allow on its first run.
#
# The app's program never changes: it runs the command start.sh leaves in
# ~/Library/Application Support/BLE Explorer/command. Moving this folder or
# switching Python needs no rebuild, so macOS keeps the Bluetooth permission.
set -euo pipefail

app="${BLE_EXPLORER_APP:-$HOME/Applications/BLE Explorer.app}"
mkdir -p "$app/Contents/MacOS"

cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>local.ble-explorer</string>
  <key>CFBundleName</key><string>BLE Explorer</string>
  <key>CFBundleExecutable</key><string>ble-explorer</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSUIElement</key><true/>
  <key>NSBluetoothAlwaysUsageDescription</key><string>BLE Explorer scans for Bluetooth devices and connects to the one you pick.</string>
</dict>
</plist>
PLIST

cat > "$app/Contents/MacOS/ble-explorer" <<'LAUNCHER'
#!/bin/bash
# Runs the command start.sh left in ~/Library/Application Support/BLE Explorer/command
# (one argument per line). Output goes to ~/Library/Logs/BLE Explorer.log.
support="$HOME/Library/Application Support/BLE Explorer"
[ -f "$support/command" ] || exit 64
args=()
while IFS= read -r line || [ -n "$line" ]; do args+=("$line"); done < "$support/command"
mkdir -p "$HOME/Library/Logs"
echo $$ > "$support/pid"
exec "${args[@]}" >> "$HOME/Library/Logs/BLE Explorer.log" 2>&1
LAUNCHER
chmod +x "$app/Contents/MacOS/ble-explorer"

codesign --force --sign - "$app" >/dev/null 2>&1 || true
echo "$app"

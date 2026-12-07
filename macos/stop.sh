#!/bin/bash
# Stop the BLE Explorer that macos/start.sh started (it lets go of the device first).
set -euo pipefail

support="$HOME/Library/Application Support/BLE Explorer"
pid="$(cat "$support/pid" 2>/dev/null || true)"
cmdline=""
if [ -n "$pid" ]; then cmdline="$(ps -p "$pid" -o command= 2>/dev/null || true)"; fi
case "$cmdline" in
  *ble_explorer.py*)
    kill "$pid"
    echo "Stopped BLE Explorer (pid $pid)."
    ;;
  *)
    echo "BLE Explorer is not running."
    ;;
esac
rm -f "$support/pid"

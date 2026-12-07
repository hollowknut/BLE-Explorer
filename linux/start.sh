#!/bin/sh
# Start BLE Explorer on Linux and open its page.
#
#   sh linux/start.sh [--port 8771] [--no-browser]
#
# The first run makes a .venv folder next to ble_explorer.py and installs
# bleak and aiohttp into it, which needs the internet once. The explorer then
# runs in this terminal: stop it with Ctrl+C. It needs BlueZ, the Linux
# Bluetooth service. To use another Python that has bleak and aiohttp, set
# BLE_EXPLORER_PYTHON to it.
set -eu
cd "$(dirname "$0")/.."

if [ "$(uname -s)" != Linux ]; then
  printf '%s\n' "This script is for Linux. On macOS run: bash macos/start.sh   On Windows: windows\\start.bat" >&2
  exit 2
fi

if [ -n "${BLE_EXPLORER_PYTHON:-}" ]; then
  python=$BLE_EXPLORER_PYTHON
  if ! "$python" -c 'import bleak, aiohttp' 2>/dev/null; then
    echo "$python cannot import bleak and aiohttp. Run: $python -m pip install -r requirements.txt" >&2
    exit 2
  fi
else
  python=.venv/bin/python
  if ! "$python" -c 'import bleak, aiohttp' 2>/dev/null; then
    if ! "$python" -m pip --version >/dev/null 2>&1; then
      base=$(command -v python3 || true)
      if [ -z "$base" ] || ! "$base" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
        echo "BLE Explorer needs Python 3.10 or newer as python3${base:+ (this one is $("$base" -V 2>&1))}." >&2
        echo "Install it with your package manager, then run this again." >&2
        exit 2
      fi
      echo "Setting up .venv for BLE Explorer, the first time only ..."
      if ! "$base" -m venv --clear .venv; then
        echo "Could not make .venv. On Debian or Ubuntu: sudo apt install python3-venv, then run this again." >&2
        exit 2
      fi
    fi
    echo "Installing bleak and aiohttp into .venv ..."
    "$python" -m pip install --disable-pip-version-check -r requirements.txt
  fi
fi
exec "$python" ble_explorer.py --open "$@"

#!/bin/bash
# Start BLE Explorer on macOS and open its page.
#
#   bash macos/start.sh [--port 8771] [--no-browser]
#
# The first run makes a .venv folder next to ble_explorer.py and installs
# bleak and aiohttp into it, which needs the internet once. The explorer runs
# inside "BLE Explorer.app" (built by make-app.sh on first use): the first scan
# shows "BLE Explorer would like to use Bluetooth"; click Allow, once.
# Stop it with: bash macos/stop.sh
# To use another Python that has bleak and aiohttp, set BLE_EXPLORER_PYTHON to it.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/.." && pwd)"
app="${BLE_EXPLORER_APP:-$HOME/Applications/BLE Explorer.app}"
support="$HOME/Library/Application Support/BLE Explorer"
log="$HOME/Library/Logs/BLE Explorer.log"
port=8771
browser=1
while [ $# -gt 0 ]; do
  case "$1" in
    --port) port="${2:?--port needs a number}"; shift 2 ;;
    --no-browser) browser=0; shift ;;
    -h|--help) awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done
url="http://127.0.0.1:$port"

running_pid() {
  local pid
  pid="$(cat "$support/pid" 2>/dev/null || true)"
  [ -n "$pid" ] || return 1
  case "$(ps -p "$pid" -o command= 2>/dev/null || true)" in
    *ble_explorer.py*) echo "$pid" ;;
    *) return 1 ;;
  esac
}

if pid="$(running_pid)"; then
  echo "BLE Explorer is already running (pid $pid): $url"
  echo "Stop it with: bash \"$here/stop.sh\""
  if [ "$browser" = 1 ]; then open "$url"; fi
  exit 0
fi

# A Python with bleak and aiohttp: $BLE_EXPLORER_PYTHON if set, else this
# folder's .venv, which the first run makes with python3 (3.10 or newer).
if [ -n "${BLE_EXPLORER_PYTHON:-}" ]; then
  python="$(command -v "$BLE_EXPLORER_PYTHON" || true)"
  if [ -z "$python" ] || ! "$python" -c "import bleak, aiohttp" 2>/dev/null; then
    echo "$BLE_EXPLORER_PYTHON cannot import bleak and aiohttp. Run: $BLE_EXPLORER_PYTHON -m pip install -r \"$root/requirements.txt\"" >&2
    exit 2
  fi
  # Absolute, without following a venv's symlink: the app starts with no PATH.
  python="$(cd "$(dirname "$python")" && pwd)/$(basename "$python")"
else
  python="$root/.venv/bin/python"
  if ! "$python" -c "import bleak, aiohttp" 2>/dev/null; then
    if ! "$python" -m pip --version >/dev/null 2>&1; then
      base="$(command -v python3 || true)"
      if [ -z "$base" ] || ! "$base" -c "import sys; sys.exit(sys.version_info < (3, 10))" 2>/dev/null; then
        echo "BLE Explorer needs Python 3.10 or newer as python3${base:+ (this one is $("$base" -V 2>&1))}." >&2
        echo "Install it from https://www.python.org/downloads/ or with Homebrew (brew install python), then run this again." >&2
        exit 2
      fi
      echo "Setting up .venv for BLE Explorer, the first time only ..."
      "$base" -m venv --clear "$root/.venv"
    fi
    echo "Installing bleak and aiohttp into .venv ..."
    "$python" -m pip install --disable-pip-version-check -r "$root/requirements.txt"
  fi
fi

[ -d "$app" ] || bash "$here/make-app.sh" >/dev/null
mkdir -p "$support" "$(dirname "$log")"
touch "$log"
from=$(( $(wc -l < "$log") + 1 ))
printf '%s\n' "$python" -u "$root/ble_explorer.py" --port "$port" > "$support/command"
rm -f "$support/pid"
open -n -g "$app"

up=0
for _ in $(seq 1 40); do
  if curl -fsS -o /dev/null "$url/" 2>/dev/null; then up=1; break; fi
  pid="$(cat "$support/pid" 2>/dev/null || true)"
  if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then break; fi  # it started and stopped
  sleep 0.5
done
if [ "$up" != 1 ]; then
  echo "BLE Explorer did not start. Its log ($log):" >&2
  tail -n +"$from" "$log" >&2
  exit 1
fi

echo "BLE Explorer: $url"
echo "Log: $log"
echo "Stop it with: bash \"$here/stop.sh\""
if [ "$browser" = 1 ]; then open "$url"; fi

# BLE Explorer

See what a Bluetooth Low Energy device says, byte by byte, before you write an
app for it.

Bluetooth tells you where a device keeps its data: services and
characteristics, numbered slots you can read, write or listen to. It does not
tell you what the bytes in them mean. BLE Explorer is for that gap. It connects
to the device you pick, listens to every slot that can send, and shows each
frame in your browser with the bytes that changed highlighted and every 2- and
3-byte window read as a number. Step on the scale, put the ring on or start the
belt, and watch which bytes move.

It was used to work out the protocols of a smart ring, a body-composition scale
and a walking-pad treadmill before building app features on them.

It runs on Windows, macOS and Linux.

![BLE Explorer connected to a treadmill: its GATT table on the left, its live frames on the right](docs/screenshot.jpg)

## What it does

1. **Scan** (6 seconds): every device advertising nearby, with its name, signal
   strength (RSSI) and advertised services, strongest first.
2. **Connect** to one: its full GATT table, every service and characteristic
   with what it allows (read, write, notify, indicate).
3. **Listen**: every characteristic that can notify or indicate is subscribed.
   Each frame shows as hex (the bytes that changed since that characteristic's
   last frame in orange), as ASCII, and as every 2- and 3-byte window read
   big- and little-endian. Values from 100 to 60,000 are green, the range where
   weights, heart rates and step counts tend to land. Tick "only changing
   bytes" to dim the rest.
4. **Read** any readable characteristic, or **write** raw hex to a writable
   one, and watch how the device answers.

## Start it

You need Python 3.10 or newer and a computer with Bluetooth LE (almost every
laptop has it; a desktop may need a USB adapter). Each system has a start
script. Its first run makes a `.venv` folder here and installs the two packages
the explorer uses, [bleak](https://github.com/hbldh/bleak) (Bluetooth) and
[aiohttp](https://github.com/aio-libs/aiohttp) (the page), which needs the
internet once. Every run then starts the explorer and opens
http://127.0.0.1:8771 in your browser.

### Windows

1. Install Python 3.10 or newer from
   [python.org](https://www.python.org/downloads/). The installer's default
   choices are fine.
2. Turn Bluetooth on: Settings › Bluetooth & devices.
3. Double-click `windows\start.bat`.

The explorer runs in that window. Stop it with Ctrl+C (then answer Y), or close
the window. From a terminal you can pass options:
`windows\start.bat --port 8772 --no-browser`.

- If Windows warns before running a file from the internet ("Windows protected
  your PC"), click **More info**, then **Run anyway**. `start.bat` is plain
  text: open it in Notepad to read it first. To skip the warning, right-click
  the downloaded zip, choose **Properties**, tick **Unblock**, then extract it.
- Run it in Windows itself, not in WSL: WSL has no Bluetooth.
- bleak supports Windows 11. Windows 10 may still work, but bleak no longer
  lists it.

### macOS

```bash
bash macos/start.sh
```

It starts the explorer and opens the page. Stop it with `bash macos/stop.sh`.

Why a script: macOS can stop a Bluetooth scan started from Terminal. When
Terminal is the app answerable for Python, Terminal has to declare Bluetooth
use, and it does not, so Python dies with "attempted to access
privacy-sensitive data without a usage description". `start.sh` runs the
explorer inside a tiny app that does declare it, `BLE Explorer.app`, which it
builds in `~/Applications` the first time (`macos/make-app.sh`). The first
scan asks to use Bluetooth, in the name of BLE Explorer or, with some Pythons
(Homebrew's, for one), of Python itself: click **Allow**, once.

- Python: `python3` must be 3.10 or newer. The one that comes with macOS's
  developer tools is older; get one from
  [python.org](https://www.python.org/downloads/) or with `brew install python`.
- Options: `--port 8772`, `--no-browser`.
- Another Python that already has bleak and aiohttp:
  `BLE_EXPLORER_PYTHON=/path/to/python bash macos/start.sh`.
- Log: `~/Library/Logs/BLE Explorer.log`.

### Linux

```bash
sh linux/start.sh
```

The explorer runs in that terminal. Stop it with Ctrl+C. Options:
`--port 8772`, `--no-browser`.

- It needs BlueZ 5.55 or newer, the Linux Bluetooth service, running with the
  adapter on: `systemctl status bluetooth`, `bluetoothctl power on`. Current
  Ubuntu, Debian, Fedora and Raspberry Pi OS have it.
- On Debian and Ubuntu, Python's venv module is a separate package:
  `sudo apt install python3-venv`.
- If a scan fails with an access or permission error, add yourself to the
  bluetooth group (`sudo usermod -aG bluetooth $USER`), then log out and in.
- With no desktop (a Raspberry Pi over SSH, say) no browser opens. Forward the
  port from your own computer, `ssh -L 8771:127.0.0.1:8771 you@the-pi`, then
  open http://127.0.0.1:8771 there.

### By hand

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python ble_explorer.py --open
```

On Windows: `py -3 -m venv .venv`, `.venv\Scripts\pip install -r requirements.txt`,
`.venv\Scripts\python ble_explorer.py --open`. On macOS use `macos/start.sh`
instead (see above). Options: `--port 8772`, `--open`.

## Tips

- **One connection at a time.** Most devices take a single connection, and
  many stop advertising while a phone holds them. Close the device's own app or
  switch the phone's Bluetooth off first.
- **Wake the device.** Many advertise only when in use: a scale when someone
  steps on it, a ring just taken off its charger, a treadmill once switched on.
- **Pairing.** The explorer does not pair. A device that wants an encrypted
  link may drop the connection, or the computer may offer to pair. Think before
  you accept: some devices, smart rings among them, keep a single pairing, and
  pairing one with the computer makes it forget your phone.
- **Addresses.** Windows and Linux show the device's Bluetooth address. macOS
  shows an identifier the Mac makes up for each device instead.
- **Compare with the device's own app.** Use the device with its app, note what
  the app shows (weight, steps, heart rate), then look for those numbers among
  the candidates, in raw units or scaled by 10 or 100.
- **To see what the device's own app sends** (handshakes, commands), capture on
  the phone: on iOS, Apple's Bluetooth logging profile and a sysdiagnose, read
  with PacketLogger; on Android, Developer options › Bluetooth HCI snoop log,
  read with Wireshark.

## Safety

- **A write sends raw bytes.** It can change a device's settings, reset it or
  start a motor. Write only to devices you own. With a treadmill or any other
  machine that moves, write only with someone beside it.
- The server listens on 127.0.0.1 only, and its socket takes commands only from
  its own page, so other websites open in your browser cannot use it.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

On Windows: `.venv\Scripts\python -m unittest discover -s tests -v`. They need
no Bluetooth: a fake radio stands in for bleak.

## Tested on

- **macOS 27, Apple silicon.** Live: scans and a read-only connection to a
  treadmill (GATT table, reads, live frames) with Python 3.11, bleak 3.0.2 and
  aiohttp 3.13.3; scans with Python 3.15, bleak 3.1.0 and aiohttp 3.14.5, in
  the `.venv` that `macos/start.sh` set up from a fresh copy.
- **Windows and Linux:** not yet run on a real machine. The tests pass on
  macOS, `linux/start.sh` among them (with a stand-in Python), and bleak and
  aiohttp install from ready-made packages on Windows (x64, ARM64) and Linux
  (x86-64, ARM64) for Python 3.10 to 3.15.

## Files

| File | What |
| --- | --- |
| `ble_explorer.py` | the server: Bluetooth through bleak, the page and its WebSocket through aiohttp |
| `explorer.html` | the page |
| `windows/start.bat` | sets up and starts it on Windows |
| `macos/` | `start.sh`, `stop.sh`, and `make-app.sh`, which builds the helper app macOS needs for Bluetooth |
| `linux/start.sh` | sets up and starts it on Linux |
| `requirements.txt` | the two packages: bleak and aiohttp |
| `tests/` | the tests, with a fake radio |
| `docs/screenshot.jpg` | the picture above |
| `LICENSE` | the MIT License |

## License

MIT: see [LICENSE](LICENSE).

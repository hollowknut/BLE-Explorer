"""BLE Explorer: connect to a Bluetooth Low Energy device and watch its raw data.

Scan, pick a device, connect: every notify and indicate characteristic is
subscribed, and each frame the device sends streams to the browser as hex and
ASCII, with the bytes that changed since that characteristic's last frame
highlighted and every 2- and 3-byte window read as a big- and little-endian
number (to help spot sensor fields). The page also shows the device's full
GATT table, and can READ any readable characteristic or WRITE raw hex to a
writable one.

Built for working out the protocols of your own devices before building app
features on them. A write sends raw bytes: it can change a device's settings
or start its motor. Write only to devices you own.

Start it with the script for your system (see README.md): windows\\start.bat,
macos/start.sh or linux/start.sh. By hand:
    python ble_explorer.py [--port 8771] [--open]    then open http://127.0.0.1:8771
On macOS use macos/start.sh: macOS stops a Bluetooth scan started from Terminal.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import signal
import sys
import threading
import time
import webbrowser

from aiohttp import WSCloseCode, WSMsgType, web
from bleak import BleakClient, BleakScanner

DEFAULT_PORT = 8771
HOST = "127.0.0.1"  # local only: the page can write to devices
LOCAL_HOSTS = ("127.0.0.1", "localhost")
SIG_BASE_SUFFIX = "-0000-1000-8000-00805f9b34fb"
RSSI_NOT_AVAILABLE = 127  # what Bluetooth (and macOS) report when there is no signal reading
HERE = pathlib.Path(__file__).resolve().parent

clients: set[web.WebSocketResponse] = set()
state: dict = {"client": None, "last": {}}  # last frame's bytes per characteristic, for the diff
tasks: set[asyncio.Task] = set()  # running commands (a task nobody references can be collected)


def short(u) -> str:
    """A Bluetooth SIG UUID in its short form ("2a37"); any other UUID whole, in lower case."""
    u = str(u).lower()
    if not u.endswith(SIG_BASE_SUFFIX):
        return u
    return u[4:8] if u.startswith("0000") else u[:8]


def rssi_of(adv) -> int | None:
    """The advertisement's signal strength in dBm, or None when the radio had no reading."""
    return None if adv.rssi is None or adv.rssi == RSSI_NOT_AVAILABLE else adv.rssi


def ascii_of(b: list[int]) -> str:
    return "".join(chr(x) if 32 <= x < 127 else "." for x in b)


def candidates(b: list[int]) -> list[dict]:
    """Every 2- and 3-byte window as big- and little-endian integers: helps spot sensor fields."""
    out = []
    for i in range(len(b) - 1):
        out.append({"pos": i, "len": 2, "be": (b[i] << 8) | b[i + 1], "le": b[i] | (b[i + 1] << 8)})
    for i in range(len(b) - 2):
        out.append({
            "pos": i, "len": 3,
            "be": (b[i] << 16) | (b[i + 1] << 8) | b[i + 2],
            "le": b[i] | (b[i + 1] << 8) | (b[i + 2] << 16),
        })
    return out


def changed_bytes(prev: list[int] | None, b: list[int]) -> list[int]:
    """Positions that differ from the characteristic's previous frame (all of them for its first)."""
    if not prev:
        return list(range(len(b)))
    return [i for i in range(len(b)) if i >= len(prev) or prev[i] != b[i]]


def origin_allowed(origin: str | None, host: str | None) -> bool:
    """Only the explorer's own page may drive the radio.

    Browsers send an Origin header with every WebSocket handshake, and they let
    any website open a socket to 127.0.0.1: without this check a page in another
    tab could scan, connect and write to your devices. A client that sends no
    Origin is not a browser (a local script) and is let in. The host must be a
    local name too, which stops a DNS-rebinding page whose origin matches its
    own host name.
    """
    if origin is None:
        return True
    if not host:
        return False
    return host.rsplit(":", 1)[0] in LOCAL_HOSTS and origin == f"http://{host}"


async def broadcast(msg: dict):
    dead = []
    for ws in list(clients):
        try:
            await ws.send_str(json.dumps(msg))
        except Exception:
            dead.append(ws)
    for ws in dead:
        clients.discard(ws)


async def do_scan():
    await broadcast({"t": "status", "v": "scanning"})
    try:
        found = await BleakScanner.discover(timeout=6, return_adv=True)
    except Exception as e:
        await broadcast({"t": "status", "v": "error", "detail": str(e) or type(e).__name__})
        return
    devs = []
    for d, adv in found.values():
        devs.append({
            "address": d.address,
            "name": adv.local_name or d.name or "(unknown)",
            "rssi": rssi_of(adv),
            "services": [short(u) for u in (adv.service_uuids or [])],
        })
    devs.sort(key=lambda x: -(x["rssi"] if x["rssi"] is not None else -999))
    await broadcast({"t": "devices", "devices": devs})
    await broadcast({"t": "status", "v": "connected" if state["client"] else "idle"})


async def do_connect(address: str):
    await do_disconnect()
    await broadcast({"t": "status", "v": "connecting", "address": address})
    loop = asyncio.get_running_loop()

    def on_link_lost(c):
        if state["client"] is not c:
            return  # our own disconnect, or a link that never came up
        state["client"] = None
        state["last"] = {}
        asyncio.run_coroutine_threadsafe(
            broadcast({"t": "status", "v": "idle", "detail": "the device ended the link"}), loop)

    client = BleakClient(address, disconnected_callback=on_link_lost, timeout=20)
    try:
        await client.connect()
    except Exception as e:
        await broadcast({"t": "status", "v": "error", "detail": str(e) or type(e).__name__})
        return
    state["client"] = client
    state["last"] = {}

    def on_notify(ch, data: bytearray):
        b = list(data)
        s = short(ch.uuid)
        changed = changed_bytes(state["last"].get(s), b)
        state["last"][s] = b
        asyncio.run_coroutine_threadsafe(broadcast({
            "t": "frame", "char": s, "uuid": str(ch.uuid), "hex": bytes(b).hex(),
            "ascii": ascii_of(b), "cands": candidates(b), "changed": changed, "ts": time.time(),
        }), loop)

    tree = []
    for svc in client.services:
        chs = []
        for ch in svc.characteristics:
            props = list(ch.properties)
            chs.append({"uuid": str(ch.uuid), "short": short(ch.uuid), "props": props})
            if "notify" in props or "indicate" in props:
                try:
                    await client.start_notify(ch, on_notify)
                except Exception:
                    pass  # some refuse, or want pairing first; the table still lists them
        tree.append({"uuid": str(svc.uuid), "short": short(svc.uuid), "chars": chs})
    await broadcast({"t": "gatt", "services": tree})
    await broadcast({"t": "status", "v": "connected", "address": address})


async def do_disconnect():
    c = state.get("client")
    state["client"] = None  # first, so the link-lost callback knows we asked
    state["last"] = {}
    if c:
        try:
            await c.disconnect()
        except Exception:
            pass
    await broadcast({"t": "status", "v": "idle"})


async def do_read(uuid: str):
    c = state.get("client")
    if not c:
        await broadcast({"t": "status", "v": "error", "detail": "no device connected"})
        return
    try:
        b = list(await c.read_gatt_char(uuid))
        await broadcast({
            "t": "read", "char": short(uuid), "uuid": uuid, "hex": bytes(b).hex(),
            "ascii": ascii_of(b), "cands": candidates(b),
        })
    except Exception as e:
        await broadcast({"t": "status", "v": "read-error", "detail": str(e) or type(e).__name__})


async def do_write(uuid: str, hexstr: str, response: bool = True):
    c = state.get("client")
    if not c:
        await broadcast({"t": "status", "v": "error", "detail": "no device connected"})
        return
    try:
        await c.write_gatt_char(uuid, bytes.fromhex(hexstr.replace(" ", "")), response=response)
        await broadcast({"t": "status", "v": "wrote", "detail": f"{short(uuid)} <- {hexstr}"})
    except Exception as e:
        await broadcast({"t": "status", "v": "write-error", "detail": str(e) or type(e).__name__})


def run_command(cmd: dict):
    c = cmd.get("cmd")
    if c == "scan":
        job = do_scan()
    elif c == "connect" and isinstance(cmd.get("address"), str):
        job = do_connect(cmd["address"])
    elif c == "disconnect":
        job = do_disconnect()
    elif c == "read" and isinstance(cmd.get("uuid"), str):
        job = do_read(cmd["uuid"])
    elif c == "write" and isinstance(cmd.get("uuid"), str) and isinstance(cmd.get("hex"), str):
        job = do_write(cmd["uuid"], cmd["hex"], bool(cmd.get("response", True)))
    else:
        return
    task = asyncio.create_task(job)
    tasks.add(task)
    task.add_done_callback(tasks.discard)


async def ws_handler(request: web.Request):
    if not origin_allowed(request.headers.get("Origin"), request.host):
        return web.Response(status=403, text="Only the explorer's own page can use this socket.\n")
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    clients.add(ws)
    await ws.send_str(json.dumps({"t": "status", "v": "idle"}))
    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    cmd = json.loads(msg.data)
                except ValueError:
                    continue
                if isinstance(cmd, dict):
                    run_command(cmd)
            elif msg.type == WSMsgType.ERROR:
                break
    finally:
        clients.discard(ws)
    return ws


async def index(_request):
    return web.FileResponse(HERE / "explorer.html", headers={"Cache-Control": "no-store"})


async def close_pages(_app):
    """On shutdown, close every open page's socket: aiohttp would otherwise wait for them."""
    for ws in list(clients):
        await ws.close(code=WSCloseCode.GOING_AWAY, message=b"server stopped")


def make_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.on_shutdown.append(close_pages)
    return app


def has_desktop(platform: str = sys.platform, env=os.environ) -> bool:
    """False on Linux with no graphical session (over SSH, say), where Python's
    webbrowser would start a text browser inside this terminal."""
    if not platform.startswith("linux"):
        return True
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def open_in_browser(url: str) -> threading.Thread | None:
    """Open the page in this computer's browser, on a thread of its own.

    The thread keeps a slow browser start from holding up the server, and keeps
    whatever opening a browser sets up off the thread bleak runs on (on Windows,
    bleak refuses a thread set up for a GUI). Returns None, having opened
    nothing, when there is no desktop to open it on.
    """
    if not has_desktop():
        return None
    opener = threading.Thread(target=webbrowser.open, args=(url,), daemon=True)
    opener.start()
    return opener


async def serve(port: int, open_page: bool = False, stop: asyncio.Future | None = None) -> int:
    """Serve until `stop` resolves (by default: SIGTERM, or Ctrl+C through asyncio.run)."""
    runner = web.AppRunner(make_app(), shutdown_timeout=2)
    await runner.setup()
    try:
        await web.TCPSite(runner, HOST, port).start()
    except OSError as e:
        await runner.cleanup()
        print(f"Port {port} is in use ({e.strerror}). Is the explorer already running? "
              f"Try --port {port + 1}.", file=sys.stderr, flush=True)
        return 1
    url = f"http://{HOST}:{port}"
    print(f"BLE Explorer: {url}", flush=True)
    if open_page and open_in_browser(url) is None:
        print(f"No desktop here to open a browser on. From another computer: "
              f"ssh -L {port}:{HOST}:{port} <this machine>, then open {url} there.", flush=True)
    if stop is None:
        stop = asyncio.get_running_loop().create_future()
        try:
            asyncio.get_running_loop().add_signal_handler(
                signal.SIGTERM, lambda: stop.done() or stop.set_result(None))
        except (NotImplementedError, RuntimeError):
            pass  # Windows: Ctrl+C, or closing the window, stops it
    try:
        await stop
    finally:
        await do_disconnect()
        await runner.cleanup()
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Watch a Bluetooth LE device's raw data in the browser.")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"local port (default {DEFAULT_PORT})")
    p.add_argument("--open", action="store_true", help="open the page in your browser once it is up")
    p.add_argument("--no-browser", dest="open", action="store_false", help="do not open the page")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return asyncio.run(serve(args.port, open_page=args.open))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())

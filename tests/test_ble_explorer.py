"""Tests for ble_explorer.py. They need no Bluetooth: a fake radio stands in for bleak.

Run from the project folder:  python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import os
import pathlib
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import aiohttp
from aiohttp.test_utils import TestClient, TestServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import ble_explorer as bx  # noqa: E402

SHELL_SCRIPTS = ["macos/start.sh", "macos/stop.sh", "macos/make-app.sh", "linux/start.sh"]

HR_SERVICE = "0000180d-0000-1000-8000-00805f9b34fb"
HR = "00002a37-0000-1000-8000-00805f9b34fb"  # Heart Rate Measurement: notify
BODY = "00002a38-0000-1000-8000-00805f9b34fb"  # Body Sensor Location: read
UART_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
UART_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # a vendor characteristic: write
UART_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # a vendor characteristic: notify


def char(uuid, *props):
    return NS(uuid=uuid, properties=list(props))


def service(uuid, *chars):
    return NS(uuid=uuid, characteristics=list(chars))


def heard(address, name, rssi, services=(), local_name=None):
    """What BleakScanner.discover(return_adv=True) gives for one device."""
    return NS(address=address, name=name), NS(local_name=local_name, rssi=rssi, service_uuids=list(services))


class FakeRadio:
    """Stands in for bleak: what the scan finds, the GATT table, and the clients the explorer made."""

    def __init__(self):
        self.found = {}
        self.services = [
            service(HR_SERVICE, char(HR, "notify"), char(BODY, "read")),
            service(UART_SERVICE, char(UART_RX, "write-without-response", "write"), char(UART_TX, "notify")),
        ]
        self.reads = {BODY: b"\x01"}
        self.connect_error = None
        self.refuse_notify = set()
        self.clients = []

    def scanner(radio):
        class Scanner:
            @staticmethod
            async def discover(timeout=5.0, *, return_adv=False):
                assert return_adv
                return radio.found

        return Scanner

    def client(radio):
        class Client:
            def __init__(self, address, disconnected_callback=None, *, timeout=30):
                self.address = address
                self.on_disconnect = disconnected_callback
                self.subscribed = {}
                self.writes = []
                self.connected = False
                radio.clients.append(self)

            async def connect(self):
                if radio.connect_error:
                    raise radio.connect_error
                self.connected = True

            @property
            def services(self):
                return radio.services

            async def start_notify(self, ch, callback):
                if ch.uuid in radio.refuse_notify:
                    raise RuntimeError("Insufficient authentication")
                self.subscribed[ch.uuid] = (ch, callback)

            async def read_gatt_char(self, uuid):
                return bytearray(radio.reads[uuid])

            async def write_gatt_char(self, uuid, data, response=None):
                self.writes.append((uuid, bytes(data), response))

            async def disconnect(self):
                # bleak calls the disconnected callback for every disconnect, ours included
                was, self.connected = self.connected, False
                if was and self.on_disconnect:
                    self.on_disconnect(self)

            # test helpers
            def send(self, uuid, data):
                ch, callback = self.subscribed[uuid]
                callback(ch, bytearray(data))

            def drop(self):
                self.connected = False
                self.on_disconnect(self)

        return Client


class HelpersTest(unittest.TestCase):
    def test_short_names_a_sig_uuid_by_its_16_bit_form(self):
        self.assertEqual(bx.short(HR), "2a37")
        self.assertEqual(bx.short("0000FFB2-0000-1000-8000-00805F9B34FB"), "ffb2")

    def test_short_keeps_32_bit_sig_uuids_and_vendor_uuids_whole(self):
        self.assertEqual(bx.short("12345678-0000-1000-8000-00805f9b34fb"), "12345678")
        self.assertEqual(bx.short(UART_RX.upper()), UART_RX)

    def test_candidates_read_every_window_both_ways(self):
        self.assertEqual(bx.candidates([0x01, 0x02, 0x03]), [
            {"pos": 0, "len": 2, "be": 0x0102, "le": 0x0201},
            {"pos": 1, "len": 2, "be": 0x0203, "le": 0x0302},
            {"pos": 0, "len": 3, "be": 0x010203, "le": 0x030201},
        ])
        self.assertEqual(bx.candidates([0x07]), [])

    def test_changed_bytes_against_the_previous_frame(self):
        self.assertEqual(bx.changed_bytes(None, [1, 2, 3]), [0, 1, 2])
        self.assertEqual(bx.changed_bytes([1, 2, 3], [1, 9, 3]), [1])
        self.assertEqual(bx.changed_bytes([1, 2], [1, 2, 3, 4]), [2, 3])
        self.assertEqual(bx.changed_bytes([1, 2, 3], [1, 2, 3]), [])

    def test_ascii_shows_printable_bytes_only(self):
        self.assertEqual(bx.ascii_of(list(b"Hi\x00~\x7f")), "Hi.~.")

    def test_only_the_explorers_own_page_may_open_the_socket(self):
        self.assertTrue(bx.origin_allowed("http://127.0.0.1:8771", "127.0.0.1:8771"))
        self.assertTrue(bx.origin_allowed("http://localhost:8771", "localhost:8771"))
        self.assertTrue(bx.origin_allowed(None, "127.0.0.1:8771"))  # not a browser
        self.assertFalse(bx.origin_allowed("https://example.com", "127.0.0.1:8771"))
        self.assertFalse(bx.origin_allowed("null", "127.0.0.1:8771"))
        self.assertFalse(bx.origin_allowed("http://127.0.0.1:9999", "127.0.0.1:8771"))
        self.assertFalse(bx.origin_allowed("http://127.0.0.1:8771", None))
        # DNS rebinding: a website whose own name now points at 127.0.0.1
        self.assertFalse(bx.origin_allowed("http://rebind.example:8771", "rebind.example:8771"))


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.radio = FakeRadio()
        self.saved = (bx.BleakScanner, bx.BleakClient)
        bx.BleakScanner, bx.BleakClient = self.radio.scanner(), self.radio.client()
        bx.state.update(client=None, last={})
        bx.clients.clear()
        self.http = TestClient(TestServer(bx.make_app(), host="127.0.0.1"))
        await self.http.start_server()
        self.origin = f"http://127.0.0.1:{self.http.port}"

    async def asyncTearDown(self):
        await self.http.close()
        bx.BleakScanner, bx.BleakClient = self.saved
        bx.state.update(client=None, last={})

    async def open_ws(self):
        ws = await self.http.ws_connect("/ws", origin=self.origin)
        self.assertEqual(await ws.receive_json(timeout=2), {"t": "status", "v": "idle"})
        return ws

    async def until(self, ws, accept, timeout=2.0):
        """The messages up to and including the first one `accept` takes."""
        got = []
        while True:
            m = await ws.receive_json(timeout=timeout)
            got.append(m)
            if accept(m):
                return got

    async def next_status(self, ws):
        return (await self.until(ws, lambda m: m["t"] == "status"))[-1]

    async def connect(self, ws, address="dev-1"):
        await ws.send_json({"cmd": "connect", "address": address})
        return await self.until(ws, lambda m: m["t"] == "status" and m["v"] in ("connected", "error"))

    async def test_serves_the_page_uncached(self):
        r = await self.http.get("/")
        self.assertEqual(r.status, 200)
        self.assertIn("BLE EXPLORER", await r.text())
        self.assertEqual(r.headers["Cache-Control"], "no-store")

    async def test_refuses_a_socket_opened_by_another_website(self):
        with self.assertRaises(aiohttp.WSServerHandshakeError) as refused:
            await self.http.ws_connect("/ws", origin="https://example.com")
        self.assertEqual(refused.exception.status, 403)

    async def test_scan_lists_devices_strongest_first(self):
        self.radio.found = {
            "a": heard("dev-a", None, -80),
            "b": heard("dev-b", "Scale", -50, ["0000ffb0-0000-1000-8000-00805f9b34fb"]),
            "c": heard("dev-c", "cached name", -60, local_name="Ring-1"),
            "d": heard("dev-d", "Headphones", 127),  # 127: no signal reading
        }
        ws = await self.open_ws()
        await ws.send_json({"cmd": "scan"})
        got = await self.until(ws, lambda m: m["t"] == "devices")
        self.assertEqual(got[0], {"t": "status", "v": "scanning"})
        devices = got[-1]["devices"]
        self.assertEqual([d["address"] for d in devices], ["dev-b", "dev-c", "dev-a", "dev-d"])
        self.assertEqual(devices[0], {"address": "dev-b", "name": "Scale", "rssi": -50, "services": ["ffb0"]})
        self.assertEqual(devices[1]["name"], "Ring-1")  # the advertised name wins
        self.assertEqual(devices[2]["name"], "(unknown)")
        self.assertIsNone(devices[3]["rssi"])  # not the strongest: unknown, and last
        self.assertEqual(await self.next_status(ws), {"t": "status", "v": "idle"})

    async def test_connect_shows_the_gatt_table_and_streams_every_notification(self):
        ws = await self.open_ws()
        got = await self.connect(ws)
        self.assertEqual(got[-1], {"t": "status", "v": "connected", "address": "dev-1"})
        table = next(m for m in got if m["t"] == "gatt")["services"]
        self.assertEqual([s["short"] for s in table], ["180d", UART_SERVICE])
        self.assertEqual(table[0]["chars"][0], {"uuid": HR, "short": "2a37", "props": ["notify"]})
        device = self.radio.clients[-1]
        self.assertEqual(sorted(device.subscribed), sorted([HR, UART_TX]))  # notify/indicate only

        device.send(HR, [0x00, 0x48])
        first = (await self.until(ws, lambda m: m["t"] == "frame"))[-1]
        self.assertEqual((first["char"], first["uuid"], first["hex"]), ("2a37", HR, "0048"))
        self.assertEqual(first["changed"], [0, 1])  # a first frame is all new
        self.assertEqual(first["ascii"], ".H")
        self.assertIn({"pos": 0, "len": 2, "be": 0x0048, "le": 0x4800}, first["cands"])

        device.send(HR, [0x00, 0x49])
        second = (await self.until(ws, lambda m: m["t"] == "frame"))[-1]
        self.assertEqual((second["hex"], second["changed"]), ("0049", [1]))

        device.send(UART_TX, [0x03, 0x64])  # another characteristic keeps its own diff
        other = (await self.until(ws, lambda m: m["t"] == "frame"))[-1]
        self.assertEqual((other["char"], other["changed"]), (UART_TX, [0, 1]))

    async def test_a_characteristic_that_refuses_to_notify_does_not_stop_the_connect(self):
        self.radio.refuse_notify = {HR}
        ws = await self.open_ws()
        got = await self.connect(ws)
        self.assertEqual(got[-1]["v"], "connected")
        table = next(m for m in got if m["t"] == "gatt")["services"]
        self.assertEqual(table[0]["chars"][0]["uuid"], HR)  # still listed
        self.assertEqual(list(self.radio.clients[-1].subscribed), [UART_TX])

    async def test_read_and_write(self):
        ws = await self.open_ws()
        await self.connect(ws)
        await ws.send_json({"cmd": "read", "uuid": BODY})
        read = (await self.until(ws, lambda m: m["t"] == "read"))[-1]
        self.assertEqual((read["char"], read["hex"]), ("2a38", "01"))

        await ws.send_json({"cmd": "write", "uuid": UART_RX, "hex": "03 00 ff", "response": False})
        self.assertEqual(await self.next_status(ws),
                         {"t": "status", "v": "wrote", "detail": f"{UART_RX} <- 03 00 ff"})
        self.assertEqual(self.radio.clients[-1].writes, [(UART_RX, b"\x03\x00\xff", False)])

    async def test_bad_hex_is_reported_and_nothing_is_written(self):
        ws = await self.open_ws()
        await self.connect(ws)
        await ws.send_json({"cmd": "write", "uuid": UART_RX, "hex": "zz"})
        self.assertEqual((await self.next_status(ws))["v"], "write-error")
        self.assertEqual(self.radio.clients[-1].writes, [])

    async def test_read_or_write_with_no_device_says_so(self):
        ws = await self.open_ws()
        await ws.send_json({"cmd": "read", "uuid": BODY})
        self.assertEqual(await self.next_status(ws), {"t": "status", "v": "error", "detail": "no device connected"})
        await ws.send_json({"cmd": "write", "uuid": UART_RX, "hex": "00"})
        self.assertEqual(await self.next_status(ws), {"t": "status", "v": "error", "detail": "no device connected"})

    async def test_a_failed_connect_is_reported(self):
        self.radio.connect_error = TimeoutError()
        ws = await self.open_ws()
        got = await self.connect(ws)
        self.assertEqual(got[-1], {"t": "status", "v": "error", "detail": "TimeoutError"})
        self.assertIsNone(bx.state["client"])

    async def test_the_device_ending_the_link_is_reported(self):
        ws = await self.open_ws()
        await self.connect(ws)
        self.radio.clients[-1].drop()
        self.assertEqual(await self.next_status(ws),
                         {"t": "status", "v": "idle", "detail": "the device ended the link"})
        self.assertIsNone(bx.state["client"])

    async def test_disconnecting_is_not_reported_as_the_device_ending_the_link(self):
        ws = await self.open_ws()
        await self.connect(ws)
        await ws.send_json({"cmd": "disconnect"})
        self.assertEqual(await self.next_status(ws), {"t": "status", "v": "idle"})
        self.assertFalse(self.radio.clients[-1].connected)
        await ws.send_json({"cmd": "scan"})  # nothing else was queued before this
        self.assertEqual(await ws.receive_json(timeout=2), {"t": "status", "v": "scanning"})

    async def test_scanning_while_connected_keeps_the_device(self):
        ws = await self.open_ws()
        await self.connect(ws)
        await ws.send_json({"cmd": "scan"})
        await self.until(ws, lambda m: m["t"] == "devices")
        self.assertEqual((await self.next_status(ws))["v"], "connected")
        self.assertIs(bx.state["client"], self.radio.clients[-1])

    async def test_connecting_again_lets_go_of_the_first_device(self):
        ws = await self.open_ws()
        await self.connect(ws, "dev-1")
        first = self.radio.clients[-1]
        got = await self.connect(ws, "dev-2")
        self.assertEqual(got[-1], {"t": "status", "v": "connected", "address": "dev-2"})
        self.assertFalse(first.connected)
        self.assertEqual(bx.state["client"].address, "dev-2")

    async def test_stopping_the_server_closes_open_pages_at_once(self):
        ws = await self.open_ws()
        started = time.monotonic()
        stopping = asyncio.create_task(self.http.server.close())  # what Ctrl+C and stop.sh end in
        msg = await ws.receive(timeout=5)
        await asyncio.wait_for(stopping, 5)
        self.assertIn(msg.type, (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED))
        self.assertLess(time.monotonic() - started, 3)

    async def test_malformed_commands_are_ignored(self):
        ws = await self.open_ws()
        await ws.send_str("not json")
        await ws.send_str("[1, 2]")
        await ws.send_json({"cmd": "connect"})  # no address
        await ws.send_json({"cmd": "write", "uuid": UART_RX})  # no hex
        await ws.send_json({"cmd": "format"})
        await ws.send_json({"cmd": "scan"})
        self.assertEqual(await ws.receive_json(timeout=2), {"t": "status", "v": "scanning"})
        self.assertEqual(self.radio.clients, [])


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ServeTest(unittest.IsolatedAsyncioTestCase):
    """serve() itself: what the start scripts and `python ble_explorer.py` run."""

    async def start(self, **kw):
        port = free_port()
        stop = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(bx.serve(port, stop=stop, **kw))
        async with aiohttp.ClientSession() as http:
            for _ in range(100):
                try:
                    async with http.get(f"http://127.0.0.1:{port}/") as r:
                        if r.status == 200:
                            break
                except aiohttp.ClientConnectionError:
                    await asyncio.sleep(0.02)
            else:
                self.fail("the server did not come up")
        return port, stop, task

    async def test_serves_until_stopped_then_lets_go_of_the_port(self):
        with mock.patch.object(bx, "open_in_browser") as opener, contextlib.redirect_stdout(io.StringIO()):
            port, stop, task = await self.start()
            stop.set_result(None)
            self.assertEqual(await asyncio.wait_for(task, 5), 0)
        opener.assert_not_called()  # no --open, no browser
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1).close()

    async def test_open_shows_the_page_in_the_browser(self):
        out = io.StringIO()
        with mock.patch.object(bx, "open_in_browser") as opener, contextlib.redirect_stdout(out):
            port, stop, task = await self.start(open_page=True)
            stop.set_result(None)
            await asyncio.wait_for(task, 5)
        opener.assert_called_once_with(f"http://127.0.0.1:{port}")
        self.assertIn(f"BLE Explorer: http://127.0.0.1:{port}", out.getvalue())
        self.assertNotIn("No desktop", out.getvalue())

    async def test_with_no_desktop_it_says_how_to_reach_the_page(self):
        out = io.StringIO()
        with mock.patch.object(bx, "open_in_browser", return_value=None), contextlib.redirect_stdout(out):
            port, stop, task = await self.start(open_page=True)
            stop.set_result(None)
            await asyncio.wait_for(task, 5)
        self.assertIn(f"ssh -L {port}:127.0.0.1:{port}", out.getvalue())


@unittest.skipUnless(os.name == "posix", "sends the signals Ctrl+C and stop.sh send")
class ProcessTest(unittest.TestCase):
    """`python ble_explorer.py` as its own process, stopped the ways people stop it."""

    def test_ctrl_c_and_sigterm_stop_it_at_once(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=sig.name):
                port = free_port()
                proc = subprocess.Popen([sys.executable, str(ROOT / "ble_explorer.py"), "--port", str(port)],
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                try:
                    ready, _, _ = select.select([proc.stdout], [], [], 20)
                    self.assertTrue(ready, "no output in 20 s")
                    self.assertEqual(proc.stdout.readline().strip(), f"BLE Explorer: http://127.0.0.1:{port}")
                    started = time.monotonic()
                    proc.send_signal(sig)
                    self.assertEqual(proc.wait(timeout=10), 0)
                    self.assertLess(time.monotonic() - started, 5)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    proc.stdout.close()


class OpenPageTest(unittest.TestCase):
    def test_a_desktop_is_assumed_except_on_linux_with_no_display(self):
        self.assertTrue(bx.has_desktop("win32", {}))
        self.assertTrue(bx.has_desktop("darwin", {}))
        self.assertTrue(bx.has_desktop("linux", {"DISPLAY": ":0"}))
        self.assertTrue(bx.has_desktop("linux", {"WAYLAND_DISPLAY": "wayland-0"}))
        self.assertFalse(bx.has_desktop("linux", {"TERM": "xterm"}))  # over SSH: a text browser would take the terminal
        self.assertFalse(bx.has_desktop("linux", {"DISPLAY": ""}))

    def test_the_browser_opens_on_a_thread_of_its_own(self):
        seen = []
        with mock.patch.object(bx, "has_desktop", return_value=True), \
                mock.patch.object(bx.webbrowser, "open",
                                  side_effect=lambda url: seen.append((url, threading.current_thread()))):
            bx.open_in_browser("http://127.0.0.1:8771").join(2)
        self.assertEqual(seen[0][0], "http://127.0.0.1:8771")
        self.assertIsNot(seen[0][1], threading.main_thread())

    def test_with_no_desktop_nothing_opens(self):
        with mock.patch.object(bx, "has_desktop", return_value=False), \
                mock.patch.object(bx.webbrowser, "open") as browser:
            self.assertIsNone(bx.open_in_browser("http://127.0.0.1:8771"))
        browser.assert_not_called()


class CommandLineTest(unittest.TestCase):
    def test_open_and_no_browser(self):
        self.assertFalse(bx.parse_args([]).open)
        self.assertTrue(bx.parse_args(["--open"]).open)
        # the start scripts put --open first, so a --no-browser given to them wins
        self.assertFalse(bx.parse_args(["--open", "--no-browser"]).open)
        self.assertEqual(bx.parse_args(["--open", "--port", "8772"]).port, 8772)

    def test_a_port_in_use_is_named(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = asyncio.run(bx.serve(port))
        self.assertEqual(code, 1)
        self.assertIn(f"Port {port} is in use", err.getvalue())


class LauncherTest(unittest.TestCase):
    """The start scripts, read as files: these checks run on every system."""

    def test_the_windows_script_keeps_windows_line_endings_and_plain_ascii(self):
        data = (ROOT / "windows" / "start.bat").read_bytes()
        # cmd.exe misreads gotos and labels in a .bat file with bare LF line endings
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))
        data.decode("ascii")  # cmd reads a .bat in the console's code page

    def test_every_goto_in_the_windows_script_has_its_label(self):
        text = (ROOT / "windows" / "start.bat").read_text(encoding="ascii")
        labels = {m.lower() for m in re.findall(r"(?m)^:(\w+)", text)}
        gotos = {m.lower() for m in re.findall(r"(?i)\bgoto\s+:?(\w+)", text)} - {"eof"}
        self.assertTrue(gotos)
        self.assertLessEqual(gotos, labels)

    def test_every_start_script_opens_the_page_and_passes_its_options_on(self):
        bat = (ROOT / "windows" / "start.bat").read_text(encoding="ascii")
        self.assertIn("ble_explorer.py --open %*", bat)
        self.assertIn('ble_explorer.py --open "$@"', (ROOT / "linux" / "start.sh").read_text())

    def test_shell_scripts_keep_unix_line_endings_and_parse(self):
        for name in SHELL_SCRIPTS:
            with self.subTest(name):
                data = (ROOT / name).read_bytes()
                self.assertNotIn(b"\r", data)
                if os.name == "posix":
                    shell = "bash" if data.startswith(b"#!/bin/bash") else "sh"
                    subprocess.run([shell, "-n", str(ROOT / name)], check=True)

    def test_no_script_needs_its_executable_bit(self):
        # Git on Windows and GitHub's upload page drop it: one script runs another through bash
        for name in SHELL_SCRIPTS:
            with self.subTest(name):
                self.assertNotRegex((ROOT / name).read_text(), r'(?<!bash )"\$here/[\w-]+\.sh"')


FAKE_PYTHON3 = """#!/bin/sh
echo "python3 $*" >> "$LOG"
case "$1" in
  -c) exit "${FAKE_TOO_OLD:-0}" ;;
  -V) echo "Python 3.8.10" ;;
  -m) mkdir -p .venv/bin && cp "$FAKE_VENV_PYTHON" .venv/bin/python ;;
esac
"""

FAKE_VENV_PYTHON = """#!/bin/sh
echo "venv $*" >> "$LOG"
case "$1" in
  -c) test -f .venv/installed ;;
  -m) test "$3" != install || touch .venv/installed ;;
esac
"""


@unittest.skipUnless(os.name == "posix", "runs linux/start.sh under sh")
class LinuxStartScriptTest(unittest.TestCase):
    """linux/start.sh with a stand-in python3: no download, no Bluetooth."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.project = self.tmp / "explorer"
        (self.project / "linux").mkdir(parents=True)
        shutil.copy(ROOT / "linux" / "start.sh", self.project / "linux" / "start.sh")
        for name in ("ble_explorer.py", "requirements.txt"):
            (self.project / name).write_text("")
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        self.script(bin_dir / "python3", FAKE_PYTHON3)
        self.script(bin_dir / "uname", '#!/bin/sh\necho "${FAKE_UNAME:-Linux}"\n')
        self.script(self.tmp / "venv-python", FAKE_VENV_PYTHON)
        self.log = self.tmp / "calls"
        self.env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "LOG": str(self.log),
                    "FAKE_VENV_PYTHON": str(self.tmp / "venv-python")}

    @staticmethod
    def script(path, text):
        path.write_text(text)
        path.chmod(0o755)

    def start(self, *args, **env):
        self.log.write_text("")
        run = subprocess.run(["sh", str(self.project / "linux" / "start.sh"), *args], cwd=self.tmp,
                             env={**self.env, **env}, capture_output=True, text=True, timeout=30)
        return run, self.log.read_text().splitlines()

    def test_the_first_run_sets_up_venv_and_the_next_one_reuses_it(self):
        run, calls = self.start("--port", "8772")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(calls, [
            "python3 -c import sys; sys.exit(sys.version_info < (3, 10))",
            "python3 -m venv --clear .venv",
            "venv -m pip install --disable-pip-version-check -r requirements.txt",
            "venv ble_explorer.py --open --port 8772",
        ])
        run, calls = self.start("--no-browser")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(calls, ["venv -c import bleak, aiohttp", "venv ble_explorer.py --open --no-browser"])

    def test_a_python_older_than_3_10_is_named_and_nothing_is_set_up(self):
        run, calls = self.start(FAKE_TOO_OLD="1")
        self.assertEqual(run.returncode, 2)
        self.assertIn("Python 3.10 or newer", run.stderr)
        self.assertIn("Python 3.8.10", run.stderr)
        self.assertFalse((self.project / ".venv").exists())

    def test_it_sends_other_systems_to_their_own_script(self):
        run, calls = self.start(FAKE_UNAME="Darwin")
        self.assertEqual(run.returncode, 2)
        self.assertIn("bash macos/start.sh", run.stderr)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()

"""The menu app's lifecycle tests use loopback and mock input only."""
import asyncio
import json
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

import aiohttp

from app_runtime import LocalServer, ServerSnapshot
from controller import MockInputController
from server import PairingStore
from tls_identity import CertificateStore, CertificateError


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_phase(service, phases=("running", "error"), timeout=4):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = service.snapshot()
        if snapshot.phase in phases:
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"Server did not enter {phases}")


class AppRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.controller = MockInputController()
        self.port = free_port()
        self.temporary = tempfile.TemporaryDirectory()
        self.store = CertificateStore(self.temporary.name)
        self.pairing = PairingStore(Path(self.temporary.name) / "pairing.json")
        self.service = LocalServer("127.0.0.1", self.port, controller_factory=lambda: self.controller,
                                   certificate_store=self.store, pairing_store=self.pairing)

    def tearDown(self):
        self.assertTrue(self.service.stop())
        self.temporary.cleanup()

    def client_context(self):
        return ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(self.service.snapshot().certificate_der))

    def urlopen(self, *args, **kwargs):
        return urllib.request.urlopen(*args, context=self.client_context(), **kwargs)

    def test_starts_once_serves_frontend_and_stop_closes_socket(self):
        self.assertTrue(self.service.start())
        self.assertFalse(self.service.start())
        state = wait_phase(self.service)
        self.assertEqual(state.phase, "running")
        self.assertRegex(state.pairing_url, r"https://127\.0\.0\.1:[0-9]+/#pair=[0-9]{6}$")
        with self.urlopen(state.url, timeout=2) as response:
            self.assertIn(b'id="trackpad"', response.read())
        self.assertTrue(self.service.stop())
        with socket.socket() as sock:
            self.assertNotEqual(sock.connect_ex(("127.0.0.1", self.port)), 0)
        self.assertIn(("release_all",), self.controller.calls)
        self.assertEqual(self.service.snapshot().pairing_url, "")

    def test_qr_pairing_code_uses_existing_auth_and_rotates_after_use(self):
        self.service.start()
        state = wait_phase(self.service)
        request = urllib.request.Request(state.url + "/pair", data=json.dumps({"code": state.code}).encode(),
                                         headers={"Origin": state.url, "Content-Type": "application/json"})
        with self.urlopen(request, timeout=2) as response:
            token = json.load(response)["token"]
        self.assertEqual(len(token), 43)
        self.assertNotEqual(self.service.snapshot().code, state.code)
        self.assertNotIn(token, repr(self.service.snapshot()))
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.urlopen(request, timeout=2)
        self.assertEqual(error.exception.code, 401)

    def test_restart_keeps_the_previous_token(self):
        self.service.start()
        state = wait_phase(self.service)
        request = urllib.request.Request(state.url + "/pair", data=json.dumps({"code": state.code}).encode(),
                                         headers={"Origin": state.url, "Content-Type": "application/json"})
        with self.urlopen(request, timeout=2) as response:
            token = json.load(response)["token"]
        saved = json.loads(self.pairing.path.read_text())
        self.assertEqual(saved["schema"], 1)
        self.assertNotIn(token, self.pairing.path.read_text())
        self.service.stop()
        self.service.start()
        state = wait_phase(self.service)

        async def accepted():
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=self.client_context())) as client:
                async with client.ws_connect(state.url + "/ws", origin=state.url) as ws:
                    await ws.send_json({"type": "auth", "token": token})
                    ready = await ws.receive_json(timeout=2)
                    self.assertEqual(ready["type"], "ready")
        asyncio.run(accepted())

    def test_stop_with_authenticated_phone_releases_input_and_closes_connection(self):
        self.service.start()
        state = wait_phase(self.service)

        async def connect_and_stop():
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=self.client_context())) as client:
                async with client.post(state.url + "/pair", json={"code": state.code}, headers={"Origin": state.url}) as response:
                    token = (await response.json())["token"]
                async with client.ws_connect(state.url + "/ws", origin=state.url) as ws:
                    await ws.send_json({"type": "auth", "token": token})
                    ready = await ws.receive_json(timeout=2)
                    await ws.send_json({"type": "button", "button": "left", "state": "down", "count": 1,
                                        "seq": 1, "epoch": ready["epoch"], "at": time.time() * 1000})
                    self.assertEqual((await ws.receive_json(timeout=2))["type"], "ack")
                    self.assertTrue(await asyncio.to_thread(self.service.stop))
                    self.assertIn(("release_all",), self.controller.calls)
                    self.assertIn((await ws.receive(timeout=2)).type, {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED})
        asyncio.run(connect_and_stop())

    def test_port_conflict_is_reported_without_stopping_the_other_server(self):
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", self.port))
            occupied.listen()
            self.service.start()
            state = wait_phase(self.service)
            self.assertEqual(state.error_kind, "port")
            self.assertIn("in use", state.message)
            self.assertEqual(occupied.getsockname()[1], self.port)

    def test_missing_permission_is_reported_in_app_language(self):
        def denied():
            raise RuntimeError("Accessibility permission is required. ./start.sh")
        self.service.controller_factory = denied
        self.service.start()
        state = wait_phase(self.service)
        self.assertEqual(state.error_kind, "permission")
        self.assertIn("Recline", state.message)
        self.assertNotIn("start.sh", state.message)

    def test_stop_during_startup_does_not_open_a_late_server(self):
        entered, release = threading.Event(), threading.Event()
        def slow_ip():
            entered.set()
            release.wait(2)
            return "127.0.0.1"
        self.service.host = None
        self.service.ip_resolver = slow_ip
        self.service.start()
        self.assertTrue(entered.wait(1))
        self.assertFalse(self.service.stop(timeout=0.01))
        self.assertFalse(self.service.start())
        release.set()
        self.assertTrue(self.service.stop())
        with socket.socket() as sock:
            self.assertNotEqual(sock.connect_ex(("127.0.0.1", self.port)), 0)

    def test_expired_and_nonrunning_snapshots_never_offer_a_qr_link(self):
        expired = ServerSnapshot(phase="running", url="https://127.0.0.1:8765", code="123456", expires=time.monotonic() - 1)
        self.assertEqual(expired.pairing_url, "")
        stopped = ServerSnapshot(phase="stopped", url="https://127.0.0.1:8765", code="123456", expires=time.monotonic() + 30)
        self.assertEqual(stopped.pairing_url, "")

    def test_untrusted_client_rejects_the_server_certificate(self):
        self.service.start()
        state = wait_phase(self.service)
        with self.assertRaises(urllib.error.URLError) as error:
            urllib.request.urlopen(state.url, timeout=2)
        self.assertIsInstance(error.exception.reason, ssl.SSLCertVerificationError)

    def test_certificate_is_bound_to_the_server_ip(self):
        self.service.start()
        wait_phase(self.service)
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as connection:
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.client_context().wrap_socket(connection, server_hostname="127.0.0.2")

    def test_plain_http_cannot_serve_the_page_or_pair(self):
        self.service.start()
        wait_phase(self.service)
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as connection:
            connection.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            try:
                data = connection.recv(512)
            except ConnectionResetError:
                data = b""
        self.assertNotIn(b"HTTP/", data)
        self.assertFalse(self.controller.calls)

    def test_certificate_failure_has_no_http_fallback(self):
        def broken(host, context=None, dns_names=()):
            raise CertificateError("Certificate unavailable; no HTTP fallback")
        self.store.ensure = broken
        self.service.start()
        state = wait_phase(self.service)
        self.assertEqual(state.error_kind, "certificate")
        self.assertEqual(state.pairing_url, "")
        self.assertFalse(self.controller.calls)
        with socket.socket() as connection:
            self.assertNotEqual(connection.connect_ex(("127.0.0.1", self.port)), 0)

    def test_https_origin_and_csp_reject_insecure_or_foreign_origins(self):
        self.service.start()
        state = wait_phase(self.service)
        with self.urlopen(state.url, timeout=2) as response:
            policy = response.headers["Content-Security-Policy"]
            self.assertIn(state.url.replace("https:", "wss:"), policy)
            self.assertNotIn(" ws://", policy)
        for origin in [state.url.replace("https:", "http:"), "https://evil.example"]:
            request = urllib.request.Request(state.url + "/pair", data=b'{"code":"123456"}',
                                             headers={"Origin": origin, "Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.urlopen(request, timeout=2)
            self.assertEqual(error.exception.code, 403)

    def test_phone_url_uses_the_mac_local_name_on_lan_addresses(self):
        self.service.hostname_resolver = lambda: "mac.local"
        self.assertEqual(self.service._phone_identity("192.168.1.25"),
                         ("mac.local", ("192.168.1.25",), ("mac.local",)))
        self.assertEqual(self.service._phone_identity("127.0.0.1"), ("127.0.0.1", (), ()))

    def test_auto_address_change_rebinds_and_keeps_pairing(self):
        try:
            from server import local_ip
            lan = local_ip()
            with socket.socket() as probe:
                probe.bind((lan, 0))
                port = probe.getsockname()[1]
        except (OSError, RuntimeError, ValueError):
            self.skipTest("LAN bind is unavailable")
        self.service.stop()
        current = [lan]
        self.service = LocalServer(None, port, controller_factory=lambda: self.controller,
                                   ip_resolver=lambda: current[0], hostname_resolver=lambda: "mac.local",
                                   certificate_store=self.store, pairing_store=self.pairing)
        self.service.start()
        state = wait_phase(self.service)
        self.assertEqual(state.url, f"https://mac.local:{port}")
        ip_url = f"https://{lan}:{port}"
        request = urllib.request.Request(ip_url + "/pair", data=json.dumps({"code": state.code}).encode(),
                                         headers={"Origin": ip_url, "Content-Type": "application/json"})
        with self.urlopen(request, timeout=2) as response:
            token = json.load(response)["token"]
        current[0] = "127.0.0.1"
        deadline = time.monotonic() + 6
        rebound = None
        while time.monotonic() < deadline:
            snapshot = self.service.snapshot()
            if snapshot.phase == "running" and snapshot.url == f"https://127.0.0.1:{port}":
                rebound = snapshot
                break
            time.sleep(0.05)
        self.assertIsNotNone(rebound)

        async def accepted():
            context = ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(rebound.certificate_der))
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=context)) as client:
                async with client.ws_connect(rebound.url + "/ws", origin=rebound.url) as ws:
                    await ws.send_json({"type": "auth", "token": token})
                    ready = await ws.receive_json(timeout=2)
                    self.assertEqual(ready["type"], "ready")
        asyncio.run(accepted())

import asyncio
import json
import subprocess
import time
import unittest
from unittest.mock import patch

from aiohttp import WSMsgType, WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from controller import MockInputController
from server import (STATE, Bucket, FailedAuth, InvalidInput, PairingStore, create_app, decode,
                    local_hostname, local_ip, private_ipv4, validate_event)


class ValidationTests(unittest.TestCase):
    def event(self, **changes):
        return {"type": "move", "epoch": "e", "seq": 1, "at": 10000, "dx": 2, "dy": -1, **changes}

    def test_numeric_ranges_and_types(self):
        for value in (True, None, "1", float("nan"), float("inf"), 10**1000, 501, -501, [], {}):
            with self.subTest(value=value), self.assertRaises(InvalidInput):
                validate_event(self.event(dx=value), "e", 1, 10000)
        validate_event(self.event(dx=0.25), "e", 1, 10000)

    def test_strict_envelope_and_freshness(self):
        for change in ({"epoch": "old"}, {"seq": 2}, {"seq": True}, {"at": 7999},
                       {"at": 11001}, {"type": []}, {"extra": 0}):
            with self.subTest(change=change), self.assertRaises(InvalidInput):
                validate_event(self.event(**change), "e", 1, 10000)

    def test_magnify_schema_bounds_and_phases(self):
        base = {"type": "magnify", "epoch": "e", "seq": 1, "at": 10000, "delta": .1, "phase": "changed"}
        validate_event(base, "e", 1, 10000)
        for changes in [{"delta": True}, {"delta": float("nan")}, {"delta": .251}, {"delta": -.251},
                        {"phase": []}, {"phase": "momentum_began"}, {"phase": "began"},
                        {"phase": "ended"}, {"phase": "cancelled"}, {"steps": 1}]:
            with self.subTest(changes=changes), self.assertRaises(InvalidInput):
                validate_event({**base, **changes}, "e", 1, 10000)
        for phase in ["began", "ended", "cancelled"]:
            validate_event({**base, "delta": 0, "phase": phase}, "e", 1, 10000)

    def test_auto_pan_requires_valid_phase_deltas_and_exact_fields(self):
        base = {"type": "pan", "epoch": "e", "seq": 1, "at": 10000, "dx": 15, "dy": 0, "phase": "began"}
        for phase in ["began", "changed", "ended", "momentum_began", "momentum_changed", "momentum_ended"]:
            validate_event({**base, "phase": phase}, "e", 1, 10000)
        for changes in [{"phase": []}, {"phase": "cancelled"}, {"dx": 201}, {"dy": True},
                        {"dx": float("nan")}, {"target": "arbitrary"}, {"seq": 2}]:
            with self.subTest(changes=changes), self.assertRaises(InvalidInput):
                validate_event({**base, **changes}, "e", 1, 10000)
        del base["phase"]
        with self.assertRaises(InvalidInput):
            validate_event(base, "e", 1, 10000)

    def test_unicode_and_control_characters(self):
        base = {"type": "edit", "epoch": "e", "seq": 1, "at": 10000, "delete": 1, "text": "👩🏽‍💻 é\n你好"}
        validate_event(base, "e", 1, 10000)
        for value in ("\ud800", "\0", "\x1b", "x" * 513, "😀" * 257, [], None):
            with self.subTest(value=repr(value)), self.assertRaises(InvalidInput):
                validate_event({**base, "text": value}, "e", 1, 10000)
        for value in (129, -1, True, 0.5):
            with self.assertRaises(InvalidInput):
                validate_event({**base, "delete": value}, "e", 1, 10000)

    def test_json_rejects_nonstandard_or_duplicate_data(self):
        for raw in ('[]', '{"x":NaN}', '{"x":Infinity}', '{"x":1,"x":2}', '{', '[' * 2000):
            with self.subTest(raw=raw[:40]), self.assertRaises(InvalidInput):
                decode(raw)

    def test_rate_buckets_refill(self):
        now = [0]
        bucket = Bucket(10, 20, lambda: now[0])
        self.assertTrue(bucket.take(20))
        self.assertFalse(bucket.take())
        now[0] += 0.5
        self.assertTrue(bucket.take(5))
        self.assertFalse(bucket.take())

    def test_failed_auth_expires_and_is_bounded(self):
        now = [0]
        limiter = FailedAuth(lambda: now[0])
        for _ in range(5):
            limiter.fail("peer")
        self.assertTrue(limiter.blocked("peer"))
        now[0] = 61
        self.assertFalse(limiter.blocked("peer"))
        for i in range(1000):
            limiter.fail(str(i))
        self.assertLessEqual(len(limiter.peers), 256)
        self.assertTrue(limiter.blocked("new-peer"))

    def test_interface_restriction(self):
        for address in ("0.0.0.0", "8.8.8.8", "224.0.0.1", "::1", "localhost"):
            with self.assertRaises(ValueError):
                private_ipv4(address)
        self.assertEqual(private_ipv4("192.168.1.2"), "192.168.1.2")

    def test_only_known_gesture_actions_are_allowed(self):
        for action in ([], {}, True, None, "exec", "zoom"):
            with self.subTest(action=action), self.assertRaises(InvalidInput):
                validate_event({"type": "gesture", "action": action, "epoch": "e", "seq": 1, "at": 10000}, "e", 1, 10000)

    def test_mouse_state_and_click_counts_are_strictly_validated(self):
        envelope = {"epoch": "e", "seq": 1, "at": 10000}
        for kind in ("click", "button"):
            for count in (0, 4, True, None, "2", 1.5):
                message = {**envelope, "type": kind, "button": "left", "count": count}
                if kind == "button":
                    message["state"] = "down"
                with self.assertRaises(InvalidInput):
                    validate_event(message, "e", 1, 10000)
        for state in ([], None, True, "toggle"):
            with self.assertRaises(InvalidInput):
                validate_event({**envelope, "type": "button", "button": "left", "state": state, "count": 1}, "e", 1, 10000)

    def test_interface_discovery_uses_default_route(self):
        values = [subprocess.CompletedProcess([], 0, "  interface: en0\n"),
                  subprocess.CompletedProcess([], 0, "192.168.1.25\n")]
        with patch("server.subprocess.run", side_effect=values):
            self.assertEqual(local_ip(), "192.168.1.25")

    def test_interface_discovery_falls_back_without_route_access(self):
        listing = "lo0: flags=1\n\tinet 127.0.0.1\nen0: flags=1\n\tinet 192.168.1.25 netmask 0xffffff00\n\tstatus: active\nutun0: flags=1\n\tinet 10.0.0.1\n\tstatus: active\nen1: flags=1\n\tinet 192.168.2.2\n\tstatus: inactive\n"
        values = [PermissionError(), subprocess.CompletedProcess([], 0, listing)]
        with patch("server.subprocess.run", side_effect=values):
            self.assertEqual(local_ip(), "192.168.1.25")
        multiple = listing + "en2: flags=1\n\tinet 192.168.3.2\n\tstatus: active\n"
        with patch("server.subprocess.run", side_effect=[PermissionError(), subprocess.CompletedProcess([], 0, multiple)]):
            with self.assertRaisesRegex(RuntimeError, "--host"):
                local_ip()

    def test_local_hostname_uses_the_bonjour_label(self):
        with patch("server.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "Pascals-MacBook-Pro\n")):
            self.assertEqual(local_hostname(), "pascals-macbook-pro.local")
        with patch("server.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "bad name\n")):
            self.assertIsNone(local_hostname())

    def test_pairing_store_keeps_only_a_hash_and_rejects_corrupt_files(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            store = PairingStore(Path(directory) / "pairing.json")
            digest = b"\x11" * 32
            store.save(digest)
            self.assertEqual(store.load(), digest)
            self.assertNotIn("token", store.path.read_text().replace("token_hash", ""))
            store.path.write_text("{")
            self.assertIsNone(store.load())
            store.clear()
            self.assertFalse(store.path.exists())


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.controller = MockInputController()
        self.now = [time.monotonic()]
        self.timeout_minutes = 1
        self.app = create_app(self.controller, clock=lambda: self.now[0],
                              connection_timeout_minutes=lambda: self.timeout_minutes)
        self.state = self.app[STATE]
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.state.authority = f"127.0.0.1:{self.client.server.port}"
        self.origin = {"Origin": f"http://{self.state.authority}"}

    async def asyncTearDown(self):
        await self.client.close()

    async def pairing(self):
        response = await self.client.post("/pair", headers=self.origin, json={"code": self.state.code})
        self.assertEqual(response.status, 200)
        return (await response.json())["token"]

    async def authenticated(self, token=None):
        token = token or await self.pairing()
        ws = await self.client.ws_connect("/ws", headers=self.origin)
        await ws.send_json({"type": "auth", "token": token})
        ready = await ws.receive_json(timeout=2)
        self.assertEqual(ready["type"], "ready")
        self.assertEqual(ready["protocol"], 6)
        return ws, ready["epoch"], token

    async def event(self, ws, epoch, seq=1, **payload):
        await ws.send_json({"epoch": epoch, "seq": seq, "at": time.time() * 1000, **payload})
        return await ws.receive(timeout=2)

    async def test_static_files_and_headers(self):
        for path in ("/", "/style.css", "/app.js", "/text-sync.js", "/scroll-physics.js"):
            response = await self.client.get(path)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            self.assertIn(f"ws://{self.state.authority}", response.headers["Content-Security-Policy"])
        response = await self.client.get("/controller.py")
        self.assertEqual(response.status, 404)

    async def test_host_and_origin_boundaries(self):
        response = await self.client.get("/", headers={"Host": "evil.test:8765"})
        self.assertEqual(response.status, 403)
        for headers in ({}, {"Origin": "http://evil.test"}):
            response = await self.client.post("/pair", headers=headers, json={"code": self.state.code})
            self.assertEqual(response.status, 403)
            with self.assertRaises(WSServerHandshakeError):
                await self.client.ws_connect("/ws", headers=headers)

    async def test_stable_local_name_is_accepted_alongside_the_ip(self):
        port = self.client.server.port
        name = f"mac.local:{port}"
        self.state.aliases = (name,)
        response = await self.client.get("/", headers={"Host": name})
        self.assertEqual(response.status, 200)
        self.assertIn(f"ws://{name}", response.headers["Content-Security-Policy"])
        paired = await self.client.post("/pair", headers={"Host": name, "Origin": f"http://{name}"},
                                        json={"code": self.state.code})
        self.assertEqual(paired.status, 200)
        mismatch = await self.client.post("/pair", headers={"Host": name, "Origin": f"http://{self.state.authority}"},
                                          json={"code": self.state.code})
        self.assertEqual(mismatch.status, 403)
        ip_page = await self.client.get("/")
        self.assertEqual(ip_page.status, 200)

    async def test_pairing_expiry_one_use_and_token_entropy(self):
        old_code = self.state.code
        self.now[0] += 121
        response = await self.client.post("/pair", headers=self.origin, json={"code": old_code})
        self.assertEqual(response.status, 401)
        self.state.rotate_code()
        consumed = self.state.code
        token = await self.pairing()
        self.assertNotEqual(self.state.code, consumed)
        response = await self.client.post("/pair", headers=self.origin, json={"code": consumed})
        self.assertEqual(response.status, 401)
        self.assertEqual(len(token), 43)
        self.assertTrue(self.state.valid_token(token))
        self.assertNotEqual(self.state.token_hash, token)
        self.now[0] += 13 * 60 * 60
        self.assertTrue(self.state.valid_token(token))

    async def test_failed_pairing_is_rate_limited(self):
        wrong = "abcdef"
        for _ in range(5):
            response = await self.client.post("/pair", headers=self.origin, json={"code": wrong})
            self.assertEqual(response.status, 401)
        response = await self.client.post("/pair", headers=self.origin, json={"code": self.state.code})
        self.assertEqual(response.status, 429)
        self.now[0] += 61
        await self.pairing()

    async def test_unauthenticated_and_invalid_token_cannot_dispatch(self):
        for message in ({"type": "click", "button": "left"}, {"type": "auth", "token": "bad"},
                        {"type": "button", "button": "left", "state": "down", "count": 1},
                        {"type": "auth", "token": "\ud800" * 43}):
            ws = await self.client.ws_connect("/ws", headers=self.origin)
            await ws.send_json(message)
            result = await ws.receive(timeout=2)
            self.assertEqual(result.type, WSMsgType.CLOSE)
            self.assertEqual(result.data, 4001)
        self.assertEqual(list(self.controller.calls), [])

    async def test_single_controller_and_no_release_by_rejected_socket(self):
        ws, epoch, token = await self.authenticated()
        other = await self.client.ws_connect("/ws", headers=self.origin)
        await other.send_json({"type": "auth", "token": token})
        self.assertEqual((await other.receive(timeout=2)).data, 4009)
        self.assertEqual(list(self.controller.calls), [])
        response = await self.client.post("/pair", headers=self.origin, json={"code": self.state.code})
        self.assertEqual(response.status, 409)
        result = await self.event(ws, epoch, type="click", button="right")
        self.assertEqual(json.loads(result.data)["type"], "ack")

    async def test_dispatch_live_edit_and_shortcuts(self):
        ws, epoch, _ = await self.authenticated()
        payloads = [
            {"type": "move", "dx": 4.5, "dy": -2},
            {"type": "click", "button": "left"},
            {"type": "scroll", "dx": 0, "dy": 8},
            {"type": "edit", "delete": 0, "text": "teh 👩🏽‍💻"},
            {"type": "edit", "delete": 5, "text": "the 👩🏽‍💻"},
            {"type": "key", "key": "enter"},
            {"type": "shortcut", "key": "l"},
        ]
        for seq, payload in enumerate(payloads, 1):
            result = await self.event(ws, epoch, seq, **payload)
            self.assertEqual(json.loads(result.data), {"type": "ack", "seq": seq})
        self.assertIn(("text", "the 👩🏽‍💻"), self.controller.calls)
        self.assertEqual(list(self.controller.calls).count(("key", "backspace")), 5)
        self.assertEqual(self.controller.calls[-1], ("shortcut", "l"))

    async def test_auto_pan_dispatch_acknowledgements_and_duplicate_rejection(self):
        ws, epoch, _ = await self.authenticated()
        for seq, phase in enumerate(["began", "changed", "ended", "momentum_began", "momentum_ended"], 1):
            result = await self.event(ws, epoch, seq, type="pan", dx=10, dy=0, phase=phase)
            self.assertEqual(json.loads(result.data), {"type": "ack", "seq": seq})
            self.assertIn(("pan", 10, 0, phase), self.controller.calls)
        result = await self.event(ws, epoch, 5, type="pan", dx=10, dy=0, phase="began")
        self.assertEqual(result.data, 1008)
        self.assertEqual(sum(call[0] == "pan" for call in self.controller.calls), 5)

    async def test_auto_pan_requires_authentication(self):
        ws = await self.client.ws_connect("/ws", headers=self.origin)
        await ws.send_json({"type": "pan", "dx": 100, "dy": 0, "phase": "began"})
        self.assertEqual((await ws.receive(timeout=2)).data, 4001)
        self.assertFalse(any(call[0] == "pan" for call in self.controller.calls))

    async def test_duplicate_sequence_never_replays(self):
        ws, epoch, _ = await self.authenticated()
        await self.event(ws, epoch, type="edit", delete=0, text="once")
        result = await self.event(ws, epoch, type="edit", delete=0, text="once")
        self.assertEqual(result.data, 1008)
        self.assertEqual(list(self.controller.calls).count(("text", "once")), 1)

    async def test_reconnect_fresh_epoch_and_disconnect_cleanup(self):
        ws, epoch, token = await self.authenticated()
        await self.event(ws, epoch, type="edit", delete=0, text="first")
        await ws.close()
        # Closing handshake completes before opening a new controller.
        for _ in range(20):
            if self.state.active is None:
                break
            await asyncio.sleep(0.001)
        self.assertIn(("release_all",), self.controller.calls)
        ws2, epoch2, _ = await self.authenticated(token)
        self.assertNotEqual(epoch, epoch2)
        result = await self.event(ws2, epoch, type="edit", delete=0, text="stale")
        self.assertEqual(result.data, 1008)
        self.assertNotIn(("text", "stale"), self.controller.calls)

    async def test_stale_and_malformed_events_have_no_side_effects(self):
        token = await self.pairing()
        cases = [
            {"type": "key", "key": "exec"},
            {"type": "shortcut", "key": []},
            {"type": "click", "button": "middle"},
            {"type": "move", "dx": 1e9, "dy": 0},
            {"type": "edit", "delete": 1, "text": "\ud800"},
            {"type": "edit", "delete": 0, "text": "stale", "at": 1},
        ]
        for payload in cases:
            ws, epoch, _ = await self.authenticated(token)
            result = await self.event(ws, epoch, **payload)
            self.assertEqual(result.data, 1008)
        self.assertTrue(all(call == ("release_all",) for call in self.controller.calls))

    async def test_message_size_limit(self):
        ws, _, _ = await self.authenticated()
        await ws.send_str("x" * 5000)
        result = await ws.receive(timeout=2)
        self.assertEqual(result.type, WSMsgType.CLOSE)
        self.assertEqual(result.data, 1009)
        self.assertTrue(all(call == ("release_all",) for call in self.controller.calls))
        response = await self.client.post("/pair", headers=self.origin, data="x" * 5000,
                                          skip_auto_headers={"Content-Type"})
        self.assertEqual(response.status, 415)
        response = await self.client.post("/pair", headers={**self.origin, "Content-Type": "application/json"}, data="x" * 5000)
        self.assertEqual(response.status, 413)

    async def test_work_rate_limit_precedes_dispatch(self):
        ws, epoch, _ = await self.authenticated()
        for seq in range(1, 4):
            result = await self.event(ws, epoch, seq, type="edit", delete=128, text="")
            self.assertEqual(json.loads(result.data)["type"], "ack")
        result = await self.event(ws, epoch, 4, type="edit", delete=128, text="")
        self.assertEqual(result.data, 1008)
        self.assertEqual(list(self.controller.calls).count(("key", "backspace")), 384)

    async def test_momentum_dispatch_and_removed_zoom_rejected(self):
        ws, epoch, token = await self.authenticated()
        phases = ["began", "changed", "ended", "momentum_began", "momentum_changed", "momentum_ended"]
        for seq, phase in enumerate(phases, 1):
            result = await self.event(ws, epoch, seq, type="scroll", dx=0.25, dy=1.5, phase=phase)
            self.assertEqual(json.loads(result.data)["type"], "ack")
            self.assertIn(("scroll", 0.25, 1.5, phase), self.controller.calls)
        result = await self.event(ws, epoch, 7, type="zoom", steps=1)
        self.assertEqual(result.data, 1008)
        ws, epoch, _ = await self.authenticated(token)
        result = await self.event(ws, epoch, type="scroll", dx=0, dy=0, phase="arbitrary")
        self.assertEqual(result.data, 1008)

    async def test_heartbeat_keeps_a_remembered_pairing(self):
        ws, _, token = await self.authenticated()
        await ws.send_json({"type": "ping"})
        self.assertEqual(await ws.receive_json(timeout=2), {"type": "pong"})
        await ws.send_json({"type": "ping"})
        self.assertEqual(await ws.receive_json(timeout=2), {"type": "pong"})
        self.assertTrue(self.state.valid_token(token))

    async def test_mac_timeout_changes_apply_to_the_existing_connection(self):
        ws, epoch, token = await self.authenticated()
        self.timeout_minutes = 3
        self.now[0] += 61
        await ws.send_json({"type": "ping"})
        self.assertEqual(await ws.receive_json(timeout=2), {"type": "pong"})

        self.now[0] += 61
        self.timeout_minutes = 1
        self.assertEqual((await ws.receive(timeout=2)).data, 4008)
        self.assertTrue(self.state.valid_token(token))
        _, new_epoch, _ = await self.authenticated(token)
        self.assertNotEqual(new_epoch, epoch)

    async def test_pause_releases_input_and_resume_keeps_the_same_session(self):
        ws, epoch, token = await self.authenticated()
        await self.event(ws, epoch, type="button", button="left", state="down", count=1)
        await ws.send_json({"type": "pause"})
        await ws.send_json({"type": "ping"})
        self.assertEqual(await ws.receive_json(timeout=2), {"type": "pong"})
        self.assertEqual(self.controller.calls[-1], ("release_all",))

        self.now[0] += 59
        await ws.send_json({"type": "resume", "id": 7})
        resumed = await ws.receive_json(timeout=2)
        self.assertEqual((resumed["type"], resumed["id"]), ("resumed", 7))
        result = await self.event(ws, epoch, 2, type="move", dx=1, dy=2)
        self.assertEqual(json.loads(result.data), {"type": "ack", "seq": 2})

        await ws.send_json({"type": "unpair"})
        self.assertEqual((await ws.receive(timeout=2)).data, 1000)
        self.assertFalse(self.state.valid_token(token))

    async def test_silence_releases_held_input_before_the_connection_timeout(self):
        ws, epoch, _ = await self.authenticated()
        await self.event(ws, epoch, type="button", button="left", state="down", count=1)
        self.now[0] += 6
        await ws.send_json({"type": "ping"})
        self.assertEqual(await ws.receive_json(timeout=2), {"type": "pong"})
        self.assertEqual(self.controller.calls[-1], ("release_all",))

    async def test_magnify_dispatch_and_repeated_begin_rejected(self):
        ws, epoch, _ = await self.authenticated()
        for seq, (delta, phase) in enumerate([(0, "began"), (.12, "changed"), (-.1, "changed"), (0, "ended"), (0, "began")], 1):
            result = await self.event(ws, epoch, seq, type="magnify", delta=delta, phase=phase)
            self.assertEqual(json.loads(result.data)["type"], "ack")
            self.assertIn(("magnify", delta, phase), self.controller.calls)
        result = await self.event(ws, epoch, 6, type="magnify", delta=0, phase="began")
        self.assertEqual(result.data, 1008)

    async def test_magnify_without_begin_or_auth_cannot_dispatch(self):
        ws, epoch, _ = await self.authenticated()
        result = await self.event(ws, epoch, type="magnify", delta=.1, phase="changed")
        self.assertEqual(result.data, 1008)
        self.assertFalse(any(call[0] == "magnify" for call in self.controller.calls))
        ws = await self.client.ws_connect("/ws", headers=self.origin)
        await ws.send_json({"type": "magnify", "delta": 0, "phase": "began"})
        self.assertEqual((await ws.receive(timeout=2)).data, 4001)
        self.assertFalse(any(call[0] == "magnify" for call in self.controller.calls))

    async def test_other_input_cancels_pinch_before_dispatch(self):
        ws, epoch, _ = await self.authenticated()
        await self.event(ws, epoch, 1, type="magnify", delta=0, phase="began")
        result = await self.event(ws, epoch, 2, type="key", key="enter")
        self.assertEqual(json.loads(result.data)["type"], "ack")
        self.assertEqual(list(self.controller.calls)[-2:], [("magnify", 0, "cancelled"), ("key", "enter")])
        result = await self.event(ws, epoch, 3, type="magnify", delta=.1, phase="changed")
        self.assertEqual(result.data, 1008)

    async def test_gesture_dispatch_and_duplicate_rejection(self):
        ws, epoch, _ = await self.authenticated()
        actions = ["mission_control", "app_expose", "next_space", "previous_space", "back", "forward"]
        for seq, action in enumerate(actions, 1):
            result = await self.event(ws, epoch, seq, type="gesture", action=action)
            self.assertEqual(json.loads(result.data)["type"], "ack")
        result = await self.event(ws, epoch, 6, type="gesture", action="forward")
        self.assertEqual(result.data, 1008)
        self.assertEqual([call for call in self.controller.calls if call[0] == "gesture"], [("gesture", action) for action in actions])

    async def test_held_button_and_multiclick_dispatch_and_disconnect_cleanup(self):
        ws, epoch, _ = await self.authenticated()
        payloads = [
            {"type": "button", "button": "left", "state": "down", "count": 1},
            {"type": "move", "dx": 5, "dy": 8},
            {"type": "button", "button": "left", "state": "up", "count": 1},
            {"type": "click", "button": "left", "count": 2},
            {"type": "click", "button": "left", "count": 3},
            {"type": "button", "button": "left", "state": "down", "count": 1},
        ]
        for seq, payload in enumerate(payloads, 1):
            result = await self.event(ws, epoch, seq, **payload)
            self.assertEqual(json.loads(result.data), {"type": "ack", "seq": seq})
        self.assertIn(("button", "left", True, 1), self.controller.calls)
        self.assertIn(("button", "left", False, 1), self.controller.calls)
        self.assertIn(("click", "left", 2), self.controller.calls)
        self.assertIn(("click", "left", 3), self.controller.calls)
        await ws.close()
        for _ in range(20):
            if self.state.active is None:
                break
            await asyncio.sleep(0.001)
        self.assertEqual(self.controller.calls[-1], ("release_all",))


if __name__ == "__main__":
    unittest.main()

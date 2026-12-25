"""Single-controller LAN HTTP/WebSocket service. No shell input from clients."""
from __future__ import annotations

import argparse
import asyncio
from collections import OrderedDict, deque
from contextlib import suppress
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import ssl
import subprocess
import tempfile
import time

from aiohttp import web, WSMsgType

from controller import KEY_CODES, SHORTCUT_CODES, GESTURE_CODES, MacInputController, MockInputController

STATIC = Path(__file__).parent / "static"
STATE = web.AppKey("state", object)
MAX_MESSAGE = 4096
PAIR_TTL = 120
CONNECTION_TIMEOUT_MINUTES = (1, 3, 5, 10, 15, 30, 60, 120, 240)
DEFAULT_CONNECTION_TIMEOUT_MINUTES = CONNECTION_TIMEOUT_MINUTES[0]
INPUT_RELEASE_SECONDS = 5


class InvalidInput(ValueError):
    pass


class Bucket:
    def __init__(self, rate, capacity, clock=time.monotonic):
        self.rate, self.capacity, self.clock = rate, capacity, clock
        self.tokens, self.updated = capacity, clock()

    def take(self, cost=1):
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now
        if cost > self.tokens:
            return False
        self.tokens -= cost
        return True


class FailedAuth:
    """Rolling failed-attempt limits; bounded even with many source addresses."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.peers = OrderedDict()
        self.all = deque(maxlen=20)

    def _recent(self, queue):
        while queue and queue[0] <= self.clock() - 60:
            queue.popleft()
        return queue

    def blocked(self, peer):
        local = self.peers.get(peer, deque())
        return len(self._recent(local)) >= 5 or len(self._recent(self.all)) >= 20

    def fail(self, peer):
        if peer not in self.peers and len(self.peers) >= 256:
            self.peers.popitem(last=False)
        queue = self.peers.setdefault(peer, deque(maxlen=5))
        queue.append(self.clock())
        self.peers.move_to_end(peer)
        self.all.append(self.clock())


def default_pairing_path():
    return Path.home() / "Library/Application Support/Recline/pairing.json"


class PairingStore:
    """Persist only the paired phone's token hash. The raw token never touches disk."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else default_pairing_path()

    def load(self):
        try:
            if self.path.is_symlink() or not self.path.is_file() or self.path.stat().st_size > 4096:
                return None
            data = json.loads(self.path.read_text())
            digest = data.get("token_hash")
            if data.get("schema") != 1 or type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                return None
            return bytes.fromhex(digest)
        except (OSError, ValueError, json.JSONDecodeError):
            return None

    def save(self, token_hash):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.parent.chmod(0o700)
        payload = json.dumps({"schema": 1, "token_hash": token_hash.hex()}, separators=(",", ":")).encode()
        fd, temporary = None, None
        try:
            fd, temporary = tempfile.mkstemp(prefix=".recline-pair-", dir=self.path.parent)
            with os.fdopen(fd, "wb") as stream:
                fd = None
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
            temporary = None
        finally:
            if fd is not None:
                os.close(fd)
            if temporary is not None:
                with suppress(OSError):
                    os.unlink(temporary)

    def clear(self):
        with suppress(OSError):
            if self.path.is_file() and not self.path.is_symlink():
                self.path.unlink()


class State:
    def __init__(self, controller, authority, announce, clock, connection_timeout_minutes, pairing_store=None,
                 aliases=()):
        self.controller, self.authority = controller, authority
        self.aliases = tuple(aliases)
        self.announce, self.clock = announce, clock
        self.connection_timeout_minutes = connection_timeout_minutes
        self.pairing_store = pairing_store
        self.failures = FailedAuth(clock)
        self.handshakes = Bucket(5, 20, clock)
        self.active = None
        self.open_sockets = set()
        self.token_hash = pairing_store.load() if pairing_store is not None else None
        self.rotate_code()

    def rotate_code(self):
        previous = getattr(self, "code", None)
        code = previous
        while code == previous:
            code = f"{secrets.randbelow(1_000_000):06d}"
        self.code = code
        self.code_expires = self.clock() + PAIR_TTL
        self.announce(self.code)

    def issue_token(self):
        token = secrets.token_urlsafe(32)
        self.token_hash = hashlib.sha256(token.encode()).digest()
        if self.pairing_store is not None:
            self.pairing_store.save(self.token_hash)
        self.rotate_code()  # Codes are one-use as well as short-lived.
        return token

    def forget_token(self):
        self.token_hash = None
        if self.pairing_store is not None:
            self.pairing_store.clear()

    def allowed_hosts(self):
        return {self.authority, *self.aliases}

    def valid_token(self, token):
        return (
            type(token) is str and re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is not None
            and self.token_hash is not None
            and secrets.compare_digest(hashlib.sha256(token.encode()).digest(), self.token_hash)
        )


def decode(raw):
    def reject(_):
        raise InvalidInput("Invalid JSON number")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InvalidInput("Duplicate property")
            result[key] = value
        return result

    try:
        result = json.loads(raw, parse_constant=reject, object_pairs_hook=unique)
    except (ValueError, RecursionError) as exc:
        raise InvalidInput("Invalid JSON") from exc
    if type(result) is not dict:
        raise InvalidInput("Expected object")
    return result


def fields(message, expected):
    if set(message) != set(expected):
        raise InvalidInput("Unexpected message fields")


def number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high or (type(value) is float and not math.isfinite(value)):
        raise InvalidInput("Number outside allowed range")
    return value


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise InvalidInput("Integer outside allowed range")
    return value


def validate_event(message, epoch, next_seq, now_ms):
    """Validate the entire message before any OS side effect. Returns work cost."""
    common = {"type", "epoch", "seq", "at"}
    kind = message.get("type")
    if type(kind) is not str:
        raise InvalidInput("Unknown event")
    extra = {
        "move": {"dx", "dy"}, "scroll": {"dx", "dy"}, "click": {"button"}, "button": {"button", "state", "count"},
        "edit": {"delete", "text"}, "key": {"key"}, "shortcut": {"key"}, "gesture": {"action"},
        "magnify": {"delta", "phase"}, "pan": {"dx", "dy", "phase"},
    }.get(kind)
    if extra is None:
        raise InvalidInput("Unknown event")
    if kind == "click" and "count" in message:
        extra = extra | {"count"}
    if kind == "scroll" and "phase" in message:
        extra = extra | {"phase"}
    fields(message, common | extra)
    if kind == "pan" or (kind == "scroll" and "phase" in message):
        if type(message["phase"]) is not str or message["phase"] not in {"began", "changed", "ended", "momentum_began", "momentum_changed", "momentum_ended"}:
            raise InvalidInput("Unknown scroll phase")
    if message["epoch"] != epoch or integer(message["seq"], 1, 2**53 - 1) != next_seq:
        raise InvalidInput("Out-of-sequence input")
    number(message["at"], now_ms - 2000, now_ms + 1000)
    if kind == "magnify":
        number(message["delta"], -0.25, 0.25)
        if type(message["phase"]) is not str or message["phase"] not in {"began", "changed", "ended", "cancelled"}:
            raise InvalidInput("Unknown magnification phase")
        if message["phase"] != "changed" and message["delta"] != 0:
            raise InvalidInput("Magnification boundaries must have zero delta")
    if kind in {"move", "scroll", "pan"}:
        limit = 500 if kind == "move" else 200
        number(message["dx"], -limit, limit)
        number(message["dy"], -limit, limit)
    elif kind == "gesture":
        if type(message["action"]) is not str or message["action"] not in GESTURE_CODES:
            raise InvalidInput("Unknown gesture action")
    elif kind in {"click", "button"}:
        if type(message["button"]) is not str or message["button"] not in {"left", "right"}:
            raise InvalidInput("Unknown button")
        integer(message.get("count", 1), 1, 3)
        if kind == "button" and (type(message["state"]) is not str or message["state"] not in {"down", "up"}):
            raise InvalidInput("Unknown button state")
    elif kind in {"key", "shortcut"}:
        allowed = KEY_CODES if kind == "key" else SHORTCUT_CODES
        if type(message["key"]) is not str or message["key"] not in allowed:
            raise InvalidInput("Unknown key")
    elif kind == "edit":
        integer(message["delete"], 0, 128)
        value = message["text"]
        if not isinstance(value, str) or len(value) > 512:
            raise InvalidInput("Text too long")
        try:
            if len(value.encode("utf-16-le")) // 2 > 512:
                raise InvalidInput("Text too long")
        except UnicodeEncodeError as exc:
            raise InvalidInput("Invalid Unicode") from exc
        if any((ord(c) < 32 and c not in "\n\t") or 0x7F <= ord(c) <= 0x9F for c in value):
            raise InvalidInput("Unsupported control character")
        return max(1, message["delete"] + math.ceil(len(value) / 16))
    return 1


def dispatch(controller, message):
    kind = message["type"]
    if kind == "move":
        controller.move(message["dx"], message["dy"])
    elif kind == "scroll":
        args = (message["dx"], message["dy"])
        controller.scroll(*args, message["phase"]) if "phase" in message else controller.scroll(*args)
    elif kind == "pan":
        controller.pan(message["dx"], message["dy"], message["phase"])
    elif kind == "gesture":
        controller.gesture(message["action"])
    elif kind == "magnify":
        controller.magnify(message["delta"], message["phase"])
    elif kind == "click":
        controller.click(message["button"], message.get("count", 1))
    elif kind == "button":
        controller.mouse_button(message["button"], message["state"] == "down", message["count"])
    elif kind == "edit":
        for _ in range(message["delete"]):
            controller.key("backspace")
        if message["text"]:
            controller.insert_text(message["text"])
    elif kind == "key":
        controller.key(message["key"])
    elif kind == "shortcut":
        controller.shortcut(message["key"])


@web.middleware
async def boundary(request, handler):
    state = request.app[STATE]
    hosts = request.headers.getall("Host", [])
    if len(hosts) != 1 or hosts[0] not in state.allowed_hosts():
        raise web.HTTPForbidden(text="Invalid host")
    if request.path in {"/pair", "/ws"}:
        expected_origin = f"{request.scheme}://{hosts[0]}"
        if request.headers.getall("Origin", []) != [expected_origin]:
            raise web.HTTPForbidden(text="Invalid origin")
    response = await handler(request)
    websocket_origin = f"{'wss' if request.secure else 'ws'}://{hosts[0]}"
    response.headers.update({
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
                                   f"connect-src 'self' {websocket_origin}; img-src 'self' data:; "
                                   "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    })
    return response


async def pair(request):
    state = request.app[STATE]
    peer = request.remote or "unknown"
    if state.failures.blocked(peer):
        raise web.HTTPTooManyRequests(text="Too many attempts. Wait 60 seconds.", headers={"Retry-After": "60"})
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        message = decode(await request.text())
        fields(message, {"code"})
        code = message["code"]
        valid = (type(code) is str and re.fullmatch(r"[0-9]{6}", code) is not None
                 and state.clock() < state.code_expires and secrets.compare_digest(code, state.code))
    except (InvalidInput, UnicodeError):
        valid = False
    if not valid:
        state.failures.fail(peer)
        raise web.HTTPUnauthorized(text="Invalid or expired code. Check the current code on your Mac.")
    if state.active is not None:
        raise web.HTTPConflict(text="A controller is connected. Disconnect it first.")
    return web.json_response({"token": state.issue_token()})


async def websocket(request):
    state = request.app[STATE]
    peer = request.remote or "unknown"
    if state.failures.blocked(peer) or not state.handshakes.take() or len(state.open_sockets) >= 8:
        raise web.HTTPTooManyRequests(text="Try again shortly.")
    ws = web.WebSocketResponse(timeout=1, max_msg_size=MAX_MESSAGE, compress=False)
    await ws.prepare(request)
    state.open_sockets.add(ws)
    authenticated = False
    try:
        try:
            first = await asyncio.wait_for(ws.receive(), timeout=5)
            if first.type != WSMsgType.TEXT:
                raise InvalidInput("Authentication required")
            auth = decode(first.data)
            fields(auth, {"type", "token"})
            if auth["type"] != "auth" or not state.valid_token(auth["token"]):
                raise InvalidInput("Pairing required")
        except (InvalidInput, asyncio.TimeoutError):
            state.failures.fail(peer)
            await ws.close(code=4001, message=b"Pairing required")
            return ws
        if state.active is not None:
            await ws.close(code=4009, message=b"Another controller is connected")
            return ws
        state.active, authenticated = ws, True
        epoch = secrets.token_urlsafe(16)
        next_seq = 1
        pinching = False
        input_dirty = False
        last_contact = state.clock()
        messages, work = Bucket(150, 200), Bucket(300, 500)
        await ws.send_json({"type": "ready", "epoch": epoch, "time": int(time.time() * 1000), "protocol": 6})
        while not ws.closed:
            # Recheck the Mac's current setting even while the phone is silent.
            try:
                incoming = await ws.receive(timeout=1)
            except asyncio.TimeoutError:
                incoming = None
            if incoming is not None and incoming.type in {WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED, WSMsgType.ERROR}:
                break
            now = state.clock()
            if now - last_contact >= state.connection_timeout_minutes() * 60:
                await ws.close(code=4008, message=b"Connection timed out")
                break
            # Release held input if the app vanishes before its pause arrives.
            if input_dirty and now - last_contact >= INPUT_RELEASE_SECONDS:
                state.controller.release_all()
                pinching = input_dirty = False
            if incoming is None:
                continue
            if incoming.type != WSMsgType.TEXT:
                await ws.close(code=1008, message=b"Text JSON required")
                break
            last_contact = now
            try:
                if not messages.take():
                    raise InvalidInput("Input rate exceeded")
                message = decode(incoming.data)
                kind = message.get("type")
                if kind == "ping":
                    fields(message, {"type"})
                    await ws.send_json({"type": "pong"})
                    continue
                if kind in ("pause", "resume"):
                    fields(message, {"type", "id"} if kind == "resume" else {"type"})
                    if kind == "resume":
                        resume_id = integer(message["id"], 1, 2**53 - 1)
                    state.controller.release_all()
                    pinching = input_dirty = False
                    if kind == "resume":
                        await ws.send_json({"type": "resumed", "id": resume_id, "time": int(time.time() * 1000)})
                    continue
                if kind == "unpair":
                    fields(message, {"type"})
                    state.forget_token()
                    await ws.close(code=1000, message=b"Pairing forgotten")
                    break
                cost = validate_event(message, epoch, next_seq, time.time() * 1000)
                if not work.take(cost):
                    raise InvalidInput("Input work rate exceeded")
                if message["type"] == "magnify":
                    beginning = message["phase"] == "began"
                    if beginning == pinching:
                        raise InvalidInput("Invalid magnification sequence")
                    pinching = message["phase"] in {"began", "changed"}
                elif pinching:
                    state.controller.magnify(0, "cancelled")
                    pinching = False
                input_dirty = True
                dispatch(state.controller, message)
                await ws.send_json({"type": "ack", "seq": next_seq})
                next_seq += 1
            except InvalidInput:
                # Never echo malformed messages, typed text, or token material.
                await ws.close(code=1008, message=b"Invalid, stale, or excessive input")
                break
            except Exception:
                await ws.close(code=1011, message=b"Input controller failed; check Accessibility")
                break
    finally:
        state.open_sockets.discard(ws)
        if authenticated:
            try:
                state.controller.release_all()
            finally:
                if state.active is ws:
                    state.active = None
    return ws


async def serve_file(request):
    filename = {"/": "index.html", "/style.css": "style.css", "/app.js": "app.js", "/text-sync.js": "text-sync.js", "/scroll-physics.js": "scroll-physics.js"}[request.path]
    return web.FileResponse(STATIC / filename)


async def lifecycle(app):
    state = app[STATE]

    async def rotate():
        while True:
            await asyncio.sleep(1)
            if state.clock() >= state.code_expires:
                state.rotate_code()

    task = asyncio.create_task(rotate())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    state.controller.release_all()


async def shutdown(app):
    with suppress(Exception):
        app[STATE].controller.release_all()
    sockets = tuple(app[STATE].open_sockets)
    await asyncio.gather(*(ws.close(code=1001, message=b"Server stopping") for ws in sockets))


def create_app(controller, authority="127.0.0.1:8765", announce=lambda code: None, clock=time.monotonic,
               connection_timeout_minutes=lambda: DEFAULT_CONNECTION_TIMEOUT_MINUTES, pairing_store=None,
               aliases=()):
    app = web.Application(client_max_size=MAX_MESSAGE, middlewares=[boundary])
    app[STATE] = State(controller, authority, announce, clock, connection_timeout_minutes, pairing_store, aliases)
    for route in ("/", "/style.css", "/app.js", "/text-sync.js", "/scroll-physics.js"):
        app.router.add_get(route, serve_file)
    app.router.add_post("/pair", pair)
    app.router.add_get("/ws", websocket)
    app.cleanup_ctx.append(lifecycle)
    app.on_shutdown.append(shutdown)
    return app


def private_ipv4(value):
    address = ipaddress.IPv4Address(value)
    networks = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16")
    if not any(address in ipaddress.ip_network(network) for network in networks):
        raise ValueError("Choose a private interface IPv4 address, not 0.0.0.0 or a public IP.")
    return str(address)


HOST_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def local_hostname():
    """Return this Mac's Bonjour name, which stays stable when the Wi-Fi IP changes."""
    try:
        found = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"],
                               capture_output=True, text=True, timeout=2, check=True)
        label = found.stdout.strip()
        if HOST_LABEL.fullmatch(label):
            return label.lower() + ".local"
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def authority_for(host, port, tls=True):
    default = 443 if tls else 80
    return host if port == default else f"{host}:{port}"


def local_ip():
    """Read local routing configuration; no external service or packets needed."""
    try:
        route = subprocess.run(["/sbin/route", "-n", "get", "default"], capture_output=True, text=True, timeout=2, check=True)
        interface = re.search(r"interface:\s*([a-zA-Z0-9]+)", route.stdout)
        if interface:
            found = subprocess.run(["/usr/sbin/ipconfig", "getifaddr", interface[1]], capture_output=True, text=True, timeout=2, check=True)
            return private_ipv4(found.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    # Route sockets/ipconfig may be restricted, and VPN defaults often point to
    # utun interfaces. Inspect physical interfaces locally, without network I/O.
    try:
        interfaces = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=2, check=True)
        candidates = set()
        for section in re.split(r"(?m)^(?=[A-Za-z0-9]+:)", interfaces.stdout):
            name = section.split(":", 1)[0]
            if re.fullmatch(r"(?:en|bridge)[0-9]+", name) and "status: active" in section:
                for value in re.findall(r"(?m)^\s+inet\s+([0-9.]+)", section):
                    with suppress(ValueError):
                        candidates.add(private_ipv4(value))
        if len(candidates) == 1:
            return candidates.pop()
        # Multiple active private networks are ambiguous: require explicit --host.
    except (OSError, subprocess.SubprocessError):
        pass
    raise RuntimeError("Could not identify a private LAN IP. Run ./start.sh --host YOUR_MAC_WIFI_IP (System Settings → Wi-Fi → Details → TCP/IP).")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", help="Specific private IPv4 interface; auto-detected by default")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--dry-run", action="store_true", help="Mock input only; no physical input or Accessibility needed")
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    parser.add_argument("--certificate-dir", type=Path, help="Persistent local HTTPS identity folder")
    parser.add_argument("--export-profile", type=Path, help="Save this Mac's public iPhone certificate profile")
    parser.add_argument("--http", action="store_true", help="Unencrypted preview; allowed only with --dry-run")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("provide both --tls-cert and --tls-key")
    if args.http and (not args.dry_run or args.tls_cert or args.export_profile):
        parser.error("--http is only for --dry-run previews without certificate options")
    if args.tls_cert and args.export_profile:
        parser.error("export the trusted issuer separately when using a custom certificate")
    try:
        host = private_ipv4(args.host) if args.host else local_ip()
        tls = None
        hostname = None if ipaddress.IPv4Address(host).is_loopback else local_hostname()
        if args.tls_cert:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.minimum_version = ssl.TLSVersion.TLSv1_2
            tls.load_cert_chain(args.tls_cert, args.tls_key)
        elif not args.http:
            from tls_identity import CertificateStore, certificate_profile
            identity = CertificateStore(args.certificate_dir).ensure(host, dns_names=(hostname,) if hostname else ())
            tls = identity.context
            print(f"HTTPS certificate: {identity.name}\nSHA-256: {identity.fingerprint}", flush=True)
            if args.export_profile:
                args.export_profile.write_bytes(certificate_profile(identity.certificate_der, identity.name))
                print(f"Saved public iPhone certificate profile: {args.export_profile}\n"
                      "Transfer securely, install in iPhone Settings, then enable it in Certificate Trust Settings. "
                      "Never bypass a Safari certificate warning.", flush=True)
        controller = MockInputController() if args.dry_run else MacInputController()
    except (ValueError, RuntimeError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    scheme = "https" if tls else "http"
    phone_host = hostname or host
    authority = authority_for(phone_host, args.port, tls=bool(tls))
    aliases = () if phone_host == host else (authority_for(host, args.port, tls=bool(tls)),)
    print(f"\nOpen on your iPhone: {scheme}://{authority}", flush=True)
    if aliases:
        print(f"If that name does not resolve, use {scheme}://{aliases[0]}", flush=True)
    if not tls:
        print("Unencrypted LAN traffic. Use trusted private Wi-Fi only; never expose this port to the internet.", flush=True)
    if args.dry_run:
        print("DRY RUN: input is recorded only in bounded memory; nothing controls your Mac.", flush=True)

    def announce(code):
        print(f"Pairing code: {code}  (valid {PAIR_TTL}s; one use)", flush=True)

    app = create_app(controller, authority, announce, pairing_store=PairingStore(), aliases=aliases)
    # Access logging stays disabled: no payloads, tokens, or query strings logged.
    web.run_app(app, host=host, port=args.port, ssl_context=tls, access_log=None, print=None, shutdown_timeout=2)


if __name__ == "__main__":
    main()

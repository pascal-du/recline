"""Own the local server inside the app process: no detached server to orphan."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
import threading
import time

from aiohttp import web

from controller import MacInputController
from server import (CONNECTION_TIMEOUT_MINUTES, DEFAULT_CONNECTION_TIMEOUT_MINUTES,
                    PAIR_TTL, STATE, create_app, local_ip, private_ipv4)
from tls_identity import CertificateStore, CertificateError


@dataclass(frozen=True)
class ServerSnapshot:
    phase: str = "stopped"
    url: str = ""
    code: str = ""
    expires: float = 0
    connected: bool = False
    message: str = ""
    error_kind: str = ""
    certificate_der: bytes = field(default=b"", repr=False)
    certificate_name: str = ""
    certificate_fingerprint: str = ""

    @property
    def pairing_url(self):
        if self.phase != "running" or not self.url or not self.code or self.expires <= time.monotonic():
            return ""
        # Fragments never enter the HTTP request or its referrer.
        return f"{self.url}/#pair={self.code}"


class LocalServer:
    def __init__(self, host=None, port=8765, controller_factory=MacInputController,
                 ip_resolver=local_ip, certificate_store=None,
                 connection_timeout_minutes=DEFAULT_CONNECTION_TIMEOUT_MINUTES):
        self.host, self.port = host, port
        self.controller_factory, self.ip_resolver = controller_factory, ip_resolver
        self.certificate_store = certificate_store or CertificateStore()
        self._lock = threading.RLock()
        self.set_connection_timeout(connection_timeout_minutes)
        self._snapshot = ServerSnapshot()
        self._thread = None
        self._loop = None
        self._wake = None
        self._stop = threading.Event()

    def snapshot(self):
        with self._lock:
            return self._snapshot

    def connection_timeout(self):
        with self._lock:
            return self._connection_timeout

    def set_connection_timeout(self, minutes):
        with self._lock:
            self._connection_timeout = (minutes if minutes in CONNECTION_TIMEOUT_MINUTES
                                        else DEFAULT_CONNECTION_TIMEOUT_MINUTES)

    def _publish(self, **changes):
        with self._lock:
            self._snapshot = replace(self._snapshot, **changes)

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._stop.clear()
            self._snapshot = ServerSnapshot(phase="starting")
            self._thread = threading.Thread(target=self._run, name="Recline server", daemon=True)
            self._thread.start()
        return True

    def stop(self, timeout=4):
        self._stop.set()
        with self._lock:
            loop, wake, thread = self._loop, self._wake, self._thread
        if loop and wake:
            try:
                loop.call_soon_threadsafe(wake.set)
            except RuntimeError:
                pass  # The worker already closed its loop.
        if thread and thread is not threading.current_thread():
            thread.join(timeout)
        stopped = not thread or not thread.is_alive()
        if stopped:
            self._publish(phase="stopped", url="", code="", connected=False, message="", error_kind="")
        return stopped

    def _run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lock:
            self._loop = loop
        try:
            loop.run_until_complete(self._serve())
        except Exception as exc:
            if isinstance(exc, CertificateError):
                message, kind = str(exc), "certificate"
            elif isinstance(exc, RuntimeError) and "Accessibility" in str(exc):
                message, kind = "Allow Recline in System Settings → Privacy & Security → Accessibility.", "permission"
            elif isinstance(exc, OSError) and exc.errno in {48, 98}:
                message, kind = f"Port {self.port} is in use. Stop the previous Terminal server, then choose Restart server.", "port"
            elif isinstance(exc, RuntimeError) and "private LAN IP" in str(exc):
                message, kind = "Could not choose a Wi-Fi address. Use Network settings in the Recline menu to enter your Mac's private IPv4 address.", "network"
            elif isinstance(exc, OSError) and exc.errno in {49, 99}:
                message, kind = "The saved network address is no longer available. Choose Automatic in Recline's Network settings.", "network"
            else:
                # Only configuration/startup failures reach here; never input data.
                message, kind = str(exc), "startup"
            self._publish(phase="error", url="", code="", connected=False, message=message, error_kind=kind)
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            with self._lock:
                self._loop = self._wake = None

    async def _serve(self):
        wake = asyncio.Event()
        with self._lock:
            self._wake = wake
        if self._stop.is_set():
            return
        host = private_ipv4(self.host) if self.host else self.ip_resolver()
        if self._stop.is_set():
            return
        tls = self.certificate_store.ensure(host)
        self._publish(certificate_der=tls.certificate_der, certificate_name=tls.name,
                      certificate_fingerprint=tls.fingerprint)
        if self._stop.is_set():
            return
        controller = self.controller_factory()
        if self._stop.is_set():
            controller.release_all()
            return
        authority = host if self.port == 443 else f"{host}:{self.port}"

        def announce(code):
            self._publish(code=code, expires=time.monotonic() + PAIR_TTL)

        app = create_app(controller, authority, announce, connection_timeout_minutes=self.connection_timeout)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        try:
            await runner.setup()
            await web.TCPSite(runner, host, self.port, ssl_context=tls.context).start()
            self._publish(phase="running", url=f"https://{authority}", message="", error_kind="")
            next_certificate_check = time.monotonic() + 3600
            while not self._stop.is_set():
                if time.monotonic() >= next_certificate_check:
                    # Reload in place for new TLS handshakes; existing sessions stay open.
                    self.certificate_store.ensure(host, context=tls.context)
                    next_certificate_check = time.monotonic() + 3600
                self._publish(connected=app[STATE].active is not None)
                try:
                    await asyncio.wait_for(wake.wait(), timeout=0.25)
                except asyncio.TimeoutError:
                    pass
        finally:
            # Release held input before waiting for network close handshakes.
            try:
                controller.release_all()
            finally:
                await runner.cleanup()
        self._publish(phase="stopped", url="", code="", connected=False)

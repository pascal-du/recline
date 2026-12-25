"""Recline's native macOS status item and self-updating pairing QR window."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import socket
import sys
import time

import AppKit as A
import Foundation as F
import Quartz
import objc
from ApplicationServices import AXIsProcessTrusted

from app_runtime import LocalServer
from controller import MockInputController
from server import CONNECTION_TIMEOUT_MINUTES, PairingStore, private_ipv4
from tls_identity import CertificateStore, certificate_profile

BUNDLE_ID = "local.recline.remote"


def status_image():
    """Use separate 1×/2× alpha templates so macOS supplies the menu-bar tint."""
    image = A.NSImage.alloc().initWithSize_((18, 18))
    for filename in ("StatusIcon.png", "StatusIcon@2x.png"):
        data = F.NSData.dataWithContentsOfFile_(str(Path(__file__).parent / "assets" / filename))
        representation = A.NSBitmapImageRep.imageRepWithData_(data) if data else None
        if representation is None:
            raise RuntimeError(f"Missing menu-bar icon: {filename}")
        representation.setSize_((18, 18))
        image.addRepresentation_(representation)
    image.setTemplate_(True)
    return image


def qr_image(payload):
    """Native Core Image QR encoder; no external service, image file or QR library."""
    data = payload.encode("utf-8")
    qr = Quartz.CIFilter.filterWithName_("CIQRCodeGenerator")
    qr.setValue_forKey_(F.NSData.dataWithBytes_length_(data, len(data)), "inputMessage")
    qr.setValue_forKey_("M", "inputCorrectionLevel")
    output = qr.valueForKey_("outputImage")
    if output is None:
        raise RuntimeError("Could not generate the pairing QR code")
    extent = output.extent()
    white = Quartz.CIImage.imageWithColor_(Quartz.CIColor.colorWithRed_green_blue_alpha_(1, 1, 1, 1))
    quiet_rect = ((extent.origin.x - 4, extent.origin.y - 4), (extent.size.width + 8, extent.size.height + 8))
    output = output.imageByCompositingOverImage_(white).imageByCroppingToRect_(quiet_rect)
    output = output.imageByApplyingTransform_(Quartz.CGAffineTransformMakeTranslation(-output.extent().origin.x, -output.extent().origin.y))
    scale = max(1, int(320 / output.extent().size.width))
    output = output.imageByApplyingTransform_(Quartz.CGAffineTransformMakeScale(scale, scale))
    rep = A.NSCIImageRep.imageRepWithCIImage_(output)
    image = A.NSImage.alloc().initWithSize_(rep.size())
    image.addRepresentation_(rep)
    return image


class AppDelegate(F.NSObject):
    @objc.python_method
    def configure(self, args):
        self.args = args
        self.qr_window = None
        self.last_qr = None
        self.did_show_setup = False
        self.did_show_qr = False
        self.quitting = False
        defaults = F.NSUserDefaults.standardUserDefaults()
        host = args.host or defaults.stringForKey_("BindHost") or None
        port = args.port or defaults.integerForKey_("BindPort") or 8765
        timeout = defaults.integerForKey_("ConnectionTimeoutMinutes")
        self.service = LocalServer(host, port, connection_timeout_minutes=timeout,
                                   **({"controller_factory": MockInputController} if args.dry_run else {}))

    def applicationDidFinishLaunching_(self, notification):
        self.status_item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
        self.status_item.button().setImage_(status_image())
        self.status_item.button().setAccessibilityLabel_("Recline")
        self.menu = A.NSMenu.alloc().initWithTitle_("Recline")
        self.menu.setAutoenablesItems_(False)
        self.state_item = self.add_item("Starting server…", None)
        self.url_item = self.add_item("", None)
        self.code_item = self.add_item("", None)
        self.menu.addItem_(A.NSMenuItem.separatorItem())
        self.qr_item = self.add_item("Show pairing QR code…", "showQR:")
        self.copy_item = self.add_item("Copy phone address", "copyAddress:")
        self.https_item = self.add_item("Set up HTTPS on iPhone…", "httpsSetup:")
        self.permission_item = self.add_item("Open Accessibility settings…", "openPermissions:")
        self.menu.addItem_(A.NSMenuItem.separatorItem())
        self.toggle_item = self.add_item("Stop server", "toggleServer:")
        self.add_item("Restart server", "restartServer:")
        self.add_item("Network settings…", "networkSettings:")
        timeout_menu = A.NSMenu.alloc().initWithTitle_("Connection timeout")
        for minutes in CONNECTION_TIMEOUT_MINUTES:
            value, unit = (minutes // 60, "hour") if minutes >= 60 else (minutes, "minute")
            title = f"{value} {unit}{'s' if value != 1 else ''}"
            item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "setConnectionTimeout:", "")
            item.setTarget_(self)
            item.setTag_(minutes)
            timeout_menu.addItem_(item)
        self.timeout_menu = timeout_menu
        timeout_item = self.add_item("Connection timeout", None)
        timeout_item.setSubmenu_(timeout_menu)
        timeout_item.setEnabled_(True)
        self.menu.addItem_(A.NSMenuItem.separatorItem())
        self.add_item("Quit Recline", "quit:", "q")
        self.menu.setDelegate_(self)
        self.status_item.setMenu_(self.menu)
        # Cmd-Q also works when the QR window is frontmost.
        main_menu = A.NSMenu.alloc().init()
        app_item = A.NSMenuItem.alloc().init()
        app_menu = A.NSMenu.alloc().initWithTitle_("Recline")
        quit_item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Quit Recline", "quit:", "q")
        quit_item.setTarget_(self)
        app_menu.addItem_(quit_item)
        app_item.setSubmenu_(app_menu)
        main_menu.addItem_(app_item)
        A.NSApplication.sharedApplication().setMainMenu_(main_menu)
        self.timer = F.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(1, self, "tick:", None, True)
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, F.NSRunLoopCommonModes)
        self.service.start()
        self.refresh()

    @objc.python_method
    def add_item(self, title, action, key=""):
        item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
        if action:
            item.setTarget_(self)
        else:
            item.setEnabled_(False)
        self.menu.addItem_(item)
        return item

    def menuWillOpen_(self, menu):
        self.refresh()

    def tick_(self, timer):
        if self.quitting:
            return
        state = self.service.snapshot()
        if state.error_kind == "permission" and AXIsProcessTrusted():
            self.service.start()
        self.refresh()

    @objc.python_method
    def refresh(self):
        state = self.service.snapshot()
        title = {"starting": "Starting server…", "stopped": "Server stopped", "error": "Server needs attention"}.get(state.phase)
        if state.phase == "running":
            title = "Phone connected" if state.connected else "Ready for your iPhone"
        if self.args.dry_run:
            title = "Preview · " + title
        self.state_item.setTitle_(title)
        self.status_item.button().setToolTip_(f"Recline — {title}")
        self.url_item.setTitle_(state.url or state.message or "")
        remaining = max(0, int(state.expires - time.monotonic()))
        self.code_item.setTitle_(f"Pairing code: {state.code} · {remaining}s" if state.phase == "running" else "")
        self.copy_item.setEnabled_(state.phase == "running")
        self.https_item.setEnabled_(bool(state.certificate_der))
        self.toggle_item.setTitle_("Stop server" if state.phase in {"running", "starting"} else "Start server")
        timeout = self.service.connection_timeout()
        for item in self.timeout_menu.itemArray():
            item.setState_(A.NSControlStateValueOn if item.tag() == timeout
                           else A.NSControlStateValueOff)
        self.permission_item.setHidden_(state.error_kind != "permission")
        if self.qr_window:
            self.update_qr(state)
        if state.error_kind == "permission" and not self.did_show_setup:
            self.did_show_setup = True
            self.showQR_(None)
        elif state.phase == "running" and not self.did_show_qr:
            self.did_show_qr = True
            self.showQR_(None)

    @objc.python_method
    def label(self, text, rect, size=12):
        label = A.NSTextField.labelWithString_(text)
        label.setFrame_(rect)
        label.setFont_(A.NSFont.systemFontOfSize_(size))
        label.setAlignment_(A.NSTextAlignmentCenter)
        self.qr_window.contentView().addSubview_(label)
        return label

    @objc.python_method
    def build_window(self):
        style = A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable | A.NSWindowStyleMaskMiniaturizable
        self.qr_window = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((0, 0), (420, 560)), style, A.NSBackingStoreBuffered, False)
        self.qr_window.setTitle_("Recline · Connect your iPhone")
        self.qr_window.setReleasedWhenClosed_(False)
        self.qr_window.center()
        self.heading = self.label("Scan with your iPhone camera", ((20, 520), (380, 25)), 17)
        self.subtitle = self.label("Same Wi-Fi · pairs automatically", ((20, 499), (380, 18)), 12)
        self.white_box = A.NSView.alloc().initWithFrame_(((26, 126), (368, 368)))
        self.white_box.setWantsLayer_(True)
        self.white_box.layer().setBackgroundColor_(A.NSColor.whiteColor().CGColor())
        self.qr_window.contentView().addSubview_(self.white_box)
        self.image_view = A.NSImageView.alloc().initWithFrame_(((24, 24), (320, 320)))
        self.image_view.setImageScaling_(A.NSImageScaleNone)
        self.white_box.addSubview_(self.image_view)
        self.help_text = self.label("", ((40, 220), (340, 150)), 14)
        self.help_text.setUsesSingleLineMode_(False)
        self.help_text.setLineBreakMode_(A.NSLineBreakByWordWrapping)
        self.code_label = self.label("", ((20, 91), (380, 28)), 19)
        self.address_label = self.label("", ((20, 65), (380, 20)), 12)
        self.footnote = self.label("", ((20, 38), (380, 22)), 11)
        self.action_button = A.NSButton.alloc().initWithFrame_(((95, 6), (230, 30)))
        self.action_button.setBezelStyle_(A.NSBezelStyleRounded)
        self.action_button.setTarget_(self)
        self.qr_window.contentView().addSubview_(self.action_button)

    @objc.python_method
    def update_qr(self, state):
        link = state.pairing_url
        self.white_box.setHidden_(not bool(link))
        self.help_text.setHidden_(bool(link))
        self.action_button.setHidden_(False)
        if link:
            if link != self.last_qr:
                self.image_view.setImage_(qr_image(link))
                self.last_qr = link
            self.heading.setStringValue_("Scan with your iPhone camera")
            self.subtitle.setStringValue_("HTTPS · same Wi-Fi · pairs automatically" if not self.args.dry_run else "HTTPS preview · no Mac input")
            self.code_label.setStringValue_(f"{state.code}  ·  {max(0, int(state.expires - time.monotonic()))}s")
            self.address_label.setStringValue_(state.url)
            self.footnote.setStringValue_("First visit? Set up the iPhone certificate below.")
            self.action_button.setTitle_("Set up HTTPS on iPhone…")
            self.action_button.setAction_("httpsSetup:")
        else:
            self.last_qr = None
            self.heading.setStringValue_("One-time setup" if state.error_kind == "permission" else "Recline")
            self.subtitle.setStringValue_("Allow your Mac to receive input from the iPhone")
            self.help_text.setStringValue_(state.message or ("Starting the local server…" if state.phase == "starting" else "Refreshing pairing code…" if state.phase == "running" else "The server is stopped."))
            self.code_label.setStringValue_("")
            self.address_label.setStringValue_("")
            self.footnote.setStringValue_("Keep Recline open while controlling your Mac.")
            self.action_button.setTitle_("Open Accessibility settings" if state.error_kind == "permission" else "Start / Retry")
            self.action_button.setAction_("openPermissions:" if state.error_kind == "permission" else "restartServer:")

    def showQR_(self, sender):
        if self.qr_window is None:
            self.build_window()
        self.update_qr(self.service.snapshot())
        A.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        self.qr_window.makeKeyAndOrderFront_(None)

    def copyAddress_(self, sender):
        url = self.service.snapshot().url
        if url:
            board = A.NSPasteboard.generalPasteboard()
            board.clearContents()
            board.setString_forType_(url, A.NSPasteboardTypeString)

    def openPermissions_(self, sender):
        A.NSWorkspace.sharedWorkspace().openURL_(F.NSURL.URLWithString_("x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"))

    def httpsSetup_(self, sender):
        state = self.service.snapshot()
        if not state.certificate_der:
            return
        alert = A.NSAlert.alloc().init()
        alert.setMessageText_("One-time HTTPS setup on your iPhone")
        alert.setInformativeText_(
            "1. Save this Mac's certificate profile, then send it to your iPhone using AirDrop or another trusted transfer.\n"
            "2. Install it in Settings → General → VPN & Device Management.\n"
            "3. Enable it in Settings → General → About → Certificate Trust Settings.\n"
            "4. Scan Recline's QR again. Never bypass a Safari certificate warning.\n\n"
            "This adds a root certificate to your iPhone's trust store. Install only the profile exported by your own Mac. "
            "It contains one public certificate; its private signing key stays on this Mac. "
            "Anyone who obtains that key could impersonate HTTPS sites to this iPhone. "
            "Remove the profile when you stop using Recline.\n\n"
            f"Certificate: {state.certificate_name}\nSHA-256: {state.certificate_fingerprint}")
        alert.addButtonWithTitle_("Save certificate profile…")
        alert.addButtonWithTitle_("Close")
        if alert.runModal() != A.NSAlertFirstButtonReturn:
            return
        panel = A.NSSavePanel.savePanel()
        panel.setNameFieldStringValue_("Recline-iPhone-HTTPS.mobileconfig")
        panel.setAllowedFileTypes_(["mobileconfig"])
        panel.setCanCreateDirectories_(True)
        if panel.runModal() == A.NSModalResponseOK:
            data = certificate_profile(state.certificate_der, state.certificate_name)
            saved = F.NSData.dataWithBytes_length_(data, len(data)).writeToURL_atomically_(panel.URL(), True)
            if saved:
                A.NSWorkspace.sharedWorkspace().activateFileViewerSelectingURLs_([panel.URL()])
            else:
                error = A.NSAlert.alloc().init()
                error.setMessageText_("The certificate profile could not be saved. Choose a writable folder and try again.")
                error.runModal()

    def toggleServer_(self, sender):
        if self.service.snapshot().phase in {"running", "starting"}:
            self.service.stop()
        else:
            self.service.start()
        self.refresh()

    def restartServer_(self, sender):
        if self.service.stop():
            self.service.start()
        self.refresh()

    def setConnectionTimeout_(self, sender):
        self.service.set_connection_timeout(sender.tag())
        F.NSUserDefaults.standardUserDefaults().setInteger_forKey_(self.service.connection_timeout(),
                                                                   "ConnectionTimeoutMinutes")
        self.refresh()

    def networkSettings_(self, sender):
        alert = A.NSAlert.alloc().init()
        alert.setMessageText_("Local network")
        alert.setInformativeText_("Leave the address blank to detect Wi-Fi automatically. Only private IPv4 addresses are accepted.")
        alert.addButtonWithTitle_("Apply and restart")
        alert.addButtonWithTitle_("Cancel")
        view = A.NSView.alloc().initWithFrame_(((0, 0), (300, 80)))
        host_field = A.NSTextField.alloc().initWithFrame_(((0, 44), (300, 25)))
        host_field.setPlaceholderString_("Automatic Wi-Fi address")
        host_field.setStringValue_(self.service.host or "")
        port_field = A.NSTextField.alloc().initWithFrame_(((0, 6), (300, 25)))
        port_field.setStringValue_(str(self.service.port))
        view.addSubview_(host_field)
        view.addSubview_(port_field)
        alert.setAccessoryView_(view)
        if alert.runModal() != A.NSAlertFirstButtonReturn:
            return
        try:
            host = host_field.stringValue().strip()
            host = private_ipv4(host) if host else None
            port = int(port_field.stringValue())
            if not 1024 <= port <= 65535:
                raise ValueError("Choose a port between 1024 and 65535.")
        except ValueError as exc:
            error = A.NSAlert.alloc().init()
            error.setMessageText_(str(exc))
            error.runModal()
            return
        if not self.service.stop():
            return
        self.service.host, self.service.port = host, port
        defaults = F.NSUserDefaults.standardUserDefaults()
        defaults.setObject_forKey_(host or "", "BindHost")
        defaults.setInteger_forKey_(port, "BindPort")
        self.service.start()
        self.refresh()

    def quit_(self, sender):
        A.NSApplication.sharedApplication().terminate_(None)

    def applicationShouldTerminate_(self, application):
        self.quitting = True
        self.timer.invalidate()
        self.service.stop()
        return A.NSTerminateNow

    def applicationWillTerminate_(self, notification):
        self.service.stop(timeout=0.2)

    def applicationShouldHandleReopen_hasVisibleWindows_(self, application, visible):
        self.showQR_(None)
        return True


def smoke_test():
    """Exercise the bundled server/resources with mock input, then stop it."""
    import urllib.request
    import tempfile
    import ssl
    import asyncio
    import aiohttp
    icon = status_image()
    if not icon.isTemplate() or len(icon.representations()) != 2 or icon.size() != (18, 18):
        raise RuntimeError("Bundled menu-bar icon is invalid")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    temporary = tempfile.TemporaryDirectory(prefix="recline-https-smoke-")
    store = CertificateStore(temporary.name)
    mock = MockInputController()
    service = LocalServer("127.0.0.1", port, controller_factory=lambda: mock, certificate_store=store,
                          pairing_store=PairingStore(Path(temporary.name) / "pairing.json"))
    service.start()
    try:
        deadline = time.monotonic() + 12
        while service.snapshot().phase == "starting" and time.monotonic() < deadline:
            time.sleep(0.05)
        state = service.snapshot()
        if state.phase != "running" or not state.pairing_url.startswith("https://"):
            raise RuntimeError(state.message or "Bundled server did not start")
        context = ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(state.certificate_der))
        with urllib.request.urlopen(state.url, timeout=2, context=context) as response:
            if response.status != 200 or b'id="trackpad"' not in response.read():
                raise RuntimeError("Bundled frontend missing")
        with urllib.request.urlopen(state.url + "/app.js", timeout=2, context=context) as response:
            if b"pair" not in response.read():
                raise RuntimeError("Bundled JavaScript missing")
        async def mock_pinch():
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=context)) as client:
                async with client.post(state.url + "/pair", json={"code": state.code}, headers={"Origin": state.url}) as response:
                    if response.status != 200:
                        raise RuntimeError("Bundled pairing failed")
                    token = (await response.json())["token"]
                async with client.ws_connect(state.url + "/ws", origin=state.url) as ws:
                    await ws.send_json({"type": "auth", "token": token})
                    ready = await ws.receive_json(timeout=2)
                    if ready.get("protocol", 0) < 5:
                        raise RuntimeError("Bundled automatic pan protocol is missing")
                    for sequence, (delta, phase) in enumerate([(0, "began"), (.1, "changed"), (0, "ended")], 1):
                        await ws.send_json({"type": "magnify", "delta": delta, "phase": phase,
                                            "epoch": ready["epoch"], "seq": sequence, "at": time.time() * 1000})
                        if (await ws.receive_json(timeout=2)).get("seq") != sequence:
                            raise RuntimeError("Bundled pinch acknowledgement failed")
                    for sequence, phase in enumerate(["began", "changed", "ended", "momentum_began", "momentum_ended"], 4):
                        await ws.send_json({"type": "pan", "dx": 10, "dy": 0, "phase": phase,
                                            "epoch": ready["epoch"], "seq": sequence, "at": time.time() * 1000})
                        if (await ws.receive_json(timeout=2)).get("seq") != sequence:
                            raise RuntimeError("Bundled automatic pan acknowledgement failed")
            if [(call[1], call[2]) for call in mock.calls if call[0] == "magnify"] != [(0, "began"), (.1, "changed"), (0, "ended")]:
                raise RuntimeError("Bundled pinch did not reach the mock controller")
            if [call[3] for call in mock.calls if call[0] == "pan"] != ["began", "changed", "ended", "momentum_began", "momentum_ended"]:
                raise RuntimeError("Bundled automatic pan did not reach the mock controller")
        asyncio.run(mock_pinch())
        if not service.stop():
            raise RuntimeError("Server did not stop")
        with socket.socket() as sock:
            sock.settimeout(0.2)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                raise RuntimeError("Server socket still open after stop")
        print("SELFTEST_OK: icon, verified HTTPS/WSS, mock pinch/pan dispatch, frontend and shutdown", flush=True)
    finally:
        service.stop()
        temporary.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--check-icon", action="store_true", help="Validate bundled icon assets without starting the server")
    args = parser.parse_args()
    if args.check_icon:
        icon = status_image()
        if not icon.isTemplate() or len(icon.representations()) != 2 or icon.size() != (18, 18):
            raise RuntimeError("Bundled menu-bar icon is invalid")
        print("ICON_OK: native 18-point menu-bar template with 1x/2x representations", flush=True)
        return
    if args.smoke_test:
        smoke_test()
        return
    # Finder normally reopens the existing app; this also protects direct launches.
    for other in A.NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE_ID):
        if other.processIdentifier() != os.getpid():
            other.activateWithOptions_(A.NSApplicationActivateIgnoringOtherApps)
            return
    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
    delegate = AppDelegate.alloc().init()
    delegate.configure(args)
    app.setDelegate_(delegate)
    app.run()


if __name__ == "__main__":
    main()

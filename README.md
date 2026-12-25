# Recline — iPhone remote input for macOS

A small self-hosted trackpad and live keyboard. Python/aiohttp serves the phone UI and WebSocket; a separate PyObjC/Quartz controller generates Mac input. No accounts, cloud, ads, telemetry, clipboard-based text injection, frontend packages, or iOS app.

## Open the menu-bar app

Use **Recline.app** from the companion `Recline-macOS-arm64.zip`. This build is for Apple Silicon Macs; it bundles Python, the server and the phone page. No Terminal, Python installation or internet connection is needed to run it.

1. If the previous Terminal server is running, stop it once with **Ctrl-C**.
2. Unzip the app, move it to **Applications**, then open **Recline**.
3. On first use, allow **Recline** in **System Settings → Privacy & Security → Accessibility**. The setup window has a button to open that pane. If Recline is not listed, use **+** to add the app from Applications. Recline retries automatically after permission is granted. Permission previously granted to Terminal does not cover this app.
4. On the first phone connection, choose **Set up HTTPS on iPhone…** in Recline and follow the certificate setup below.
5. With the iPhone on the same Wi-Fi, point its Camera at the QR code and tap the link. Safari opens the Mac's stable `.local` address and pairs automatically. There is no code to type.
6. Close the QR window when finished pairing. Recline stays in the menu bar and continues serving the phone. Choose **Quit Recline** from its menu (or **⌘Q** in its window) to stop the server and disconnect the phone.

The menu includes **Show pairing QR code**, the current address and code, **Stop/Start server**, **Restart server**, and **Network settings**. Codes expire after two minutes and rotate after use. Scan the current QR if an old scan has expired. A connected phone must disconnect before another can pair. A previously paired phone can reconnect with its saved token after the page is closed, and after Recline is quit or restarted. Use **Forget pairing** on the phone to revoke that trust.

Choose **Recline menu → Connection timeout** to set how long the Mac holds a connection after the phone stops sending messages. Options are 1, 3, 5, 10, 15, or 30 minutes, and 1, 2, or 4 hours. The default is 1 minute. The choice is saved and takes effect on the current connection.

The QR contains `https://MAC_NAME.local:PORT/#pair=123456`. That Bonjour name stays the same when the Mac's Wi-Fi IP changes, so a Home Screen icon can keep opening Recline. If the name does not resolve, the current IP address still works as a fallback. The six-digit code is in the URL fragment, which is not sent in HTTP requests or referrers. The page removes it from the current history entry before submitting it to the local pairing endpoint. Long-lived session tokens never appear in QR codes or URLs. QR generation uses macOS Core Image locally, without an external QR service.

To keep Recline on the iPhone Home Screen, open the QR link in Safari, tap **Share**, then **Add to Home Screen**. Safari and the Home Screen icon keep separate saved pairings, so pair once from the icon. After that, opening the icon reconnects with the remembered token, including after the Mac's IP changes.

The server runs on a worker thread **inside the app process**. Normal quit releases held input and closes the listening socket. There is no detached server subprocess to survive a quit or Force Quit. Force Quit bypasses graceful input cleanup, so use the app's Quit command when possible. An existing unrelated server is never killed automatically; a port conflict is reported in the app.

Automatic address discovery uses the existing private-interface logic. If the Wi-Fi IP changes while Recline is running, the menu-bar app rebinds to the new address and keeps the same `.local` name. Use **Network settings** to select a private IPv4 address or another port if needed; leave the address blank for automatic selection. Allow incoming connections if macOS Firewall asks. This locally built app has an ad-hoc signature, rather than a Developer ID signature/notarization. The bundle declares macOS 12 or later; it was built on macOS 14.4 and has not been tested on older systems or Intel Macs.

## One-time iPhone HTTPS setup

Recline 1.1 serves the page and live input through **HTTPS/WSS**, with TLS 1.2 or later. It does not open a plain HTTP listener or downgrade when certificate setup fails. The certificate is unique to this Mac and kept outside the app bundle, so replacing the app retains the identity.

1. Open **Set up HTTPS on iPhone…** from the menu or QR window.
2. Choose **Save certificate profile…**. Transfer the saved `Recline-iPhone-HTTPS.mobileconfig` to your iPhone using **AirDrop or another trusted transfer**. Do this first setup on a network/transfer you trust; do not fetch a replacement profile from an untrusted HTTP page.
3. Install the profile under **Settings → General → VPN & Device Management** (or **Profile Downloaded**). Check that its certificate name matches the unique `Recline … Local CA` name shown by the Mac. It is a locally generated unsigned profile containing only that public certificate; there is no device management, VPN, proxy or private key in it.
4. Go to **Settings → General → About → Certificate Trust Settings** and enable full trust for that same certificate. iOS requires this separately for manually installed roots. [Apple's instructions](https://support.apple.com/en-us/102390).
5. Scan the current QR again. Safari must accept the HTTPS connection without a certificate warning. **Do not bypass a certificate warning.** Verify the system date, current IP and installed certificate if it fails.

Installing a root certificate expands your iPhone's trust store: whoever possesses its signing key could impersonate HTTPS websites to that phone. The signing key stays on this Mac in an owner-only folder/files; never share or upload that folder. Only the public certificate profile should be transferred. The setup dialog displays its SHA-256 fingerprint as an additional comparison. No certificate is installed or trusted automatically on either device. Remove the profile in VPN & Device Management when you stop using Recline or no longer trust the Mac.

Recline stores its identity under `~/Library/Application Support/Recline/HTTPS/` (folder mode 0700, files 0600). App updates reuse it. Server certificates are valid for up to 90 days and are checked/renewed at server startup and hourly while running. Changing the Mac's private IP generates a matching server certificate under the same root, without another phone trust installation. The root lasts five years; expiration, missing existing identity data or corruption stops startup and requires deliberate recovery/new trust setup. Restore the identity from a secure backup, or—after removing the old profile from your phone—move aside the old HTTPS folder and start again to create a new identity. Do not distribute a pre-generated identity with app builds.

HTTPS protects the page, pairing requests, tokens and input against network eavesdropping/tampering when certificate verification succeeds. Pairing/Origin checks, rate limits and one-controller ownership still apply. Other Wi-Fi devices can still reach the listening service and attempt disruption or exploit bugs; HTTPS is not a firewall or protection for compromised endpoints. Do not port-forward the service. Wi-Fi client isolation may still block communication. HTTP tabs from earlier versions must be replaced with the new HTTPS QR link; they do not share the same browser session storage.

## Start from source (optional)

Requires macOS, Python **3.10 or later** with `venv`/pip, a recent Safari on iPhone, and a reachable private network between the devices.

From this directory, run:

```sh
./start.sh
```

The first start creates `.venv` and installs `requirements.txt` from PyPI, so **initial installation needs internet access**. Subsequent starts use installed dependencies and work offline. No Node/npm is required to run the app.

1. Grant **System Settings → Privacy & Security → Accessibility** to the terminal or app launching the server, and Python if macOS lists it separately. The server checks permission and exits with instructions if it is missing. Restart the command after granting permission. Never use `sudo`.
2. Keep the terminal running. It prints the Mac's LAN URL and a six-digit pairing code.
3. Open that exact URL in Safari on the iPhone, e.g. `https://mac-name.local:8765`. If the name does not resolve, use the printed IP fallback. The phone needs the certificate setup above first; export it with `./start.sh --export-profile /path/to/Recline-iPhone-HTTPS.mobileconfig`.
4. Enter the current code. Codes expire after **two minutes** and are replaced automatically. A successful pairing consumes the code and prints a new one.
5. Focus a field on the Mac. Tap **Keyboard** on the phone and type. Input appears on the Mac without a send button.

Stop the server with **Ctrl-C**. This disconnects the phone and releases synthetic input state. Restarting keeps the remembered pairing token, so the same phone can reconnect without a new code. Use **Forget pairing** on the phone to revoke it.

Address detection first checks the default route, then falls back to active physical interfaces if route lookup fails or a VPN has no usable address. If multiple private interfaces are active, or detection fails, choose the Wi-Fi IPv4 address from System Settings → Wi-Fi → Details → TCP/IP:

```sh
./start.sh --host 192.168.1.25
```

The server binds only that interface, on port 8765 by default. `--port 9000` changes the port. It refuses public, wildcard, multicast, and non-IPv4 bind addresses. The phone address uses this Mac's Bonjour name, such as `mac-name.local`, and the current IP remains accepted as a fallback. A loopback address is supported for local testing but is not reachable from an iPhone. If the Wi-Fi IP changes while the Terminal server is running, stop it with **Ctrl-C** and start it again. If prompted by macOS Firewall, allow incoming connections for Python on your trusted network. Guest Wi-Fi/client isolation can prevent devices communicating.

To preview without controlling the Mac or needing Accessibility:

```sh
./start.sh --dry-run --http --host 127.0.0.1
```

This mode records up to 2,048 mock calls in process memory only, and never prints input payloads. For an HTTPS preview on the phone without native input, use `--dry-run --host YOUR_MAC_WIFI_IP` and install its certificate profile. `--http` is permitted only with mock input (`--dry-run`), never for real Mac control.

For a fully offline initial install, obtain wheels for your Mac/Python version on another machine, copy them into a local wheelhouse, then run:

```sh
PIP_NO_INDEX=1 PIP_FIND_LINKS=/path/to/wheelhouse ./start.sh
```

## Use

| Control | Action |
| --- | --- |
| One-finger drag | Relative cursor movement; vertical and horizontal scrolling when 1-finger scroll is enabled |
| One-finger tap | Left click |
| Double / triple tap | Native double / triple click for word / paragraph selection |
| 1-finger scroll switch beside Settings | Toggle one-finger vertical and horizontal scrolling with momentum; the choice is saved on the phone |
| Hold Left click + one finger on trackpad | Drag to select text or move an object, including when 1-finger scroll is enabled; release Left click to finish |
| Two-finger tap | Right click |
| Two-finger vertical drag | Continuous pixel scrolling with momentum |
| Spread / pinch two fingers | Native content zoom in Preview and browsers that support trackpad magnification |
| Two-finger swipe right / left (Automatic, the default) | Scroll over a horizontal scroll area; otherwise Back / Forward in the active compatible app |
| Two-finger swipe right / left (Pages override) | Always Back / Forward in the active compatible app |
| Two-finger horizontal drag (Scroll mode) | Horizontal scrolling with momentum |
| Three-finger swipe up / down | Mission Control / App Exposé |
| Three-finger swipe left / right | Next / previous desktop Space or full-screen app |
| Two-finger flick, then lift | Momentum glide; touch the trackpad again to stop |
| Left / Right click | Dedicated mouse buttons |
| Keyboard | Show/hide the real Safari textarea and native iOS keyboard |
| Quick search | Send ⌘L, clear typing context, and open the phone keyboard |
| Shortcut strip | Swipe sideways for Return, Backspace, Escape, Tab, arrows, ⌘L/T/W/C/V/Z |
| ↺ beside the typing field | Clear the phone's typing context after changing Mac focus directly |
| Settings | Cursor sensitivity; two-finger horizontal Automatic/Pages/Scroll mode; disconnect and forget pairing |

A tap must finish within 280 ms with no more than 6 CSS pixels of movement per finger. Cursor and scroll deltas are sent as soon as the touch sample arrives. Scroll events retain fractional pixel deltas and have explicit began/changed/ended phases. Two-finger movement is sampled after both fingers update, to reduce jitter. One, two and three fingers are supported. Holding Left click while moving one finger on the trackpad supports text selection and dragging objects. Four-finger gestures remain outside this MVP. Scroll direction follows finger movement; individual Mac apps may interpret horizontal scrolling differently.

The trackpad resizes using `visualViewport` when the software keyboard opens. Safe-area padding and 44px button targets accommodate one-handed use. Pinch/scroll/selection are suppressed inside the trackpad. The shortcut strip itself can scroll horizontally.

## Live typing and its boundaries

The textarea keeps a temporary suffix of up to 96 graphemes / 256 UTF-16 units. `input` compares its old and new values, then immediately sends an atomic suffix edit: a number of Backspaces followed by Unicode text. Autocorrection can replace a previous word by deleting and retyping the changed suffix. Long dictation/paste is split into small ordered messages. There is no submit action. Return and Tab are native key events.

`beforeinput` handles empty-buffer Backspace and Return, with an invisible local anchor for iOS deletion events; the anchor is never sent to the Mac. Composition is sent once when committed, not for every unfinished IME update. `Intl.Segmenter` provides grapheme-aware differences; older browsers fall back to code points, with less reliable complex emoji deletion.

**Edit only at the end of the phone buffer.** Moving its caret or selecting earlier text clears the context. Remote clicks, arrows, Return/Tab/Escape, shortcuts, reconnecting, and backgrounding reset context. The dedicated Backspace button updates the local suffix when one exists, and sends an ordinary Backspace otherwise. Existing text on the Mac is never read back or saved by the server.

If you change the Mac's focus/caret using its physical mouse or keyboard, tap **↺** before continuing. The app cannot observe external focus changes. It also cannot reconcile edits independently made by a target app, so disable that app's own autocorrection if it conflicts with iPhone predictions. Backspace grapheme behavior and Unicode event handling vary by target application; some games, terminals, secure fields, and apps that ignore Quartz Unicode events may behave differently. iOS autocorrection, prediction, and dictation remain browser/OS dependent; they need physical-device verification.

When Safari goes into the background, Recline pauses input and leaves the connection open. Returning to the tab resumes the same connection if it is still open, or reconnects with the pairing token. Either path starts with a fresh typing buffer and clears pending gestures. Input that failed during a connection loss must be typed again. The pairing token is stored in `localStorage` (or memory if storage is unavailable) and remains valid until pairing is forgotten. Sensitivity and scroll preferences are saved in `localStorage`.

## Network and security

**HTTPS and secure WebSockets are the default.** They require the iPhone certificate setup above. Never port-forward or expose this server to the internet. The private-interface check is not a firewall; other devices on the local network can still reach the server. Plain HTTP is available only for explicit mock-input CLI previews.

- Input requires a one-use, two-minute pairing code and a cryptographically random 256-bit session token. The server stores only a token hash, including across restarts, in an owner-only file under Application Support. Pairing a replacement phone while disconnected invalidates the prior token; a connected controller blocks replacement pairing. Forget pairing on the phone deletes the saved hash.
- One authenticated socket owns input at a time. Additional sockets cannot take over or release its state. Unauthenticated sockets have a five-second authentication deadline; concurrent upgrades are capped at eight and upgrade attempts are throttled.
- Exact Host and same-origin checks reject DNS-rebinding/cross-site browser requests. The selected IP and this Mac's `.local` name are accepted on the configured port; `localhost`, other Bonjour names, and reverse proxies are not. Origin checks complement authentication; non-browser clients can spoof headers and still need the pairing secret.
- Failed auth is limited to five attempts per source address and 20 globally per rolling minute, with bounded bookkeeping.
- Payloads are limited to 4 KiB. Schemas, allowed keys/shortcuts/buttons, Unicode/control characters, finite numbers and numeric ranges are checked before dispatch. Arbitrary commands and client-specified OS keycodes are not supported.
- A connection gets a new random epoch and strictly increasing sequence numbers. Duplicate/out-of-order, over-two-second-old, and implausibly future events close the connection before dispatch. No event from an old connection is accepted on a new one.
- Input uses a 150-message/second limit (burst 200) plus a work budget of 300 operations/second (burst 500). Deletion is capped at 128 graphemes per edit, insertion at 512 UTF-16 units. The phone stops on congestion or unacknowledged input instead of building a delayed queue.
- The foreground phone sends a heartbeat every 100 ms so iPhone Wi-Fi stays awake between commands. The Mac releases held input when the page pauses or after five seconds of silence, then closes the connection at the configured timeout. Disconnect and shutdown also release input owned by Recline.
- No typed text or session tokens are logged, persisted to disk, put in URLs, or sent to external services. aiohttp access logs are disabled. Pairing codes are intentionally displayed in the Mac app/QR window, or in the terminal when running from source. There are no third-party frontend assets or service workers.

For an externally provisioned certificate instead of the generated local identity:

```sh
./start.sh --host 192.168.1.25 --tls-cert /path/to/cert.pem --tls-key /path/to/key.pem
```

Use a certificate trusted by the iPhone and valid for the selected IP and, if you use it, this Mac's `.local` name. The frontend chooses `wss://` automatically. Custom-certificate provisioning/renewal remains your responsibility; automatic local renewal applies only to Recline-generated identities. Do not bypass browser certificate warnings. This app does not trust forwarded headers; connect directly to the selected interface.

## Tests

All normal tests use a mock input controller or fake Quartz. **They never move your physical cursor or type into an app.** From this directory:

```sh
.venv/bin/python -m unittest discover -s tests -v
node --test tests/client.test.mjs
```

Node 20.19+ or 22.7+ is needed only for JavaScript tests, with no npm install. Python integration tests open ephemeral loopback ports. If a development sandbox blocks local socket binding, grant local-network testing access or run outside that sandbox.

An additional, optional macOS check constructs real Quartz events but replaces `_post` with an in-memory capture; **it never calls `CGEventPost` or requests Accessibility permission**:

```sh
.venv/bin/python -m unittest discover -s tests -p 'check_native_bindings.py' -v
```

After upgrading an existing source environment, run `.venv/bin/python -m pip install -r requirements.txt` (or let `start.sh` update it) to install the certificate-generation dependency.

Keyboard construction checks require Accessibility to have already been granted; otherwise they skip. In this development environment, calling Quartz keyboard construction without that permission crashed the Python process, so the application checks permission before constructing native events. See [VALIDATION.md](VALIDATION.md) for the exact checks completed and the remaining hardware validation.

Automated coverage includes token/code expiry, remembered pairing across restart, authentication limits, Host/Origin checks, one-controller ownership, strict validation, payload/work limits, duplicate/stale-event rejection, heartbeat, disconnect cleanup, reconnect epochs, native event construction/release paths, UTF-16 handling, grapheme differences, composition event order, autocorrection, empty-buffer deletion, context resets, gesture thresholds, batching, and congestion.

### Manual acceptance checks — requires a physical Mac and iPhone

These require deliberate live input initiated by you. They are **not claimed as passed** by automated tests or desktop browser emulation. Use a disposable TextEdit document and browser tab.

1. Start normally and confirm missing Accessibility permission produces instructions. Grant it, restart, and pair from iPhone Safari using the printed LAN URL/code. Try an incorrect and expired code too.
2. Check one-finger cursor movement, jitter/latency, sensitivity, left/right buttons, small-motion taps, two-finger taps, and vertical/horizontal scrolling. Confirm gestures do not zoom or scroll Safari's page.
3. Focus TextEdit, activate Keyboard, type capitals/spaces/punctuation, backspace through an empty phone buffer into existing Mac text, press Return/Tab/Escape, and try accents, flags, combining marks, emoji sequences, and a non-Latin IME. Check that committed text appears exactly once.
4. Try iOS predictive replacement, correcting an earlier word, and dictating a paragraph. Check actual Backspace behavior in each target Mac app. Repeat with Mac-side autocorrection disabled if it interferes.
5. Open a disposable browser window; verify Quick search, ⌘L/T/W/C/V/Z, all arrows, and that later typing has no stuck modifiers. ⌘C/⌘V operate on the Mac's existing clipboard, without synchronizing it to the phone.
6. Rotate the phone and open/close its keyboard. Confirm the trackpad, buttons, and horizontally scrollable shortcuts remain reachable; check safe areas on your device.
7. Type, disable/re-enable Wi-Fi, lock/unlock the phone, background/return to Safari, and restart the server. Old text must never reappear automatically. New typing starts at a fresh buffer. After changing Mac focus directly, use ↺.
8. Try a second controller while connected. It must be refused. Test an unpaired client and confirm it cannot generate input. Ctrl-C should stop the server cleanly.

## Build the macOS app from source

Use Python 3.11 or later for the build environment, as required by Pillow 13.

If you already run the app from source using `.venv`, install the build dependencies into that environment before building:

```sh
.venv/bin/python -m pip install -r requirements-build.txt
./build_app.sh
```

On an Apple Silicon Mac, create a build environment and install the build-only tools:

```sh
python3 -m venv /tmp/recline-build-env
/tmp/recline-build-env/bin/pip install -r requirements-build.txt
PYTHON=/tmp/recline-build-env/bin/python ./build_app.sh
```

The script creates `../Recline.app` by default; set `RECLINE_DIST_DIR` to choose another output folder. It uses temporary build/cache directories and includes the local `static/` page. Build dependencies are downloaded from PyPI; the resulting app runs offline. `requirements.txt` remains the runtime-only dependency list. Build on each target architecture to produce a corresponding native bundle.

A safe packaged smoke check serves the included resources with mock input, then verifies shutdown:

```sh
../Recline.app/Contents/MacOS/Recline --smoke-test
```

For a native HTTPS UI preview with mock input only, launch the executable with `--dry-run --host 127.0.0.1 --port 8768`. A loopback preview QR is for local testing and cannot be reached by a phone. Never use dry-run for actual Mac control.

## Files

```text
menubar.py                Native status menu, QR window and first-use setup
app_runtime.py            In-process HTTPS lifecycle and pairing snapshots
tls_identity.py           Persistent local CA, certificate renewal and public-only export
Recline.spec              Standalone macOS bundle recipe
build_app.sh              Build script with disposable work/cache folders
requirements-build.txt    Runtime dependencies plus build-only PyInstaller
assets/                   Source icon and macOS app icon
server.py                 HTTP, pairing, WebSocket lifecycle and validated dispatch
controller.py             macOS input plus bounded mock controller
static/index.html         Mobile interface and real native-keyboard textarea
static/style.css          Responsive layout, safe areas, touch targets
static/app.js             Connection, gestures, input/composition handlers
static/text-sync.js       Pure grapheme/suffix helpers
static/scroll-physics.js  Release velocity and frame-independent momentum math
tests/test_*.py           Safe Python unit and loopback integration tests
tests/client.test.mjs     Safe JS helper and actual-handler tests
tests/check_native_bindings.py  Optional non-posting Quartz check
requirements.txt          Runtime dependencies only
package.json              ES module/test metadata; no JS dependencies
start.sh                  First-install bootstrap and offline subsequent starts
```

API references used during implementation: [aiohttp server WebSocket API](https://docs.aiohttp.org/en/stable/web_reference.html#websocketresponse), [Apple Quartz event APIs](https://developer.apple.com/documentation/coregraphics/quartz-event-services), [PyObjC ApplicationServices notes](https://pyobjc.readthedocs.io/en/latest/apinotes/ApplicationServices.html), [W3C input/composition events](https://www.w3.org/TR/input-events-2/).

## Momentum scrolling update

Scrolling continues after a flick. Recline estimates release speed from the last 40 ms of movement when enough samples are available. Faster swipes get a progressively stronger glide, capped at 12 CSS pixels/ms, with exponential deceleration (260 ms time constant, up to two seconds). Release speed fades during a pause and reaches zero after 80 ms. Lift all fingers to begin the glide. A new trackpad touch, typing, shortcuts, backgrounding, disconnecting, congestion or a stalled animation frame stops it immediately.

The client computes each animation frame's displacement analytically, so the decay is consistent at 60/120 Hz. The Mac receives continuous pixel scrolls with normal began/changed/ended phases, followed by separate momentum begin/continue/end events. This follows [Apple's scroll and momentum event model](https://developer.apple.com/library/archive/documentation/Cocoa/Conceptual/EventOverview/HandlingTouchEvents/HandlingTouchEvents.html). The decay is an approximation of a trackpad feel, not a copy of Apple's private acceleration curves. Pinch-to-zoom was removed in that release; version 1.2 restores it using native magnification events.

To apply: stop the running server with Ctrl-C in Terminal, run `./start.sh` again, reload the remote page in iPhone Safari, and pair with the new terminal code. Both Python and the browser must reload. No dependency reinstall is needed.

Manual checks: flick slowly/quickly, lift both fingers, check the glide fades, touch again to stop, pause before lifting to avoid a glide, reverse direction before lifting, and interrupt a glide by backgrounding Safari or disconnecting Wi-Fi. Physical iPhone smoothness remains a manual check.

## Three-finger swipes and page navigation

Three fingers: up opens Mission Control, down opens App Exposé, left moves to the next Space/full-screen app, and right moves to the previous one. Each swipe fires once after 40 CSS pixels within 1.6 seconds; each finger must move at least 12 pixels in the same direction. All three fingers must move in the same direction; small, diagonal, cancelled and four-finger movements do not trigger an action. Lift all fingers before the next swipe.

Two fingers: **Automatic** is the default horizontal mode. The Mac uses its existing Accessibility permission to hit-test the pointer and check the hovered element and its ancestors for a horizontal scrollbar. Over a horizontal scroll area, the gesture scrolls with momentum. Elsewhere, swipe right for Back or left for Forward, at least 48 CSS pixels within 1.2 seconds. The decision is locked until the gesture and its momentum finish; reaching a scroll edge never switches to navigation. Vertical gestures always scroll and lock out horizontal drift.

Target detection reads only accessibility roles, scrollbar presence/enabled state, orientation and parents, with a short timeout and bounded traversal. It does not read page text, URLs or typed values. Unavailable/incomplete accessibility trees fall back to scrolling. Custom views that do not expose their scrollbars can be misclassified; **Settings → Two-finger horizontal swipe → Scroll** forces scrolling, while **Pages** forces Back/Forward. The new Automatic default replaces the previous release's saved Pages/Scroll choice; choices made in this release are saved on the phone. Changing modes stops the current gesture/glide. One-finger scroll always scrolls in both axes and does not use this automatic navigation decision.

Automatic routing requires protocol 5: quit and reopen the rebuilt Mac app, then reload the phone page. With an older server, Automatic falls back to scrolling and asks you to update. Native app and browser behavior, including overlay/hidden scrollbars and custom web overflow regions, still needs a physical Mac/iPhone acceptance check.

The controller sends standard keyboard shortcuts with modifiers released after every action: Control-Up/Down for [Mission Control/App Exposé](https://support.apple.com/guide/mac-help/view-open-windows-spaces-mission-control-mh35798/mac), Control-Right/Left for [Spaces](https://support.apple.com/guide/mac-help/work-in-multiple-spaces-mh14112/mac), and Command-[/] for Back/Forward in compatible browsers and [Finder](https://support.apple.com/en-lb/102650). Document navigation depends on the target app supporting these shortcuts; this is not an interactive native page-swipe animation. The remote does not import your Mac's Trackpad gesture settings. If you have disabled or reassigned the system shortcuts, enable the standard bindings under **System Settings → Keyboard → Keyboard Shortcuts → Mission Control**. It never changes those settings for you.

Restart the Python server, reload iPhone Safari and re-pair to apply the update. Test all swipe directions on your Mac, including with the phone keyboard visible, then test Pages and Scroll modes. Also verify short/diagonal gestures, lifting fingers at different times, and reversing direction. Automated tests use fake native input; actual Mission Control, Spaces animations and app history navigation require manual verification.

## Landscape trackpad layout

Turn your iPhone sideways for a wide trackpad on the **right** and a compact control panel on the **left**. Landscape uses the available screen width instead of the portrait column's width limit. Click buttons, keyboard/search, scrollable shortcuts and Settings stay in the control panel. Portrait keeps the original stacked layout.

When the native keyboard reduces the available height, the typing field moves to the top of the control panel, the panel can scroll, and the trackpad stays visible beside it. Left/right safe-area padding keeps controls away from the notch and rounded corners. If the phone will not rotate, turn off Portrait Orientation Lock in iPhone Control Center. Reload Safari after this update; the Python server does not need restarting for these frontend-only changes.

## 25 November repair: faster momentum and iPhone swipe handling

That release raised momentum gain to 1.2× with a 3.6 CSS pixels/ms cap and a 260 ms exponential decay. The current tuning adds a speed-dependent boost above that baseline.

Touch-capable browsers use non-passive `touchstart`/`touchmove`/`touchend` listeners on the trackpad and update the full touch batch before classifying gestures. Matching touch PointerEvents are ignored to avoid duplicate input; mouse/pen retain PointerEvents. Three-finger movement is less strict, and starting a third touch dismisses the phone keyboard and resets unfinished composition. These changes address weaknesses in the earlier pointer-only implementation; they are not proof that physical iPhone swipes now work.

**Restart the Mac server, reload Safari, and pair again.** The current server advertises protocol 3. If an older process is still running, the page explicitly asks for a restart instead of sending unsupported swipe commands.

The trackpad now shows diagnostic feedback without logging any typed text:

- **Two fingers detected**: the page has only two contacts; all three must start inside the trackpad.
- **Three fingers detected**: the browser delivered three contacts. Swipe them together beyond the new threshold.
- **Sending**: a command was sent, but not yet acknowledged.
- **Mac accepted**: the controller returned from posting the shortcut and acknowledged it. This does **not** establish that macOS opened Mission Control or changed a Space.
- **iOS cancelled the touch**: the browser cancelled input; the app discards the gesture instead of replaying it.

Mission Control, App windows, previous Space and next Space also have buttons at the start of the shortcut strip. They send the same fixed commands and serve as a fallback for touch recognition, not as a way to bypass disabled system shortcuts. If buttons work but swipes do not, detection on the phone is the likely failing stage. If the Mac accepts a button command but nothing opens, test Control-Up/Down/Left/Right on the Mac itself and inspect Keyboard → Keyboard Shortcuts → Mission Control.

The exact cause of the reported silent failure was not reproduced on a physical phone. Read-only inspection on the development Mac found Space-switch shortcuts enabled and no saved Mission Control/App Exposé overrides; no preferences were changed. [iOS reserves three-finger text-editing gestures](https://support.apple.com/guide/iphone/adjust-how-iphone-responds-to-your-touch-iph77bcdd132/ios), and [browsers may cancel pointer streams](https://www.w3.org/TR/pointerevents/#the-pointercancel-event). An ordinary webpage cannot guarantee receipt of every system gesture. The new touch path and thresholds are tested with simulated event sequences, while real iPhone recognition and actual macOS window switching remain manual checks.

## Native Control–Arrow correction

The phone reporting **Mac accepted** while physical Control-Up/Down works narrows this failure to native event injection, rather than missing shortcut bindings. The old controller called `CGEventSetFlags` with only the requested Control modifier, replacing the extra flags carried by real arrow keys. A [first-hand reproduction of the same Ctrl-Arrow failure](https://github.com/AprilNEA/OpenLogi/issues/1653) found that explicit Control key edges, arrow Fn/numeric-pad flags, and a HID-system-state source were needed for working Space shortcuts.

The controller now adds `kCGEventFlagMaskSecondaryFn | kCGEventFlagMaskNumericPad` to arrow key-down/up events and uses a separate `kCGEventSourceStateHIDSystemState` source for Mission Control, App Exposé and Spaces. Control-down/up still surround the arrow, with final flags cleared. Text insertion and app shortcuts retain the private source. Cleanup records each held key's source so a failed key release can be retried through that same source. [Apple's event source documentation](https://developer.apple.com/documentation/coregraphics/cgeventsourcestateid) describes these state tables.

Restart the Mac server, reload Safari, re-pair, then try a window-control button or swipe. The correction matches the reported native-event failure, but actual Mission Control/Spaces execution has not been verified live by the agent. The optional real-binding test constructs/captures events without posting them and skips when Accessibility is unavailable.

## Click-and-hold selection and multi-tap

Place the Mac pointer over the text. Keep one finger pressed on **Left click** and move another finger across the trackpad to extend the selection. The button turns green while held. Release the button to finish. The button finger is separate from the trackpad finger; it does not turn the movement into a two-finger scroll. Lifting either finger first does not generate an extra tap or deselect the text. Touch cancellation, lost pointer capture, backgrounding/disconnection, or starting keyboard input ends the held state; server cleanup releases any remaining synthetic button. Multi-finger swipes/scrolling are suppressed for the duration of a button drag.

Tap the trackpad twice quickly to select a word, or three times quickly to select a paragraph, while the Mac pointer is over the target text. Successive left taps within 400 ms are sent as click states 1, 2 and 3, not as repeated single clicks. Cursor movement, another input action, right-click or a longer pause resets the sequence. [Mac apps typically select words/paragraphs this way](https://support.apple.com/guide/mac-help/select-items-mchlp1378/mac); an app may choose different triple-click behavior, such as selecting a line. The selected text stays on the Mac.

The original MVP could not do this: its button sent an immediate down/up pair, cursor motion was always a normal mouse-move event, and every click state was 1. The updated controller supports held button edges, emits `LeftMouseDragged` while held, and includes the click count on both click edges. Counts and button states are validated before dispatch. The new controls require protocol 3: **restart the Python server, reload Safari and pair again** before trying them. Physical iPhone/Mac text selection remains a manual acceptance check; automated checks use mock input or capture unposted Quartz events.


## Logo assets (version 1.1.1)

The app icon uses an original seated-person/chair vector inspired by the supplied reference. `assets/Recline.svg` is the editable source; `Recline.png` is the 1024 px preview and `Recline.icns` supplies the macOS icon sizes. The menu bar uses the simplified `assets/StatusIcon.svg` rendered as transparent 18×18 and 36×36 PNG templates. AppKit displays these at 18 points and chooses the appropriate display representation; macOS supplies the light/dark menu-bar tint. The phone header uses the same silhouette in its existing accent colour.

To regenerate the committed assets, install `requirements-build.txt` and run `python assets/build_icons.py` on macOS. Quartz renders the SVG paths and Pillow writes ICNS; Pillow is a build-only dependency excluded from the app. Normal `build_app.sh` builds use the committed assets. After building, `Recline.app/Contents/MacOS/Recline --check-icon` validates both bundled template representations without starting a server or requiring Accessibility.

Quit the old version before replacing the app. Reopen Recline to load the new menu icon, and reload the phone page for the new header logo. The bundle identifier and certificate storage location are unchanged.


## Pinch-to-zoom (version 1.2.0)

Make Preview or the browser active and position the Mac pointer over the image, PDF or webpage. On the phone trackpad, **spread two fingers to zoom in; pinch them together to zoom out**. Lift both fingers before changing to a scroll or page-navigation gesture. Existing Accessibility permission is sufficient; you do not need to enable macOS whole-screen Accessibility Zoom. The phone page itself stays at its normal scale.

The frontend compares finger separation with centroid movement on each touch sample. Once enough movement identifies a pinch or pan, that mode stays locked until both fingers lift. This avoids pinch-triggered page navigation and zoom caused by ordinary scroll drift. A pinch has no momentum tail and produces no mouse click. Per-frame zoom deltas are bounded, with no delayed backlog. Typing, another control, a third finger, cancellation, backgrounding and disconnect end the magnification sequence. Old servers show an update message instead of receiving an unsupported command.

The Mac receives a real AppKit magnify gesture (begin/change/end/cancel) anchored at the cursor position where the pinch began, without keyboard shortcuts or Control-scroll. Native construction uses isolated Core Graphics gesture fields described in [WebKit's test SPI](https://github.com/WebKit/WebKit/blob/main/Tools/TestRunnerShared/spi/CoreGraphicsTestSPI.h). These fields are not a documented public Quartz gesture-construction API and may change with macOS. AppKit's [magnification property](https://developer.apple.com/documentation/appkit/nsevent/magnification) defines the fractional change. The optional non-posting test checks that the constructed CGEvents round-trip to `NSEventTypeMagnify`, correct magnification amounts and native phases. It does not establish live app behavior.

Preview, Safari and other browsers with native trackpad magnification are the intended targets. Actual response depends on the app, the content under the pointer and zoom limits. Physical iPhone input and live zoom in Preview/Safari/Chrome/Firefox still require acceptance checks; they are not certified by mocked tests. The app cannot infer whether a target app acted on an accepted event.

To update, quit Recline, replace the app with version 1.2, reopen it and scan the current QR in a fresh/reloaded Safari tab. The server now advertises protocol 4. The app's saved certificate identity is retained. Both the server and the phone page must reload.

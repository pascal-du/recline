# Recline 1.3.0

iPhone trackpad and keyboard for a Mac on the same Wi-Fi. A menu-bar app serves the phone page over HTTPS. No iPhone app, account, or cloud.

## Install

1. Unzip `Recline-macOS-arm64.zip`, move **Recline.app** to **Applications**, and open it. Apple Silicon only.
2. Allow **Recline** in **System Settings → Privacy & Security → Accessibility**.
3. Allow incoming connections if macOS Firewall asks.
4. Choose **Set up HTTPS on iPhone…**, save the certificate profile, and AirDrop it to the phone.
5. On the iPhone, install the profile, then enable full trust in **Settings → General → About → Certificate Trust Settings**. [Apple’s instructions](https://support.apple.com/en-us/102390).
6. Scan the current QR. Safari opens the Mac’s `.local` address and pairs. Do not bypass a certificate warning.

The QR uses this Mac’s Bonjour name, such as `mac-name.local`, so a Home Screen icon keeps working if the Wi-Fi IP changes. The current IP still works as a fallback. After the first pair, the phone remembers the Mac, including after Recline is quit or restarted. Use **Disconnect & forget pairing** on the phone to revoke that trust.

To add a Home Screen icon: open the QR link in Safari, tap **Share → Add to Home Screen**, then pair once from the icon. Safari and the Home Screen app keep separate saved pairings.

Quit with **Quit Recline** in the menu. Pairing codes expire after two minutes. Only one phone controls the Mac at a time.

This build is ad-hoc signed, not notarized. If macOS blocks it, use **Open Anyway** only if you trust the source.

## Use

| Gesture or control | Result |
| --- | --- |
| One finger | Move the cursor; tap to click; double/triple tap to select |
| Hold Left click + drag | Select text or drag |
| Two fingers | Scroll with momentum; tap to right-click; spread/pinch to zoom |
| Two-finger swipe left/right | Automatic: scroll over a horizontal area, otherwise Back/Forward |
| Three fingers | Up Mission Control, down App Exposé, left/right Spaces |
| Keyboard / Quick search | Type live, or send ⌘L and open the phone keyboard |

Rotate the phone for a wide landscape trackpad. Settings cover sensitivity, two-finger horizontal mode, and forgetting the pairing.

Type only at the end of the phone buffer. After changing focus on the Mac with its own mouse or keyboard, tap **↺**.

## Safety

Use Recline only on a trusted private network. Never port-forward it. The certificate private key stays on the Mac; transfer only the public profile. Remove that profile when you stop using Recline.

The Mac stores a pairing-token hash in `~/Library/Application Support/Recline/`. HTTPS identity lives in the `HTTPS` folder there and is reused across app updates.

## Source, tests, and build

```sh
./start.sh
./start.sh --dry-run --http --host 127.0.0.1
```

Python 3.10+ is required. The first start installs dependencies. `--dry-run` never controls the Mac. `--http` is allowed only with `--dry-run`.

```sh
.venv/bin/python -m unittest discover -s tests -v
node --test tests/client.test.mjs
```

Tests use mock input and never move the real cursor.

```sh
.venv/bin/python -m pip install -r requirements-build.txt
./build_app.sh
../Recline.app/Contents/MacOS/Recline --smoke-test
```

## Version history

**1.3.0** — Remembers pairing across reloads and Mac restarts. Serves a stable `.local` address and rebinds if the Wi-Fi IP changes. Sends touch input immediately and keeps iPhone Wi-Fi awake with a faster heartbeat.

**1.2.0** — Pinch to zoom with native magnification.

**1.1.1** — App, menu-bar, and phone logos.

**1.1.0** — HTTPS/WSS and the iPhone certificate setup.

Earlier releases added momentum scrolling, three-finger window controls, landscape layout, click-and-hold selection, and multi-tap.

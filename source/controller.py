"""Native input only. Importing this module never posts an event."""
from __future__ import annotations

import sys
import time
from collections import deque

from scroll_target import horizontal_scrollable


KEY_CODES = {
    "enter": 36, "tab": 48, "backspace": 51, "escape": 53,
    "left": 123, "right": 124, "down": 125, "up": 126,
}
SHORTCUT_CODES = {"l": 37, "t": 17, "w": 13, "c": 8, "v": 9, "z": 6}
GESTURE_CODES = {
    "mission_control": (126, "control"), "app_expose": (125, "control"),
    "next_space": (124, "control"), "previous_space": (123, "control"),
    "back": (33, "command"), "forward": (30, "command"),
}
ACCESSIBILITY_HELP = (
    "Accessibility permission is required. Open System Settings → Privacy & "
    "Security → Accessibility, enable the terminal/app launching this server "
    "(and Python if listed), then restart ./start.sh. Do not use sudo."
)


class MockInputController:
    """Bounded in-memory recorder for tests and --dry-run; never touches macOS."""

    def __init__(self):
        self.calls = deque(maxlen=2048)

    def move(self, dx, dy):
        self.calls.append(("move", dx, dy))

    def click(self, button, count=1):
        self.calls.append(("click", button) if count == 1 else ("click", button, count))

    def mouse_button(self, button, down, count=1):
        self.calls.append(("button", button, down, count))

    def scroll(self, dx, dy, phase=None):
        self.calls.append(("scroll", dx, dy) if phase is None else ("scroll", dx, dy, phase))

    def pan(self, dx, dy, phase):
        self.calls.append(("pan", dx, dy, phase))

    def insert_text(self, text):
        self.calls.append(("text", text))

    def key(self, name):
        self.calls.append(("key", name))

    def shortcut(self, name):
        self.calls.append(("shortcut", name))

    def gesture(self, action):
        self.calls.append(("gesture", action))

    def magnify(self, delta, phase):
        self.calls.append(("magnify", delta, phase))

    def release_all(self):
        self.calls.append(("release_all",))


class MacInputController:
    def __init__(self):
        if sys.platform != "darwin":
            raise RuntimeError("Native input requires macOS. Use --dry-run elsewhere.")
        try:
            import Quartz
            import ApplicationServices
            from ApplicationServices import AXIsProcessTrusted
        except ImportError as exc:
            raise RuntimeError("Install requirements first: ./start.sh") from exc
        if not AXIsProcessTrusted():
            raise RuntimeError(ACCESSIBILITY_HELP)
        self.q = Quartz
        self.ax = ApplicationServices
        # Private state prevents physical modifier keys contaminating synthetic text.
        self.source = self._created(Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate))
        # Dock's global Control-Arrow hotkeys need the system keyboard state.
        # Keep ordinary text on the independent source above.
        self.system_source = self._created(Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState))
        self.held_keys = set()
        self.held_key_sources = {}
        self.held_buttons = set()
        self.button_counts = {}
        self.scrolling = False
        self.magnifying = False

    @staticmethod
    def _created(event):
        if event is None:
            raise RuntimeError("macOS could not create an input event")
        return event

    def _post(self, event):
        self._created(event)
        self.q.CGEventPost(self.q.kCGHIDEventTap, event)

    def _position(self):
        return self.q.CGEventGetLocation(self._created(self.q.CGEventCreate(None)))

    def move(self, dx, dy):
        q = self.q
        x, y = self._position()
        # CGEvent mouse coordinates span all displays, including negative origins.
        button = "left" if "left" in self.held_buttons else "right" if "right" in self.held_buttons else None
        kind = q.kCGEventLeftMouseDragged if button == "left" else q.kCGEventRightMouseDragged if button == "right" else q.kCGEventMouseMoved
        event = self._created(q.CGEventCreateMouseEvent(
            self.source, kind, (x + dx, y + dy), q.kCGMouseButtonRight if button == "right" else q.kCGMouseButtonLeft
        ))
        q.CGEventSetFlags(event, 0)
        q.CGEventSetIntegerValueField(event, q.kCGMouseEventDeltaX, round(dx))
        q.CGEventSetIntegerValueField(event, q.kCGMouseEventDeltaY, round(dy))
        if button:
            q.CGEventSetIntegerValueField(event, q.kCGMouseEventClickState, self.button_counts.get(button, 1))
            q.CGEventSetDoubleValueField(event, q.kCGMouseEventPressure, 1.0)
        self._post(event)

    def _mouse(self, button, down, count=1):
        q = self.q
        right = button == "right"
        kind = (q.kCGEventRightMouseDown if down else q.kCGEventRightMouseUp) if right else (
            q.kCGEventLeftMouseDown if down else q.kCGEventLeftMouseUp
        )
        event = self._created(q.CGEventCreateMouseEvent(
            self.source, kind, self._position(), q.kCGMouseButtonRight if right else q.kCGMouseButtonLeft
        ))
        q.CGEventSetFlags(event, 0)
        q.CGEventSetIntegerValueField(event, q.kCGMouseEventClickState, count)
        q.CGEventSetDoubleValueField(event, q.kCGMouseEventPressure, 1.0 if down else 0.0)
        self._post(event)

    def mouse_button(self, button, down, count=1):
        if button not in {"left", "right"}:
            raise ValueError("Unsupported mouse button")
        if down:
            if button in self.held_buttons:
                return
            self.held_buttons.add(button)
            self.button_counts[button] = count
            self._mouse(button, True, count)
        elif button in self.held_buttons:
            self._mouse(button, False, self.button_counts.get(button, 1))
            self.held_buttons.discard(button)
            self.button_counts.pop(button, None)

    def click(self, button, count=1):
        if button in self.held_buttons:
            return
        try:
            self.mouse_button(button, True, count)
        finally:
            self.mouse_button(button, False)

    def scroll(self, dx, dy, phase="changed"):
        q = self.q
        if phase not in {"ended", "momentum_ended"}:
            self.scrolling = True
            self.momentum = phase.startswith("momentum_")
        # Pixel units; positive values scroll the content with the fingers.
        event = self._created(q.CGEventCreateScrollWheelEvent(
            self.source, q.kCGScrollEventUnitPixel, 2, round(dy), round(dx)
        ))
        q.CGEventSetFlags(event, 0)
        q.CGEventSetIntegerValueField(event, q.kCGScrollWheelEventIsContinuous, 1)
        q.CGEventSetDoubleValueField(event, q.kCGScrollWheelEventFixedPtDeltaAxis1, dy)
        q.CGEventSetDoubleValueField(event, q.kCGScrollWheelEventFixedPtDeltaAxis2, dx)
        phases = {"began": q.kCGScrollPhaseBegan, "changed": q.kCGScrollPhaseChanged, "ended": q.kCGScrollPhaseEnded}
        momentum = {"momentum_began": q.kCGMomentumScrollPhaseBegin,
                    "momentum_changed": q.kCGMomentumScrollPhaseContinue,
                    "momentum_ended": q.kCGMomentumScrollPhaseEnd}
        q.CGEventSetIntegerValueField(event, q.kCGScrollWheelEventScrollPhase, phases.get(phase, 0))
        q.CGEventSetIntegerValueField(event, q.kCGScrollWheelEventMomentumPhase, momentum.get(phase, 0))
        self._post(event)
        self.momentum = phase.startswith("momentum_")
        self.scrolling = phase not in {"ended", "momentum_ended"}

    def _horizontal_scrollable(self):
        return horizontal_scrollable(self.ax, self._position())

    def pan(self, dx, dy, phase):
        """Route an automatic horizontal gesture once, including its momentum."""
        if phase == "began":
            if getattr(self, "scrolling", False):
                self.scroll(0, 0, "momentum_ended" if getattr(self, "momentum", False) else "ended")
            self.pan_state = {
                "mode": "pages" if self._horizontal_scrollable() is False else "scroll",
                "x": 0, "start": time.monotonic(), "sent": False, "ended": False,
            }
        state = getattr(self, "pan_state", None)
        if state is None:
            return
        if phase == "changed" and state["ended"]:
            return
        if phase.startswith("momentum_") and not state["ended"]:
            return
        if state["mode"] == "scroll":
            self.scroll(dx, dy, phase)
        elif phase in {"began", "changed"} and not state["sent"]:
            state["x"] += dx
            if abs(state["x"]) >= 48 and time.monotonic() - state["start"] <= 1.2:
                state["sent"] = True
                self.gesture("back" if state["x"] > 0 else "forward")
        if phase == "ended":
            state["ended"] = True
        elif phase == "momentum_ended":
            self.pan_state = None

    def _keyboard(self, code, down, flags=0, text=None, source=None):
        q = self.q
        event = self._created(q.CGEventCreateKeyboardEvent(self.source if source is None else source, code, down))
        if text is None and code in {123, 124, 125, 126}:
            # CGEventSetFlags replaces (rather than adds to) the factory flags.
            # Real arrows carry both bits, even without a physical Fn key press.
            flags |= q.kCGEventFlagMaskSecondaryFn | q.kCGEventFlagMaskNumericPad
        q.CGEventSetFlags(event, flags)
        if text is not None:
            # Quartz counts UTF-16 code units, not Python code points (emoji!).
            units = len(text.encode("utf-16-le")) // 2
            q.CGEventKeyboardSetUnicodeString(event, units, text)
        self._post(event)

    def magnify(self, delta, phase):
        """Emit a trackpad magnify sequence at the Mac cursor, without modifiers.

        Apple exposes magnify to AppKit but not the CGEvent field names. These
        field IDs are documented in WebKit's CoreGraphicsTestSPI.h. Keep them
        confined here and verify conversion to NSEvent in the non-posting check.
        """
        if phase not in {"began", "changed", "ended", "cancelled"}:
            raise ValueError("Unsupported magnification phase")
        active = getattr(self, "magnifying", False)
        if phase == "began":
            if active:
                self.magnify(0, "cancelled")
            if getattr(self, "scrolling", False):
                self.scroll(0, 0, "momentum_ended" if getattr(self, "momentum", False) else "ended")
            self.magnify_position = self._position()
            self.magnifying = True  # Cleanup must run even if posting fails.
        elif not active:
            if phase in {"ended", "cancelled"}:
                return
            raise ValueError("Magnification must begin before changing")
        q = self.q
        event = self._created(q.CGEventCreate(self.source))
        q.CGEventSetFlags(event, 0)
        q.CGEventSetLocation(event, self.magnify_position)
        q.CGEventSetIntegerValueField(event, 55, 29)  # CG gesture event
        q.CGEventSetIntegerValueField(event, 110, 8)  # IOHID zoom subtype
        q.CGEventSetDoubleValueField(event, 113, delta)
        q.CGEventSetIntegerValueField(event, 132, {"began": 1, "changed": 2, "ended": 4, "cancelled": 8}[phase])
        self._post(event)
        if phase in {"ended", "cancelled"}:
            self.magnifying = False

    def _press(self, code, flags=0, text=None, source=None):
        self.held_keys.add(code)
        self.held_key_sources[code] = source
        try:
            self._keyboard(code, True, flags, text, source)
        finally:
            self._keyboard(code, False, flags, text, source)
            self.held_keys.discard(code)
            self.held_key_sources.pop(code, None)

    def insert_text(self, text):
        # Small Unicode events avoid Quartz string-length limits. Never split a
        # supplementary character into two surrogate halves. Tabs/newlines are keys.
        chunk = ""
        units = 0
        for char in text:
            if char in "\n\t":
                if chunk:
                    self._press(0, text=chunk)
                self.key("enter" if char == "\n" else "tab")
                chunk, units = "", 0
                continue
            size = len(char.encode("utf-16-le")) // 2
            if units + size > 20:
                self._press(0, text=chunk)
                chunk, units = "", 0
            chunk += char
            units += size
        if chunk:
            self._press(0, text=chunk)

    def key(self, name):
        self._press(KEY_CODES[name])

    def shortcut(self, name):
        self._modified_key(SHORTCUT_CODES[name], 55, self.q.kCGEventFlagMaskCommand)

    def gesture(self, action):
        code, modifier = GESTURE_CODES[action]
        if modifier == "control":
            self._modified_key(code, 59, self.q.kCGEventFlagMaskControl, self.system_source)
        else:
            self._modified_key(code, 55, self.q.kCGEventFlagMaskCommand)

    def _modified_key(self, code, modifier, flags, source=None):
        self.held_keys.add(modifier)
        self.held_key_sources[modifier] = source
        try:
            self._keyboard(modifier, True, flags, source=source)
            self._press(code, flags, source=source)
        finally:
            self._keyboard(modifier, False, 0, source=source)
            self.held_keys.discard(modifier)
            self.held_key_sources.pop(modifier, None)

    def release_all(self):
        # Release only state owned by this controller, never the user's hardware.
        self.pan_state = None
        failed = False
        if getattr(self, "magnifying", False):
            try:
                self.magnify(0, "cancelled")
            except Exception:
                failed = True
        if getattr(self, "scrolling", False):
            try:
                self.scroll(0, 0, "momentum_ended" if getattr(self, "momentum", False) else "ended")
            except Exception:
                failed = True
        for button in tuple(self.held_buttons):
            try:
                self.mouse_button(button, False)
            except Exception:
                failed = True
        for code in tuple(self.held_keys):
            try:
                self._keyboard(code, False, 0, source=self.held_key_sources.get(code))
            except Exception:
                failed = True
            else:
                self.held_keys.discard(code)
                self.held_key_sources.pop(code, None)
        if failed:
            raise RuntimeError("macOS failed to release some input state; check Accessibility")

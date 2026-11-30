"""Optional real Quartz construction checks. _post is replaced: NO events posted."""
import unittest

from controller import MacInputController

try:
    import Quartz
    from ApplicationServices import AXIsProcessTrusted
except ImportError:
    Quartz = None


@unittest.skipIf(Quartz is None, "Install macOS PyObjC requirements for binding checks")
class NativeBindingChecks(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.controller = MacInputController.__new__(MacInputController)
        self.controller.q = Quartz
        self.controller.source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
        self.controller.system_source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        self.controller.held_keys = set()
        self.controller.held_key_sources = {}
        self.controller.held_buttons = set()
        self.controller.button_counts = {}
        self.controller._post = self.events.append  # Never calls CGEventPost.
        self.controller._position = lambda: (100, 200)

    @unittest.skipUnless(Quartz is not None and AXIsProcessTrusted(), "Existing Accessibility permission required for native keyboard construction")
    def test_unicode_round_trip_through_real_quartz(self):
        text = "A😀e\u0301👩🏽‍💻日本語" * 4
        self.controller.insert_text(text)
        recovered = []
        for event in self.events:
            if Quartz.CGEventGetType(event) == Quartz.kCGEventKeyDown:
                units, value = Quartz.CGEventKeyboardGetUnicodeString(event, 64, None, None)
                self.assertEqual(units, len(value.encode("utf-16-le")) // 2)
                recovered.append(value)
        self.assertEqual("".join(recovered), text)

    def test_mouse_and_pixel_scroll_constructors(self):
        self.controller.move(-10, 5)
        self.assertEqual(Quartz.CGEventGetLocation(self.events[-1]), (90, 205))
        self.controller.click("left")
        self.controller.click("right")
        self.controller.scroll(5, -12)
        self.assertEqual(Quartz.CGEventGetType(self.events[-1]), Quartz.kCGEventScrollWheel)
        self.assertEqual(Quartz.CGEventGetIntegerValueField(self.events[-1], Quartz.kCGScrollWheelEventIsContinuous), 1)
        self.assertEqual(Quartz.CGEventGetDoubleValueField(self.events[-1], Quartz.kCGScrollWheelEventFixedPtDeltaAxis1), -12)
        self.assertEqual(Quartz.CGEventGetIntegerValueField(self.events[-1], Quartz.kCGScrollWheelEventScrollPhase), Quartz.kCGScrollPhaseChanged)
        self.controller.scroll(0, 0, "ended")
        self.assertEqual(Quartz.CGEventGetIntegerValueField(self.events[-1], Quartz.kCGScrollWheelEventScrollPhase), Quartz.kCGScrollPhaseEnded)
        self.controller.scroll(0, 3.5, "momentum_began")
        self.assertEqual(Quartz.CGEventGetIntegerValueField(self.events[-1], Quartz.kCGScrollWheelEventScrollPhase), 0)
        self.assertEqual(Quartz.CGEventGetIntegerValueField(self.events[-1], Quartz.kCGScrollWheelEventMomentumPhase), Quartz.kCGMomentumScrollPhaseBegin)
        self.controller.release_all()
        self.assertEqual(Quartz.CGEventGetIntegerValueField(self.events[-1], Quartz.kCGScrollWheelEventMomentumPhase), Quartz.kCGMomentumScrollPhaseEnd)
        self.controller.mouse_button("left", True, 2)
        self.controller.move(5, 1)
        self.assertEqual(Quartz.CGEventGetType(self.events[-1]), Quartz.kCGEventLeftMouseDragged)
        self.assertEqual(Quartz.CGEventGetIntegerValueField(self.events[-1], Quartz.kCGMouseEventClickState), 2)
        self.controller.release_all()
        self.assertEqual(Quartz.CGEventGetType(self.events[-1]), Quartz.kCGEventLeftMouseUp)
        self.controller.click("left", 3)
        self.assertTrue(all(Quartz.CGEventGetIntegerValueField(e, Quartz.kCGMouseEventClickState) == 3 for e in self.events[-2:]))

    @unittest.skipUnless(Quartz is not None and AXIsProcessTrusted(), "Existing Accessibility permission required for native keyboard construction")
    def test_real_modifier_flags_return_to_zero(self):
        self.controller.shortcut("l")
        self.assertEqual(Quartz.CGEventGetFlags(self.events[0]), Quartz.kCGEventFlagMaskCommand)
        self.assertEqual(Quartz.CGEventGetFlags(self.events[-1]), 0)
        self.assertFalse(self.controller.held_keys)

    @unittest.skipUnless(Quartz is not None and AXIsProcessTrusted(), "Existing Accessibility permission required for native keyboard construction")
    def test_system_arrow_flags_and_source_without_posting(self):
        expected = Quartz.kCGEventFlagMaskControl | Quartz.kCGEventFlagMaskSecondaryFn | Quartz.kCGEventFlagMaskNumericPad
        for action in ("mission_control", "app_expose", "previous_space", "next_space"):
            self.events.clear()
            self.controller.gesture(action)
            self.assertEqual([Quartz.CGEventGetFlags(e) for e in self.events], [Quartz.kCGEventFlagMaskControl, expected, expected, 0])
            self.assertTrue(all(Quartz.CGEventGetIntegerValueField(e, Quartz.kCGEventSourceStateID) == Quartz.kCGEventSourceStateHIDSystemState for e in self.events))
            self.assertFalse(self.controller.held_key_sources)

    def test_accessibility_check_is_available_without_requesting_permission(self):
        self.assertIsInstance(AXIsProcessTrusted(), bool)

    def test_real_magnify_round_trip_to_appkit_without_posting(self):
        import AppKit
        for delta, phase, expected_phase in [(0, "began", AppKit.NSEventPhaseBegan), (.12, "changed", AppKit.NSEventPhaseChanged), (-.08, "changed", AppKit.NSEventPhaseChanged), (0, "ended", AppKit.NSEventPhaseEnded)]:
            self.controller.magnify(delta, phase)
            event = AppKit.NSEvent.eventWithCGEvent_(self.events[-1])
            self.assertEqual(event.type(), AppKit.NSEventTypeMagnify)
            self.assertEqual(event.phase(), expected_phase)
            self.assertAlmostEqual(event.magnification(), delta, places=6)
            self.assertEqual(Quartz.CGEventGetLocation(self.events[-1]), (100, 200))
        self.controller.magnify(0, "began")
        self.controller.release_all()
        self.assertEqual(AppKit.NSEvent.eventWithCGEvent_(self.events[-1]).phase(), AppKit.NSEventPhaseCancelled)

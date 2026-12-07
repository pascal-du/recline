"""Exercise native event construction with a fake Quartz module: no CGEventPost."""
import unittest
from unittest.mock import patch

from controller import MacInputController


class FakeQuartz:
    kCGEventFlagMaskCommand = 1 << 20
    kCGEventFlagMaskControl = 1 << 18
    kCGEventFlagMaskSecondaryFn = 1 << 23
    kCGEventFlagMaskNumericPad = 1 << 21
    def __init__(self):
        self.posted = []
        self.fail_once = None
        self.keyboard_sources = []

    def __getattr__(self, name):
        if name.startswith("kCG"):
            return name
        raise AttributeError(name)

    def CGEventCreate(self, source):
        return {}

    def CGEventGetLocation(self, event):
        return (100, 200)

    def CGEventCreateMouseEvent(self, source, kind, position, button):
        return {"kind": kind, "position": position, "button": button}

    def CGEventCreateScrollWheelEvent(self, source, units, count, y, x):
        return {"kind": "scroll", "units": units, "count": count, "x": x, "y": y}

    def CGEventCreateKeyboardEvent(self, source, code, down):
        self.keyboard_sources.append((source, code, down))
        return {"kind": "key", "code": code, "down": down}

    def CGEventSetFlags(self, event, flags):
        event["flags"] = flags

    def CGEventSetLocation(self, event, location):
        event["position"] = location

    def CGEventSetIntegerValueField(self, event, field, value):
        event[field] = value

    def CGEventSetDoubleValueField(self, event, field, value):
        event[field] = value

    def CGEventKeyboardSetUnicodeString(self, event, units, text):
        event.update(units=units, text=text)

    def CGEventPost(self, tap, event):
        self.posted.append(dict(event))
        if self.fail_once and self.fail_once(event):
            self.fail_once = None
            raise RuntimeError("Simulated post failure")


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.native = MacInputController.__new__(MacInputController)
        self.native.q = self.q = FakeQuartz()
        self.native.source = None
        self.native.system_source = object()
        self.native.held_keys = set()
        self.native.held_key_sources = {}
        self.native.held_buttons = set()
        self.native.button_counts = {}

    def test_relative_move_mouse_and_scroll(self):
        self.native.move(-5, 2)
        self.assertEqual(self.q.posted[-1]["position"], (95, 202))
        self.native.click("right")
        self.assertEqual([e["kind"] for e in self.q.posted[-2:]], ["kCGEventRightMouseDown", "kCGEventRightMouseUp"])
        self.native.scroll(3, -8)
        self.assertEqual((self.q.posted[-1]["x"], self.q.posted[-1]["y"]), (3, -8))
        self.assertFalse(self.native.held_buttons)

    def test_auto_pan_scrolls_and_locks_target_through_momentum(self):
        with patch.object(self.native, "_horizontal_scrollable", return_value=True) as probe:
            self.native.pan(10, 1, "began")
            probe.return_value = False  # A scroll edge or different hovered view.
            for phase in ["changed", "ended", "momentum_began", "momentum_changed", "momentum_ended"]:
                self.native.pan(5 if "changed" in phase else 0, 0, phase)
            self.assertEqual(probe.call_count, 1)
        self.assertTrue(all(event["kind"] == "scroll" for event in self.q.posted))
        self.assertEqual(len(self.q.posted), 6)
        self.assertIsNone(self.native.pan_state)
        self.assertFalse(self.native.scrolling)

    def test_auto_pan_navigates_once_in_either_direction_without_scrolling(self):
        for sign, code in [(1, 33), (-1, 30)]:
            self.q.posted.clear()
            with patch.object(self.native, "_horizontal_scrollable", return_value=False):
                self.native.pan(sign * 20, 0, "began")
                self.assertEqual(self.q.posted, [])
                self.native.pan(sign * 30, 0, "changed")
                self.native.pan(sign * 80, 0, "changed")
                self.native.pan(0, 0, "ended")
                for phase in ["momentum_began", "momentum_changed", "momentum_ended"]:
                    self.native.pan(sign * 80, 0, phase)
            self.assertEqual([e["code"] for e in self.q.posted if e.get("down")], [55, code])
            self.assertFalse(self.native.held_keys)
            self.assertFalse(any(e["kind"] == "scroll" for e in self.q.posted))

    def test_auto_pan_short_slow_or_cancelled_swipes_do_not_navigate(self):
        with patch.object(self.native, "_horizontal_scrollable", return_value=False):
            self.native.pan(20, 0, "began")
            self.native.pan(0, 0, "ended")
            self.native.pan(100, 0, "changed")  # After lift, no navigation.
            self.native.pan(100, 0, "momentum_began")
            with patch("controller.time.monotonic", return_value=10):
                self.native.pan(10, 0, "began")
            with patch("controller.time.monotonic", return_value=12):
                self.native.pan(80, 0, "changed")
            self.native.release_all()
            self.native.pan(100, 0, "changed")
            self.native.pan(100, 0, "momentum_began")
        self.assertEqual(self.q.posted, [])

    def test_auto_pan_unknown_target_scrolls_and_disconnect_releases_it(self):
        with patch.object(self.native, "_horizontal_scrollable", return_value=None):
            self.native.pan(.25, 12.5, "began")
            self.assertEqual(self.q.posted[-1]["kCGScrollWheelEventFixedPtDeltaAxis2"], .25)
            self.native.release_all()
            self.assertEqual(self.q.posted[-1]["kCGScrollWheelEventScrollPhase"], "kCGScrollPhaseEnded")
            self.assertIsNone(self.native.pan_state)
            self.assertFalse(self.native.scrolling)

    def test_new_auto_pan_rechecks_target_and_finishes_previous_glide(self):
        with patch.object(self.native, "_horizontal_scrollable", side_effect=[True, False]) as probe:
            self.native.pan(12, 0, "began")
            self.native.pan(0, 0, "ended")
            self.native.pan(8, 0, "momentum_began")
            self.native.pan(60, 0, "began")
            self.assertEqual(probe.call_count, 2)
            self.assertEqual(self.q.posted[3]["kCGScrollWheelEventMomentumPhase"], "kCGMomentumScrollPhaseEnd")
            self.assertEqual([e["code"] for e in self.q.posted if e.get("down")], [55, 33])

    def test_unicode_utf16_chunks_and_return(self):
        value = "A😀👩🏽‍💻é" * 5
        self.native.insert_text(value + "\n\t")
        downs = [e for e in self.q.posted if e.get("down") and "text" in e]
        self.assertEqual("".join(e["text"] for e in downs), value)
        self.assertTrue(all(e["units"] <= 20 and e["units"] == len(e["text"].encode("utf-16-le")) // 2 for e in downs))
        self.assertEqual([e["code"] for e in self.q.posted if e.get("down") and "text" not in e], [36, 48])
        self.assertFalse(self.native.held_keys)

    def test_continuous_scroll_keeps_fractional_pixels_and_ends_on_disconnect(self):
        self.native.scroll(0.25, 1.75, "began")
        event = self.q.posted[-1]
        self.assertEqual(event["kCGScrollWheelEventIsContinuous"], 1)
        self.assertEqual(event["kCGScrollWheelEventFixedPtDeltaAxis1"], 1.75)
        self.assertEqual(event["kCGScrollWheelEventFixedPtDeltaAxis2"], 0.25)
        self.assertEqual(event["kCGScrollWheelEventScrollPhase"], "kCGScrollPhaseBegan")
        self.native.release_all()
        self.assertEqual(self.q.posted[-1]["kCGScrollWheelEventScrollPhase"], "kCGScrollPhaseEnded")

    def test_magnify_sequence_fields_and_cursor_target(self):
        for delta, phase in [(0, "began"), (0.12, "changed"), (-0.08, "changed"), (0, "ended")]:
            self.native.magnify(delta, phase)
            self.native._position = lambda: (999, 999)  # Keep the original gesture target.
        self.assertEqual([event[132] for event in self.q.posted], [1, 2, 2, 4])
        self.assertEqual([event[113] for event in self.q.posted], [0, 0.12, -0.08, 0])
        self.assertTrue(all(event[55] == 29 and event[110] == 8 and event["flags"] == 0 for event in self.q.posted))
        self.assertTrue(all(event["position"] == (100, 200) for event in self.q.posted))
        self.assertFalse(self.native.magnifying)

    def test_magnify_cancels_on_disconnect_and_can_retry_a_failed_cancel(self):
        self.native.magnify(0, "began")
        self.q.fail_once = lambda event: event.get(132) == 8
        with self.assertRaisesRegex(RuntimeError, "failed to release"):
            self.native.release_all()
        self.assertTrue(self.native.magnifying)
        self.native.release_all()
        self.assertEqual(self.q.posted[-1][132], 8)
        self.assertFalse(self.native.magnifying)

    def test_magnify_start_finishes_scroll_and_post_failure_is_cleaned_up(self):
        self.native.scroll(0, 2, "momentum_began")
        self.q.fail_once = lambda event: event.get(132) == 1
        with self.assertRaises(RuntimeError):
            self.native.magnify(0, "began")
        self.assertEqual(self.q.posted[-2]["kCGScrollWheelEventMomentumPhase"], "kCGMomentumScrollPhaseEnd")
        self.native.release_all()
        self.assertEqual(self.q.posted[-1][132], 8)
        with self.assertRaises(ValueError):
            self.native.magnify(.1, "changed")

    def test_momentum_uses_separate_phase_and_disconnect_ends_it(self):
        self.native.scroll(0, 3.5, "momentum_began")
        event = self.q.posted[-1]
        self.assertEqual(event["kCGScrollWheelEventScrollPhase"], 0)
        self.assertEqual(event["kCGScrollWheelEventMomentumPhase"], "kCGMomentumScrollPhaseBegin")
        self.native.release_all()
        self.assertEqual(self.q.posted[-1]["kCGScrollWheelEventMomentumPhase"], "kCGMomentumScrollPhaseEnd")
        self.assertFalse(self.native.scrolling)

    def test_shortcut_releases_command_and_key_after_failure(self):
        self.q.fail_once = lambda e: e.get("code") == 37 and e.get("down")
        with self.assertRaises(RuntimeError):
            self.native.shortcut("l")
        self.assertEqual(self.q.posted[-1], {"kind": "key", "code": 55, "down": False, "flags": 0})
        self.assertTrue(any(e.get("code") == 37 and e.get("down") is False for e in self.q.posted))
        self.assertFalse(self.native.held_keys)

    def test_click_always_posts_up_after_failure(self):
        self.q.fail_once = lambda e: e.get("kind") == "kCGEventLeftMouseDown"
        with self.assertRaises(RuntimeError):
            self.native.click("left")
        self.assertEqual(self.q.posted[-1]["kind"], "kCGEventLeftMouseUp")
        self.assertFalse(self.native.held_buttons)

    def test_disconnect_releases_owned_state(self):
        self.native.held_keys.add(55)
        self.native.held_buttons.add("left")
        self.native.release_all()
        self.assertFalse(self.native.held_keys)
        self.assertFalse(self.native.held_buttons)
        self.assertEqual(self.q.posted[-1]["flags"], 0)

    def test_failed_event_allocation_never_passes_null_to_quartz(self):
        with patch.object(self.q, "CGEventCreateKeyboardEvent", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "could not create"):
                self.native._keyboard(36, True)
        self.assertEqual(self.q.posted, [])

    def test_release_failure_still_attempts_remaining_state(self):
        self.native.held_keys.update({36, 55})
        self.native.held_buttons.add("left")
        self.q.fail_once = lambda e: e.get("kind") == "kCGEventLeftMouseUp"
        with self.assertRaisesRegex(RuntimeError, "failed to release"):
            self.native.release_all()
        self.assertFalse(self.native.held_keys)
        self.assertEqual(self.native.held_buttons, {"left"})
        self.native.release_all()
        self.assertFalse(self.native.held_buttons)

    def test_permission_checked_before_native_input(self):
        application_services = type("AX", (), {"AXIsProcessTrusted": lambda: False})
        with patch.dict("sys.modules", {"Quartz": self.q, "ApplicationServices": application_services}), patch("controller.sys.platform", "darwin"):
            with self.assertRaisesRegex(RuntimeError, "Accessibility"):
                MacInputController()
        self.assertEqual(self.q.posted, [])

    def test_gestures_map_to_expected_shortcuts_and_release_modifiers(self):
        mappings = {
            "mission_control": (126, 59), "app_expose": (125, 59),
            "next_space": (124, 59), "previous_space": (123, 59),
            "back": (33, 55), "forward": (30, 55),
        }
        for action, (key, modifier) in mappings.items():
            with self.subTest(action=action):
                self.q.posted.clear()
                self.native.gesture(action)
                self.assertEqual([e["code"] for e in self.q.posted], [modifier, key, key, modifier])
                self.assertEqual([e["down"] for e in self.q.posted], [True, True, False, False])
                self.assertEqual(self.q.posted[-1]["flags"], 0)
                self.assertFalse(self.native.held_keys)

    def test_control_is_released_after_gesture_failure(self):
        self.q.fail_once = lambda e: e.get("code") == 126 and e.get("down")
        with self.assertRaises(RuntimeError):
            self.native.gesture("mission_control")
        self.assertEqual(self.q.posted[-1], {"kind": "key", "code": 59, "down": False, "flags": 0})
        self.assertFalse(self.native.held_keys)

    def test_system_gestures_preserve_arrow_flags_and_use_hid_source(self):
        expected_arrow_flags = self.q.kCGEventFlagMaskControl | self.q.kCGEventFlagMaskSecondaryFn | self.q.kCGEventFlagMaskNumericPad
        for action in ("mission_control", "app_expose", "next_space", "previous_space"):
            with self.subTest(action=action):
                self.q.posted.clear()
                self.q.keyboard_sources.clear()
                self.native.gesture(action)
                self.assertEqual([e["flags"] for e in self.q.posted], [self.q.kCGEventFlagMaskControl, expected_arrow_flags, expected_arrow_flags, 0])
                self.assertTrue(all(source is self.native.system_source for source, _, _ in self.q.keyboard_sources))
                self.assertFalse(self.native.held_key_sources)

    def test_typing_and_app_shortcuts_keep_private_source_and_no_arrow_flags(self):
        self.native.insert_text("hello")
        self.native.shortcut("l")
        self.native.gesture("back")
        self.assertTrue(all(source is self.native.source for source, _, _ in self.q.keyboard_sources))
        arrow_flags = self.q.kCGEventFlagMaskSecondaryFn | self.q.kCGEventFlagMaskNumericPad
        self.assertTrue(all(not (event["flags"] & arrow_flags) for event in self.q.posted))

    def test_failed_arrow_release_is_retried_on_the_original_source(self):
        self.q.fail_once = lambda event: event.get("code") == 126 and event.get("down") is False
        with self.assertRaises(RuntimeError):
            self.native.gesture("mission_control")
        self.assertEqual(self.native.held_keys, {126})
        self.assertIs(self.native.held_key_sources[126], self.native.system_source)
        self.native.release_all()
        self.assertIs(self.q.keyboard_sources[-1][0], self.native.system_source)
        self.assertFalse(self.native.held_keys)
        self.assertFalse(self.native.held_key_sources)

    def test_left_hold_generates_dragged_events_until_release(self):
        self.native.mouse_button("left", True)
        self.assertEqual(self.native.held_buttons, {"left"})
        self.native.move(8, -4)
        self.assertEqual(self.q.posted[-1]["kind"], "kCGEventLeftMouseDragged")
        self.assertEqual(self.q.posted[-1]["kCGMouseEventPressure"], 1.0)
        self.native.mouse_button("left", False)
        self.assertEqual(self.q.posted[-1]["kind"], "kCGEventLeftMouseUp")
        self.assertFalse(self.native.held_buttons)
        self.native.move(1, 1)
        self.assertEqual(self.q.posted[-1]["kind"], "kCGEventMouseMoved")

    def test_multi_click_counts_are_set_on_both_edges(self):
        for count in (1, 2, 3):
            self.native.click("left", count)
            self.assertEqual([event["kCGMouseEventClickState"] for event in self.q.posted[-2:]], [count, count])
        self.assertFalse(self.native.held_buttons)

    def test_held_click_is_not_released_by_a_duplicate_down_or_atomic_click(self):
        self.native.mouse_button("left", True, 2)
        self.native.mouse_button("left", True, 3)
        self.native.click("left")
        self.assertEqual(len(self.q.posted), 1)
        self.native.release_all()
        self.assertEqual(self.q.posted[-1]["kCGMouseEventClickState"], 2)
        self.assertFalse(self.native.held_buttons)
        self.assertFalse(self.native.button_counts)

    def test_failed_mouse_release_is_retried_during_cleanup(self):
        self.native.mouse_button("left", True)
        self.q.fail_once = lambda event: event.get("kind") == "kCGEventLeftMouseUp"
        with self.assertRaises(RuntimeError):
            self.native.mouse_button("left", False)
        self.assertEqual(self.native.held_buttons, {"left"})
        self.native.release_all()
        self.assertFalse(self.native.held_buttons)


if __name__ == "__main__":
    unittest.main()

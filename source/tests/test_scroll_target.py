"""Read-only AX classification using a synthetic tree, never another app's UI."""
import unittest
from scroll_target import horizontal_scrollable


class FakeAX:
    kAXErrorAttributeUnsupported = -25205
    kAXErrorNoValue = -25212

    def __init__(self, tree, hit="leaf"):
        self.tree, self.hit = tree, hit
        self.reads = []
        self.hit_error = 0
        self.error = None
        self.timeout = None

    def AXUIElementCreateSystemWide(self):
        return "system"

    def AXUIElementSetMessagingTimeout(self, root, timeout):
        self.timeout = timeout
        return 0

    def AXUIElementCopyElementAtPosition(self, root, x, y, output):
        self.position = (x, y)
        return self.hit_error, self.hit

    def AXUIElementCopyAttributeValue(self, element, name, output):
        self.reads.append((element, name))
        if self.error:
            return self.error, None
        value = self.tree.get(element, {}).get(name)
        return (0, value) if value is not None else (self.kAXErrorAttributeUnsupported, None)


class ScrollTargetTests(unittest.TestCase):
    def tree(self, horizontal=False):
        tree = {"leaf": {"AXRole": "AXStaticText", "AXParent": "area"},
                "area": {"AXRole": "AXScrollArea", "AXParent": "window", "AXVerticalScrollBar": "vertical"},
                "window": {"AXRole": "AXWindow"}}
        if horizontal:
            tree["area"]["AXHorizontalScrollBar"] = "horizontal"
            tree["horizontal"] = {"AXRole": "AXScrollBar", "AXEnabled": True}
        return tree

    def test_nested_horizontal_area_and_its_scroll_edges_remain_scrollable(self):
        for edge in (0, 1):
            tree = self.tree(True)
            tree["horizontal"]["AXValue"] = edge
            ax = FakeAX(tree)
            self.assertIs(horizontal_scrollable(ax, (-400, 200)), True)
            self.assertEqual(ax.position, (-400, 200))
            self.assertEqual(ax.timeout, 0.02)
            self.assertTrue(all(name not in {"AXValue", "AXTitle", "AXDescription"} for _, name in ax.reads))

    def test_vertical_only_area_and_non_scrollable_target_allow_navigation(self):
        self.assertIs(horizontal_scrollable(FakeAX(self.tree()), (0, 0)), False)
        self.assertIs(horizontal_scrollable(FakeAX({"leaf": {"AXRole": "AXButton", "AXParent": "window"},
                                                   "window": {"AXRole": "AXWindow"}}), (0, 0)), False)

    def test_disabled_scrollbar_is_not_scrollable_and_hovering_horizontal_bar_is(self):
        tree = self.tree(True)
        tree["horizontal"]["AXEnabled"] = False
        self.assertIs(horizontal_scrollable(FakeAX(tree), (0, 0)), False)
        ax = FakeAX({"leaf": {"AXRole": "AXScrollBar", "AXOrientation": "AXHorizontalOrientation"}})
        self.assertIs(horizontal_scrollable(ax, (0, 0)), True)

    def test_unavailable_tree_errors_cycles_depth_and_time_limit_are_unknown(self):
        ax = FakeAX(self.tree())
        ax.hit_error = -25204
        self.assertIsNone(horizontal_scrollable(ax, (0, 0)))
        ax.hit_error = 0
        ax.error = -25204
        self.assertIsNone(horizontal_scrollable(ax, (0, 0)))
        self.assertIsNone(horizontal_scrollable(FakeAX({}), (0, 0)))
        self.assertIsNone(horizontal_scrollable(FakeAX({"leaf": {"AXRole": "AXGroup", "AXParent": "leaf"}}), (0, 0)))
        tree = {str(i): {"AXRole": "AXGroup", "AXParent": str(i + 1)} for i in range(30)}
        ax = FakeAX(tree, "0")
        self.assertIsNone(horizontal_scrollable(ax, (0, 0)))
        self.assertLessEqual(len(ax.reads), 60)
        elapsed = [0]
        def clock():
            elapsed[0] += 0.05
            return elapsed[0]
        self.assertIsNone(horizontal_scrollable(FakeAX(self.tree()), (0, 0), clock))

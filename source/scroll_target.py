"""Read only the accessibility metadata needed to route a horizontal pan."""
import time


def horizontal_scrollable(ax, position, clock=time.monotonic):
    """Return True/False, or None when hit testing cannot establish a target.

    Inspect ancestors because the hit element is often text inside a scroll view.
    Never inspect text/values or probe by scrolling. A scrollbar at its end still
    counts: reaching an edge must not turn a scroll into history navigation.
    """
    deadline = clock() + 0.15
    optional = {ax.kAXErrorAttributeUnsupported, ax.kAXErrorNoValue}
    try:
        root = ax.AXUIElementCreateSystemWide()
        # System-wide timeout applies globally within this process, including
        # returned ancestors. See Apple's AXUIElementSetMessagingTimeout docs.
        if ax.AXUIElementSetMessagingTimeout(root, 0.02) != 0:
            return None
        error, element = ax.AXUIElementCopyElementAtPosition(root, *position, None)
        if error or element is None:
            return None

        def attribute(item, name):
            if clock() >= deadline:
                raise TimeoutError
            error, value = ax.AXUIElementCopyAttributeValue(item, name, None)
            if error and error not in optional:
                raise RuntimeError("Accessibility metadata unavailable")
            return value if not error else None

        visited = []
        for _ in range(20):
            if any(element == previous for previous in visited):
                return None
            visited.append(element)
            role = attribute(element, "AXRole")
            if role is None:
                return None
            bar = attribute(element, "AXHorizontalScrollBar")
            if bar is not None and attribute(bar, "AXEnabled") is not False:
                return True
            if role == "AXScrollBar" and attribute(element, "AXOrientation") == "AXHorizontalOrientation":
                return True
            if role in {"AXWindow", "AXApplication"}:
                return False
            element = attribute(element, "AXParent")
            if element is None:
                return None
    except Exception:
        # Custom views, unavailable AX trees, and unresponsive apps scroll safely.
        return None
    return None

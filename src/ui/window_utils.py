"""Small platform helpers for reliably centering Tk windows on Windows."""

import sys


def _top_hwnd(widget):
    import ctypes
    user32 = ctypes.windll.user32
    hwnd = widget.winfo_id()
    parent = user32.GetParent(hwnd)
    while parent:
        hwnd = parent
        parent = user32.GetParent(hwnd)
    return hwnd, user32


def center_window_native(widget, offset_y=0):
    """Center a mapped Tk/CTk window using its real Win32 rectangle.

    Tk's `winfo_screenwidth()` can disagree with the physical screen metrics
    under some DPI-awareness contexts, which puts the window off-center. Using
    GetWindowRect/GetSystemMetrics/SetWindowPos keeps both sides in the same
    coordinate space. Returns True when native centering was applied.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        widget.update_idletasks()
        hwnd, user32 = _top_hwnd(widget)
        if not hwnd:
            return False
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if width <= 0 or height <= 0:
            return False
        screen_w = user32.GetSystemMetrics(0)
        screen_h = user32.GetSystemMetrics(1)
        if screen_w <= 0 or screen_h <= 0:
            return False
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - int(offset_y))
        # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
        user32.SetWindowPos(hwnd, 0, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)
        return True
    except Exception:
        return False

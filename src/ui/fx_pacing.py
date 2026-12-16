"""动画节拍辅助：适配显示器刷新率，并在可见时临时提高 Windows 计时器精度。

Windows 默认定时器粒度约 15.6ms，`after(8)` 实际约 16ms 一帧，在 120/144/240Hz
屏幕上看起来只有 ~60fps。这里读取当前显示器刷新率作为目标帧率；当目标高于
60fps 时，在窗口可见期间临时调用 timeBeginPeriod(1)，让 Tk 的 after 定时器
能按更细的粒度触发；窗口隐藏/最小化/退出时恢复，避免持续影响系统计时。
"""

import ctypes
import os


MAX_TARGET_FPS = 240
MIN_TARGET_FPS = 60
VREFRESH = 116  # GetDeviceCaps index for vertical refresh rate


def display_refresh_rate(default=60):
    """Return the primary display refresh rate in Hz, or default on failure."""
    if os.name != "nt":
        return default
    user32 = gdi32 = None
    hdc = 0
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.GetDeviceCaps.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdi32.GetDeviceCaps.restype = ctypes.c_int
        hdc = user32.GetDC(0)
        if not hdc:
            return default
        hz = int(gdi32.GetDeviceCaps(hdc, VREFRESH))
        if 30 <= hz <= 360:
            return hz
    except Exception:
        return default
    finally:
        if user32 is not None and hdc:
            try:
                user32.ReleaseDC(0, hdc)
            except Exception:
                pass
    return default


def target_fps_for_display(cap=MAX_TARGET_FPS, floor=MIN_TARGET_FPS):
    """Choose an animation target fps matching the display, clamped to [floor, cap]."""
    hz = display_refresh_rate(default=floor)
    return max(floor, min(int(cap), int(hz)))


class TimerResolution:
    """Reference-safe wrapper around winmm.timeBeginPeriod(1)/timeEndPeriod(1)."""

    def __init__(self):
        self._active = False
        self._winmm = None

    @property
    def active(self):
        return self._active

    def acquire(self):
        if self._active or os.name != "nt":
            return False
        try:
            winmm = ctypes.WinDLL("winmm", use_last_error=True)
            winmm.timeBeginPeriod.argtypes = [ctypes.c_uint]
            winmm.timeEndPeriod.argtypes = [ctypes.c_uint]
            winmm.timeBeginPeriod(1)
            self._winmm = winmm
            self._active = True
            return True
        except Exception:
            self._winmm = None
            self._active = False
            return False

    def release(self):
        if not self._active:
            return
        try:
            self._winmm.timeEndPeriod(1)
        except Exception:
            pass
        self._active = False

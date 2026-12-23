"""
主窗口 — 标签页切换：登录页 / 配置页
"""

import os
import re
import sys
import hashlib
import shutil
import subprocess
import threading
import time
import datetime
import webbrowser
import concurrent.futures
import tkinter as tk
import customtkinter as ctk
from tkinter import messagebox

from core.login import (
    build_login_url, send_login_request, send_logout_request,
    set_auto_start, is_auto_start_enabled, is_auto_start_silent, mask_url,
    check_portal_online, detect_campus_portal, ensure_auto_start,
)
from core.config import load_config, save_config, ISP_LABELS
from core.updater import (
    check_latest_release, check_for_update, download_update_asset,
    UPDATE_CHECK_INTERVAL_SECONDS, RELEASES_PAGE,
    sanitize_last_update_check, update_check_delay_ms,
)
from core.diagnostics import classify_login_result, diagnose_network
from core import link_boost
from core.self_update import update_paths, default_fallback_backup_path
from core.install import install_location_warning
from version import APP_VERSION
from ui.hud_splash import HudSplash
from ui.hud_widgets import HudActivityBar, HudButton, HudPulse
from ui.fx_pacing import TimerResolution, target_fps_for_display
from ui.window_utils import center_window_native


# 外网检测线程池：DNS 解析可能长时间挂起，用线程池 + 硬超时约束总耗时
_PROBE_POOL = concurrent.futures.ThreadPoolExecutor(
    max_workers=4, thread_name_prefix="probe")

# 图形界面启动自动登录失败后的有限重试
_AUTO_RETRY_LIMIT = 5
_AUTO_RETRY_DELAY_MS = 20000
_AUTO_RETRY_FIRST_DELAY_MS = 8000
# 开机后网络/Wi-Fi/DHCP/门户可能尚未就绪（尤其机械盘/杀软拖慢启动）：
# 启动探测失败时逐步拉长间隔重试，最多约 9 分钟。
_STARTUP_RETRY_DELAYS_MS = (
    5000, 10000, 15000, 30000, 45000, 60000, 90000, 120000, 180000)
# 后台监测自动登录首次失败后更快重试一次
_MONITOR_LOGIN_FIRST_RETRY_MS = 5000

# 后台持续监测参数
_MONITOR_INTERVAL_MS = 30000       # 正常在线时每 30 秒检测一次
_MONITOR_RETRY_MAX_MS = 300000     # 失败后最长 5 分钟重试一次
_MONITOR_FAST_MS = 1000            # 启动/刚开启监测后的首次检测延迟
_MONITOR_QUICK_RETRY_MS = 3000     # 遇到其他操作占用时稍后再查
_MONITOR_GHOST_LIMIT = 3           # 连续幽灵会话自动重连上限
_MONITOR_WINDOW_WAKE_MAX_MS = 60000  # 时段外最长每 60 秒检查一次是否到点
_MONITOR_MANUAL_GUARD_SECONDS = 90    # 最近多久内有键鼠操作视为可能手动断开
_TIME_OPTIONS = [f"{hour:02d}:{minute:02d}"
                 for hour in range(24) for minute in (0, 30)]


def _user_idle_seconds():
    """Return Windows keyboard/mouse idle seconds, or None if unavailable."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        tick = ctypes.windll.kernel32.GetTickCount()
        idle_ms = (tick - info.dwTime) & 0xFFFFFFFF
        return idle_ms / 1000.0
    except Exception:
        return None

# --------------------------------------------------------------------------- #
# Palette — (warm light, deep graphite) tuples let CustomTkinter switch live.
# --------------------------------------------------------------------------- #
_PALETTE = {
    # HUD theme pair: "daylight paper" / "tactical graphite".
    "bg": ("#e3ded4", "#0a0b0d"),
    "banner": ("#dfd9ce", "#0d0f12"),
    "hud_grid": ("#d5cec1", "#171a1e"),
    "surface": ("#f1ede4", "#111419"),
    "surface_2": ("#e8e2d7", "#171b21"),
    "line": ("#c9c1b2", "#2a2e35"),
    "line_soft": ("#d8d1c4", "#20242b"),
    "text": ("#1a1815", "#f2eee6"),
    "text_soft": ("#474237", "#c4bfb5"),
    "muted": ("#6e6659", "#93908a"),
    "faint": ("#80776a", "#71757d"),
    "accent": ("#43517f", "#8d9cff"),
    "accent_2": ("#1b6f74", "#78d9d2"),
    "metal": ("#8f6b32", "#d8b67e"),
    "metal_line": ("#b29565", "#5f523c"),
    "danger": ("#9b3c45", "#ff8f9f"),
    "danger_hover": ("#7e2f37", "#e07a8a"),
    "good": ("#237a58", "#63e6b0"),
    "warn": ("#8c6625", "#ffcf77"),
    "primary": ("#b38a4d", "#d8b67e"),
    "primary_hover": ("#9e783e", "#ead2aa"),
    "primary_text": ("#15120d", "#17140f"),
    "ghost": ("#e9e3d9", "#181c22"),
    "ghost_hover": ("#ddd6c9", "#222831"),
    "field": ("#f8f4ec", "#0e1115"),
    "field_border": ("#c9c1b2", "#2a3038"),
    "console_bg": ("#0a0c0f", "#07090c"),
    "console_border": ("#2a2e35", "#1e2229"),
    "console_text": ("#ebe6dc", "#e8e3d9"),
    "console_muted": ("#908a80", "#8a909a"),
    "tab_sel": ("#b38a4d", "#d8b67e"),
    "tab_sel_text": ("#15120d", "#17140f"),
    "tab_text": ("#5d574e", "#a5a29b"),
    "tab_hover": ("#e4ddd3", "#1b2027"),
    "scroll": ("#c9c1b4", "#343a43"),
    "scroll_hover": ("#a2814f", "#5b6472"),
}

_STATUS_COLORS = {
    "gray": ("#6e6659", "#93908a"),
    "#FFA500": ("#8c6625", "#ffcf77"),
    "#2CC985": ("#237a58", "#63e6b0"),
    "#FF6B6B": ("#9b3c45", "#ff8f9f"),
}
_NETDIAG_COLORS = {
    "ok": _STATUS_COLORS["#2CC985"],
    "warn": _STATUS_COLORS["#FFA500"],
    "fail": _STATUS_COLORS["#FF6B6B"],
    "info": _STATUS_COLORS["gray"],
    "unknown": _STATUS_COLORS["gray"],
}
_NETDIAG_SYMBOLS = {
    "ok": "✓", "warn": "!", "fail": "✗", "info": "i", "unknown": "?",
}


class _TabFacade:
    """Small compatibility shim so legacy `self.tabview.set(...)` calls still work."""

    def __init__(self, window):
        self._window = window

    def set(self, value):
        self._window._select_tab(value)

    def get(self):
        return self._window._active_tab


def _fetch_http(url: str, timeout: int):
    """实际执行 HTTP 请求（跑在探测线程池里，可能因 DNS 挂起）。返回 (ok, content)。"""
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=timeout)
        content = resp.read(1000).decode("utf-8", errors="replace")
        resp.close()
        return True, content
    except Exception:
        return False, ""


def _fetch_http_bounded(url: str, timeout: int = 4, hard_timeout: int = 5):
    """带硬超时的 HTTP 请求：即使 DNS 解析挂起，也不会超过 hard_timeout。返回 (ok, content)。"""
    future = _PROBE_POOL.submit(_fetch_http, url, timeout)
    try:
        return future.result(timeout=hard_timeout)
    except Exception:
        return False, ""


class MainWindow(ctk.CTk):
    ENABLE_STARTUP_HUD = True

    def __init__(self, start_minimized: bool = False):
        # Theme must be chosen before widgets are created so tuple colors bind correctly.
        initial_cfg = load_config()
        theme = initial_cfg.get("ui_theme", "dark")
        self._theme = theme if theme in ("light", "dark") else "dark"
        self._start_minimized = bool(start_minimized)
        ctk.set_appearance_mode(self._theme)
        ctk.set_default_color_theme("blue")

        super().__init__(fg_color=_PALETTE["bg"])

        self.title("AUST 校园网自动登录")
        self.protocol("WM_DELETE_WINDOW", self._on_window_close)
        self.bind("<Unmap>", self._on_window_unmap, add="+")
        self.bind("<Map>", self._on_window_map, add="+")
        self._set_window_icon()
        self.geometry("620x660")
        self.minsize(580, 600)

        self._is_logged_in = False
        self._diag_mode = False  # 诊断模式开关
        self._busy = False       # 是否有操作（登录/注销/重连/刷新）在进行
        self._check_timer_id = None
        self._auto_save_timer_id = None  # 自动保存防抖定时器
        self._auto_retry_timer_id = None  # 启动自动登录失败后的重试定时器
        self._auto_retry_count = 0
        self._startup_retry_timer_id = None
        self._startup_retry_count = 0
        self._autostart_notice = ""
        self._active_tab = "登录"
        self._hud = None
        self._startup_started = False
        self._current_op = None          # login / logout / reconnect / refresh
        self._pending_login = False      # 注销/刷新期间点击登录时排队
        self._pending_timer_id = None
        self._manual_action_started = False
        # unknown / online / offline / ghost — guards redundant login/logout.
        self._connection_state = "unknown"
        self._fx_timer_id = None
        self._fx_phase = 0.0
        self._fx_last_time = None
        self._fx_blink_state = None
        self._fx_target_fps = target_fps_for_display()
        self._fx_timer_res = TimerResolution()
        self._pulse_widgets = []
        self._activity_bar = None
        self._network_probe_active = False
        self._diag_jobs = 0
        self._last_login_result = None
        self._last_login_at = None
        self._netdiag_running = False
        self._netdiag_report = ""
        self._netdiag_seq = 0
        self._linkboost_running = False
        self._linkboost_report = None
        self._linkboost_boost_on = False
        self._linkboost_boost_items = []
        self._linkboost_seq = 0
        # Background monitoring state
        self._background_monitor = bool(initial_cfg.get("background_monitor", False))
        self._monitor_timer_id = None
        self._monitor_checking = False
        self._interval_apply_timer_id = None
        self._monitor_epoch = 0
        self._monitor_paused = False
        self._monitor_suspended = False
        self._monitor_suspend_reason = ""
        self._monitor_failures = 0
        self._monitor_ghost_streak = 0
        self._monitor_schedule_enabled = bool(
            initial_cfg.get("monitor_schedule_enabled", False))
        self._monitor_start_time = initial_cfg.get("monitor_start_time", "08:00")
        self._monitor_end_time = initial_cfg.get("monitor_end_time", "22:00")
        self._monitor_manual_logout_guard = bool(
            initial_cfg.get("monitor_manual_logout_guard", True))
        self._monitor_window_was_open = None
        self._monitor_seen_online = False
        self._monitor_non_campus_logged = False
        self._monitor_pause_reason = "手动注销"
        self._minimize_on_close = bool(initial_cfg.get("minimize_on_close", False))
        try:
            self._monitor_interval_seconds = max(
                5, min(3600, int(initial_cfg.get("monitor_interval_seconds", 30))))
        except (TypeError, ValueError):
            self._monitor_interval_seconds = 30
        self._tray_icon = None
        self._tray_thread = None
        self._hidden_to_tray = False
        self._tray_logged_failure = False
        self._auto_check_updates = bool(initial_cfg.get("auto_check_updates", True))
        self._last_update_check = sanitize_last_update_check(
            initial_cfg.get("last_update_check", 0))
        self._skipped_update_version = str(
            initial_cfg.get("skipped_update_version", "") or "").strip()
        self._update_feed_url = str(
            initial_cfg.get("update_feed_url", "") or "").strip()
        self._update_checking = False
        self._update_installing = False
        self._update_check_timer_id = None
        self._pending_update = None
        self._pending_update_timer_id = None
        self._quitting = False

        self._build_ui()
        self._load_config()

        if self._start_minimized:
            self.withdraw()
            self.after(80, self._start_background_window)
        elif self._hud_enabled():
            self.withdraw()
            self.after(120, self._start_hud)
        else:
            self.after(80, self._center_window)
            self.after(220, self._start_hud_fx)
            self.after(1000, self._begin_network_checks)

    # ---- startup HUD / window lifecycle --------------------------------- #

    def _set_window_icon(self):
        candidates = []
        bundle_dir = getattr(sys, "_MEIPASS", None)
        if bundle_dir:
            candidates.append(os.path.join(bundle_dir, "src", "assets", "icon.ico"))
        project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        candidates.append(os.path.join(project_root, "src", "assets", "icon.ico"))
        for path in candidates:
            if os.path.exists(path):
                try:
                    self.iconbitmap(path)
                    return
                except Exception:
                    continue

    def _hud_enabled(self) -> bool:
        if not self.ENABLE_STARTUP_HUD:
            return False
        return os.environ.get("AUST_SKIP_SPLASH", "").strip().lower() not in ("1", "true", "yes", "on")

    def _start_hud(self):
        if self._hud is not None:
            return
        try:
            self._hud = HudSplash(self, on_complete=self._on_hud_done)
        except Exception:
            self._hud = None
            self.deiconify()
            self._center_window()
            self.after(120, self._start_hud_fx)
            self.after(300, self._begin_network_checks)
            return
        # Watchdog: if the splash callback is ever lost, still reveal the app.
        self.after(6000, self._ensure_main_visible)

    def _ensure_main_visible(self):
        if self.state() != "withdrawn":
            return
        if self._hud is not None:
            try:
                self._hud.destroy()
            except Exception:
                pass
            self._hud = None
        self._on_hud_done()

    def _on_hud_done(self):
        self._hud = None
        self.deiconify()
        self._center_window()
        self.lift()
        try:
            self.focus_force()
        except Exception:
            pass
        self.after(100, self._start_hud_fx)
        self.after(360, self._begin_network_checks)

    def _start_background_window(self):
        """开机后台启动：不播放 HUD，隐藏到系统托盘（失败则退回任务栏）并开始监测。"""
        if not self._hide_to_tray():
            try:
                self.deiconify()
                self._center_window()
                self.update_idletasks()
                self.iconify()
            except Exception:
                pass
        try:
            visible = self.state() == "normal"
        except Exception:
            visible = False
        if visible:
            self.after(100, self._start_hud_fx)
        # 后台开机启动时先给系统和网络栈一点热身时间，再开始首次探测
        self.after(1500, self._begin_network_checks)

    def _on_window_close(self):
        """关闭窗口：按配置最小化到托盘，或在后台监测时询问用户。"""
        if self._quitting:
            return
        if self._minimize_on_close:
            self._minimize_to_background()
            return
        if not self._background_monitor:
            self._quitting = True
            self.destroy()
            return
        choice = messagebox.askyesnocancel(
            "后台持续监测",
            "后台持续监测已开启。\n\n"
            "是：最小化到系统托盘（隐藏图标区），继续监测并自动重连\n"
            "否：退出程序并停止后台监测\n"
            "取消：返回程序",
            parent=self)
        if choice is None:
            return
        if choice:
            self._minimize_to_background()
            return
        self._quitting = True
        self.destroy()

    # ---- 系统托盘 / 最小化到隐藏图标区 -------------------------------- #

    def _post_to_ui(self, callback):
        """Tray callbacks run on the icon thread; hop back to Tk's main loop."""
        if self._quitting:
            return
        try:
            self.after(0, callback)
        except Exception:
            pass

    def _tray_disabled(self):
        return os.environ.get("AUST_DISABLE_TRAY", "").strip().lower() in (
            "1", "true", "yes", "on")

    def _load_tray_image(self):
        try:
            from PIL import Image
        except Exception:
            return None
        candidates = []
        bundle_dir = getattr(sys, "_MEIPASS", None)
        if bundle_dir:
            candidates.extend([
                os.path.join(bundle_dir, "src", "assets", "icon.png"),
                os.path.join(bundle_dir, "src", "assets", "icon.ico"),
            ])
        project_root = os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        candidates.extend([
            os.path.join(project_root, "src", "assets", "icon.png"),
            os.path.join(project_root, "src", "assets", "icon.ico"),
        ])
        for path in candidates:
            if os.path.exists(path):
                try:
                    image = Image.open(path)
                    image.load()
                    return image.convert("RGBA")
                except Exception:
                    continue
        return None

    def _run_tray_icon(self, icon):
        try:
            icon.run()
        except Exception:
            pass

    def _ensure_tray_icon(self):
        if self._tray_icon is not None:
            return True
        if self._tray_disabled():
            return False
        try:
            import pystray
        except Exception as exc:
            if not self._tray_logged_failure:
                self._tray_logged_failure = True
                self._log(f"系统托盘不可用（{exc}），将退回到任务栏最小化")
            return False
        image = self._load_tray_image()
        if image is None:
            if not self._tray_logged_failure:
                self._tray_logged_failure = True
                self._log("系统托盘图标资源缺失，将退回到任务栏最小化")
            return False

        def _pause_enabled(item):
            return bool(
                self._background_monitor and not self._monitor_paused
                and not self._monitor_suspended)

        def _resume_enabled(item):
            return bool(
                self._background_monitor
                and (self._monitor_paused or self._monitor_suspended))

        try:
            menu = pystray.Menu(
                pystray.MenuItem(
                    "显示主界面",
                    lambda icon, item: self._post_to_ui(self._restore_from_tray),
                    default=True),
                pystray.MenuItem(
                    "暂停自动重连",
                    lambda icon, item: self._post_to_ui(self._pause_monitor_from_tray),
                    enabled=_pause_enabled),
                pystray.MenuItem(
                    "恢复自动重连",
                    lambda icon, item: self._post_to_ui(self._resume_monitor_from_tray),
                    enabled=_resume_enabled),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "检查更新",
                    lambda icon, item: self._post_to_ui(self._check_update_from_tray)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "退出",
                    lambda icon, item: self._post_to_ui(self._exit_from_tray)),
            )
            icon = pystray.Icon(
                "AUST_School_Login", image, "AUST 校园网自动登录", menu)
            self._tray_icon = icon
            self._tray_thread = threading.Thread(
                target=self._run_tray_icon, args=(icon,), daemon=True,
                name="AUST-tray")
            self._tray_thread.start()
            return True
        except Exception as exc:
            self._tray_icon = None
            if not self._tray_logged_failure:
                self._tray_logged_failure = True
                self._log(f"创建系统托盘失败（{exc}），将退回到任务栏最小化")
            return False

    def _stop_tray_icon(self):
        icon = self._tray_icon
        self._tray_icon = None
        self._tray_thread = None
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass

    def _hide_to_tray(self):
        if self._quitting:
            return False
        if not self._ensure_tray_icon():
            return False
        self._hidden_to_tray = True
        self._pause_hud_fx()
        try:
            self.withdraw()
        except Exception:
            self._hidden_to_tray = False
            return False
        return True

    def _minimize_to_background(self):
        """优先隐藏到系统托盘；托盘不可用时退回任务栏最小化。"""
        if self._hide_to_tray():
            self._log("已最小化到系统托盘（任务栏隐藏图标区）")
            return True
        try:
            self.iconify()
        except Exception:
            pass
        self._log("系统托盘不可用，已最小化到任务栏")
        return False

    def _restore_from_tray(self):
        if self._quitting:
            return
        self._hidden_to_tray = False
        try:
            self.deiconify()
            self.state("normal")
            self.lift()
            self.focus_force()
        except Exception:
            pass
        self._start_hud_fx()

    def _exit_from_tray(self):
        if self._quitting:
            return
        self._quitting = True
        self.destroy()

    def _pause_monitor_from_tray(self):
        if not self._background_monitor or self._quitting:
            return
        if self._busy:
            self._log("后台监测：正在执行登录/重连，请稍候再暂停自动重连")
            return
        self._monitor_epoch += 1
        self._cancel_monitor_timer()
        self._pause_monitor_for_manual_logout(
            reason="托盘手动暂停",
            log_message=(
                "后台监测：已从托盘暂停自动重连；"
                "可通过托盘「恢复自动重连」或界面「一键登录」恢复"))
        if not self._is_logged_in:
            self._set_status("已暂停自动重连", "#FFA500")

    def _resume_monitor_from_tray(self):
        if not self._background_monitor or self._quitting:
            return
        self._resume_monitor(
            "后台监测：已从托盘恢复自动重连", immediate=True)
        if self._is_logged_in:
            self._set_status("已登录 ✓", "#2CC985")

    def _on_window_unmap(self, event):
        """标题栏最小化也会被隐藏到托盘，而不是留在任务栏。"""
        if event.widget is not self or self._quitting:
            return
        self._pause_hud_fx()
        if self._hidden_to_tray:
            try:
                if self.state() == "withdrawn":
                    return
            except Exception:
                pass
            # 例如另一实例通过 Win32 ShowWindow 恢复了托盘中的窗口。
            self._hidden_to_tray = False
        try:
            self.after(40, self._check_minimized_to_tray)
        except Exception:
            pass

    def _on_window_map(self, event):
        if event.widget is self:
            self._hidden_to_tray = False
            self._start_hud_fx()
            if (self._pending_update is not None
                    and self._pending_update_timer_id is None):
                try:
                    self._pending_update_timer_id = self.after(
                        900, self._present_pending_update)
                except Exception:
                    self._pending_update_timer_id = None

    def _check_minimized_to_tray(self):
        if self._quitting or self._hidden_to_tray:
            return
        try:
            if self.state() == "iconic" and self._hide_to_tray():
                self._log("已最小化到系统托盘（任务栏隐藏图标区）")
        except Exception:
            pass

    def _start_hud_fx(self):
        if self._quitting or self._hidden_to_tray:
            return
        try:
            if self.state() in ("withdrawn", "iconic"):
                return
        except Exception:
            pass
        if self._fx_timer_id is not None:
            return
        if self._fx_target_fps > 65:
            self._fx_timer_res.acquire()
        self._fx_phase = 0.0
        self._fx_last_time = time.perf_counter()
        self._fx_blink_state = None
        self._animate_hud_fx()

    def _pause_hud_fx(self):
        timer = self._fx_timer_id
        self._fx_timer_id = None
        self._fx_timer_res.release()
        if timer:
            try:
                self.after_cancel(timer)
            except Exception:
                pass

    def _animate_hud_fx(self):
        self._fx_timer_id = None
        frame_start = time.perf_counter()
        now = time.perf_counter()
        dt = 0.0156 if self._fx_last_time is None else max(
            0.0, min(0.12, now - self._fx_last_time))
        self._fx_last_time = now
        self._fx_phase = (self._fx_phase + dt) % 11.0
        try:
            band = self._hud_band
            width = band.winfo_width()
            if width >= 80 and band.winfo_exists():
                x = -18 + (width + 36) * (self._fx_phase / 11.0)
                # A narrow stippled scan band sweeping across the HUD header.
                band.coords("hudscan", x, 6, x + 9, 64)
                blink_on = (self._fx_phase % 1.2) < 0.6
                if blink_on != self._fx_blink_state:
                    self._fx_blink_state = blink_on
                    band.itemconfigure(
                        "hudblink",
                        fill=self._raw("accent_2") if blink_on else self._raw("metal_line"))
            for pulse in self._pulse_widgets:
                pulse.advance(dt)
            busy = bool(
                self._busy or self._network_probe_active
                or self._diag_jobs > 0 or self._auto_retry_timer_id
                or self._monitor_checking or self._update_checking
                or self._update_installing)
            if self._activity_bar is not None:
                self._activity_bar.set_active(busy)
                if busy:
                    self._activity_bar.advance(dt)
        except Exception:
            pass
        if self.winfo_exists():
            target = max(1, int(self._fx_target_fps or 60))
            budget = 1.0 / target
            elapsed = time.perf_counter() - frame_start
            delay_ms = int(round((budget - elapsed) * 1000))
            if delay_ms < 1:
                delay_ms = 1
            self._fx_timer_id = self.after(delay_ms, self._animate_hud_fx)
        else:
            self._fx_timer_res.release()

    def _begin_network_checks(self):
        if self._startup_started:
            return
        self._startup_started = True
        self._log(f"当前版本：v{APP_VERSION}")
        if getattr(sys, "frozen", False):
            try:
                backups = [sys.executable + ".bak"]
                try:
                    backups.append(default_fallback_backup_path(sys.executable))
                except Exception:
                    pass
                for backup in backups:
                    if not os.path.exists(backup):
                        continue
                    self._log(
                        f"检测到旧版本备份 {os.path.basename(backup)}；"
                        f"如需回滚，请退出程序后将其改回 "
                        f"{os.path.basename(sys.executable)}")
                    self._log(f"备份位置：{backup}")
                    break
            except Exception:
                pass
        try:
            if getattr(sys, "frozen", False):
                warn = install_location_warning(os.path.abspath(sys.executable))
                if warn:
                    self._log(f"提示：{warn}")
                    if not self._autostart_notice:
                        self._autostart_notice = warn
        except Exception:
            pass
        self._check_network_once()
        self._schedule_auto_update_check(3000)
        self.after(500, self._show_autostart_notice)

    def _show_autostart_notice(self):
        notice = getattr(self, "_autostart_notice", "")
        self._autostart_notice = ""
        if not notice or self._quitting:
            return
        hidden = bool(getattr(self, "_hidden_to_tray", False)
                      or getattr(self, "_start_minimized", False))
        if hidden:
            icon = self._tray_icon
            if icon is not None:
                try:
                    icon.notify(
                        "开机自启需要处理：请在配置页查看或重新开启。",
                        "AUST 校园网自动登录")
                except Exception:
                    pass
            return
        try:
            messagebox.showwarning("开机自启", notice, parent=self)
        except Exception:
            pass

    # ==================== 检查更新（第一阶段：检查 + 提示） ====================

    def _persist_update_state(self, **kwargs):
        try:
            cfg = load_config()
            cfg.update(kwargs)
            save_config(cfg)
        except Exception as exc:
            self._log(f"保存更新设置失败：{str(exc)[:80]}")

    def _cancel_update_check_timer(self):
        timer = self._update_check_timer_id
        self._update_check_timer_id = None
        if timer:
            try:
                self.after_cancel(timer)
            except Exception:
                pass

    def _cancel_pending_update_prompt(self):
        timer = self._pending_update_timer_id
        self._pending_update_timer_id = None
        if timer:
            try:
                self.after_cancel(timer)
            except Exception:
                pass

    def _schedule_auto_update_check(self, delay_ms=None):
        self._cancel_update_check_timer()
        if self._quitting or not self._auto_check_updates:
            return
        if delay_ms is None:
            delay_ms = update_check_delay_ms(self._last_update_check)
        # Tk after 的延迟过大（>~24 天）会溢出并变成 1ms 空转；统一限制范围
        max_delay = int(UPDATE_CHECK_INTERVAL_SECONDS * 1000)
        delay_ms = max(500, min(int(delay_ms), max_delay))
        try:
            self._update_check_timer_id = self.after(
                delay_ms, self._maybe_auto_update_check)
        except Exception:
            self._update_check_timer_id = None

    def _maybe_auto_update_check(self):
        self._update_check_timer_id = None
        if self._quitting or not self._auto_check_updates:
            return
        if self._update_installing:
            self._schedule_auto_update_check(60000)
            return
        if self._update_checking:
            self._schedule_auto_update_check(60000)
            return
        now = time.time()
        if (self._last_update_check > 0
                and self._last_update_check <= now + 300
                and now - self._last_update_check
                < UPDATE_CHECK_INTERVAL_SECONDS):
            self._schedule_auto_update_check()
            return
        self._start_update_check(manual=False)

    def _on_auto_update_changed(self):
        self._auto_check_updates = bool(self.switch_update.get())
        self._persist_update_state(auto_check_updates=self._auto_check_updates)
        if self._auto_check_updates:
            self._log("自动检查更新已开启（每天最多检查一次）")
            self._schedule_auto_update_check(1500)
        else:
            self._cancel_update_check_timer()
            self._log("自动检查更新已关闭")

    def _on_check_update_clicked(self):
        if self._update_installing:
            self._log("正在下载/安装更新，请稍候...")
            return
        if self._update_checking:
            self._log("正在检查更新，请稍候...")
            return
        self._start_update_check(manual=True)

    def _check_update_from_tray(self):
        """托盘“检查更新”：先恢复窗口，再复用界面的检查流程。"""
        self._restore_from_tray()
        pending = self._pending_update
        if pending is not None:
            self._pending_update = None
            self._cancel_pending_update_prompt()
            try:
                self._pending_update_timer_id = self.after(
                    300, lambda: self._show_update_prompt(pending))
            except Exception:
                pass
        else:
            try:
                self.after(350, self._on_check_update_clicked)
            except Exception:
                pass

    def _restore_update_button(self):
        try:
            self.btn_check_update.configure(state="normal", text="检查更新")
        except Exception:
            pass

    def _start_update_check(self, manual):
        if self._quitting or self._update_checking or self._update_installing:
            return
        self._cancel_update_check_timer()
        self._update_checking = True
        try:
            self.btn_check_update.configure(state="disabled", text="检查中...")
        except Exception:
            pass
        self._log("正在检查新版本..." if manual else "自动检查新版本...")

        def _run():
            try:
                if self._update_feed_url:
                    result = check_for_update(APP_VERSION, self._update_feed_url)
                else:
                    result = check_latest_release(APP_VERSION)
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            self.after(0, lambda: self._handle_update_result(result, manual))

        threading.Thread(
            target=_run, daemon=True, name="AUST-update-check").start()

    def _handle_update_result(self, result, manual):
        self._update_checking = False
        self._restore_update_button()
        if self._quitting:
            return
        # 无论成功失败都记录本次尝试时间，避免每次启动都重复请求 GitHub。
        self._last_update_check = int(time.time())
        self._persist_update_state(last_update_check=self._last_update_check)
        feed_error = str(result.get("feed_error") or "")
        if feed_error:
            self._log(f"更新源不可用，已回退 GitHub：{feed_error[:100]}")
        elif result.get("source") == "mirror":
            self._log("检查更新：使用阿里云更新源")
        if not result.get("ok"):
            error = str(result.get("error") or "未知错误")
            self._log(f"检查更新失败：{error}")
            if manual:
                messagebox.showwarning(
                    "检查更新",
                    f"检查更新失败：\n{error}\n\n"
                    "可以稍后重试，或手动访问 GitHub Releases 页面。",
                    parent=self)
            self._schedule_auto_update_check()
            return
        if result.get("tls_fallback"):
            self._log(
                "检查更新：当前网络/加速器替换了 HTTPS 证书，已降级读取版本信息；"
                "下载请通过浏览器访问 GitHub Release 页面")
        if result.get("update_available"):
            tag = str(result.get("tag") or f"v{result.get('latest', '?')}")
            if not manual and tag.lstrip("vV") == self._skipped_update_version.lstrip("vV"):
                self._pending_update = None
                self._log(f"自动检查更新：发现新版本 {tag}，此前已选择跳过")
                self._schedule_auto_update_check()
                return
            try:
                visible = (not self._hidden_to_tray
                           and self.state() == "normal")
            except Exception:
                visible = False
            if visible:
                self._pending_update = None
                self._show_update_prompt(result)
            else:
                self._pending_update = result
                self._notify_update_available(result)
        else:
            self._pending_update = None
            self._log(f"检查更新：当前已是最新版本 v{APP_VERSION}")
            if manual:
                messagebox.showinfo(
                    "检查更新",
                    f"当前已是最新版本 v{APP_VERSION}。",
                    parent=self)
        self._schedule_auto_update_check()

    def _notify_update_available(self, result):
        tag = str(result.get("tag") or f"v{result.get('latest', '?')}")
        self._log(f"自动检查更新：发现新版本 {tag}，打开主界面后可查看下载")
        icon = self._tray_icon
        if icon is not None:
            try:
                icon.notify(
                    f"发现新版本 {tag}，打开主界面查看下载。",
                    "AUST 校园网自动登录")
            except Exception:
                pass

    def _present_pending_update(self):
        self._pending_update_timer_id = None
        pending = self._pending_update
        if pending is None or self._quitting or self._update_installing:
            return
        try:
            visible = (not self._hidden_to_tray
                       and self.state() == "normal")
        except Exception:
            visible = False
        if not visible:
            return
        self._pending_update = None
        self._show_update_prompt(pending)

    def _show_update_prompt(self, result):
        tag = str(result.get("tag") or f"v{result.get('latest', '?')}")
        latest = str(result.get("latest") or tag.lstrip("vV"))
        notes = self._short_update_notes(result.get("release_notes"))
        can_auto = bool(
            getattr(sys, "frozen", False)
            and result.get("asset_url")
            and result.get("asset_sha256"))
        message = f"当前版本：v{APP_VERSION}\n最新版本：{latest}"
        if notes:
            message += f"\n\n更新内容：\n{notes}"
        if can_auto:
            yes_line = "是：立即下载并自动更新（保留配置，失败自动回滚）"
        elif getattr(sys, "frozen", False):
            yes_line = "是：打开发布页手动下载（缺少自动更新校验信息）"
        else:
            yes_line = "是：打开发布页手动下载（源码运行，无法自动替换）"
        message += (
            f"\n\n{yes_line}\n"
            "否：跳过此版本\n"
            "取消：稍后提醒")
        choice = messagebox.askyesnocancel("发现新版本", message, parent=self)
        if choice is True:
            if can_auto:
                self._begin_auto_update(result)
            else:
                if getattr(sys, "frozen", False):
                    self._log("当前 Release 缺少可用的 SHA256/下载地址，改为打开下载页面")
                else:
                    self._log("当前通过源码运行，无法自动替换，已打开下载页面")
                self._open_release_page(result)
        elif choice is False:
            self._skipped_update_version = tag
            self._persist_update_state(skipped_update_version=tag)
            self._log(f"已跳过新版本 {tag}（手动检查时仍会提示）")
        else:
            self._log(f"已稍后提醒新版本 {tag}")

    @staticmethod
    def _short_update_notes(notes):
        """更新弹窗只展示 3–4 条要点，完整说明留在发布页/CHANGELOG。"""
        lines = str(notes or "").splitlines()
        bullets = []
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("```"):
                continue
            if "http://" in line or "https://" in line:
                continue
            if line.startswith(("- ", "* ", "• ")):
                text = line[2:].strip()
            elif re.match(r"^\d+[.、)]\s*", line):
                text = re.sub(r"^\d+[.、)]\s*", "", line)
            else:
                continue
            text = text.replace("**", "").replace("`", "").strip()
            if len(text) >= 4:
                bullets.append(text)
            if len(bullets) >= 4:
                break
        if bullets:
            out = "\n".join(f"• {item}" for item in bullets)
            if len(out) > 360:
                out = out[:357].rstrip() + "…"
            return out
        plain = " ".join(
            line.strip() for line in lines
            if line.strip() and not line.strip().startswith("#")
            and "http://" not in line and "https://" not in line)
        plain = plain.replace("**", "").replace("`", "")
        return plain[:220].rstrip() + ("…" if len(plain) > 220 else "")

    def _open_release_page(self, result):
        tag = str(result.get("tag") or f"v{result.get('latest', '?')}")
        release_url = str(result.get("release_url") or RELEASES_PAGE)
        try:
            opened = bool(webbrowser.open(release_url))
        except Exception:
            opened = False
        if opened:
            self._log(f"已打开新版本 {tag} 的下载页面")
        else:
            self._log(f"打开浏览器失败，请手动访问：{release_url}")
        return opened

    def _cleanup_update_temp(self, paths):
        for key in ("payload", "helper"):
            path = paths.get(key)
            if not path:
                continue
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass

    def _fallback_manual_update(self, result, reason):
        self._update_installing = False
        self._restore_update_button()
        self._hide_update_banner()
        reason = self._friendly_update_reason(reason)
        url = self._manual_download_url(result)
        self._log(f"无法自动更新：{reason}；可改为手动下载")
        if self._quitting:
            return
        try:
            choice = messagebox.askyesno(
                "自动更新失败",
                f"自动更新未完成：\n\n{reason}\n\n"
                f"是否改为手动下载？\n浏览器将直接下载最新安装包：\n{url}",
                parent=self)
        except Exception:
            choice = False
        if choice:
            self._open_manual_download(result)

    @staticmethod
    def _friendly_update_reason(reason):
        text = str(reason or "未知错误").strip()
        markers = (
            "IncompleteRead", "Connection broken", "ChunkedEncodingError",
            "Connection aborted", "Connection reset", "RemoteDisconnected",
        )
        if any(marker in text for marker in markers):
            return "下载中断：网络连接不稳定，更新包未完整下载"
        return (text or "未知错误")[:400]

    @staticmethod
    def _manual_download_url(result):
        return str(
            result.get("asset_url") or result.get("release_url") or RELEASES_PAGE)

    def _open_manual_download(self, result):
        url = self._manual_download_url(result)
        try:
            opened = bool(webbrowser.open(url))
        except Exception:
            opened = False
        if opened:
            self._log(f"已打开手动下载：{url}")
        else:
            self._log(f"打开浏览器失败，请手动下载：{url}")
        return opened

    def _show_update_banner(self, text):
        """在主导航下方显示醒目的更新状态条（跨所有页签可见）。"""
        try:
            self._update_banner_label.configure(text=text)
            if not self._update_banner.winfo_ismapped():
                self._update_banner.pack(
                    fill="x", pady=(0, 8), before=self._tab_host)
            self.title("AUST 校园网自动登录 — 正在更新中…")
            self.update_idletasks()
        except Exception:
            pass

    def _hide_update_banner(self):
        try:
            if self._update_banner.winfo_ismapped():
                self._update_banner.pack_forget()
            self.title("AUST 校园网自动登录")
            self.update_idletasks()
        except Exception:
            pass

    def _begin_auto_update(self, result):
        """Download, verify, prepare helper, then exit so it can replace the exe."""
        if self._quitting or self._update_installing:
            return
        if not getattr(sys, "frozen", False):
            self._fallback_manual_update(result, "当前通过源码运行，无法替换源码文件")
            return
        asset_url = str(result.get("asset_url") or "")
        expected_sha = str(result.get("asset_sha256") or "")
        if not asset_url or not expected_sha:
            self._fallback_manual_update(result, "Release 缺少可用的下载地址或 SHA256 校验值")
            return
        paths = update_paths(sys.executable)
        target = paths["target"]
        payload = paths["payload"]
        helper = paths["helper"]
        log_path = paths["log"]
        if not target.lower().endswith(".exe") or not os.path.isfile(target):
            self._fallback_manual_update(result, "当前可执行文件路径异常")
            return
        try:
            for stale in (payload, helper, log_path):
                if os.path.exists(stale):
                    os.remove(stale)
            probe = target + ".update.probe"
            with open(probe, "wb") as handle:
                handle.write(b"probe")
            os.remove(probe)
        except OSError as exc:
            self._fallback_manual_update(
                result, f"程序目录不可写或存在未完成的更新文件（{exc}）")
            return

        self._update_installing = True
        self._cancel_update_check_timer()
        try:
            self.btn_check_update.configure(state="disabled", text="更新中...")
        except Exception:
            pass
        tag = str(result.get("tag") or f"v{result.get('latest', '?')}")
        size = result.get("asset_size") or 0
        size_note = f"（约 {size / (1024 * 1024):.1f}MB）" if size else ""
        self._show_update_banner(
            f"↻ 正在更新中 · 正在下载新版本 {tag}…，请勿关闭程序")
        self._log(f"开始自动更新 {tag}{size_note}：正在下载并校验 SHA256...")
        if result.get("tls_fallback"):
            self._log("提示：版本信息通过证书降级读取；更新包仍会强制校验 SHA256")

        progress_state = {"last": -1, "banner": -1}

        def _progress(done, total):
            if total <= 0:
                return
            pct = int(done * 100 / total)
            if pct >= progress_state["banner"]:
                progress_state["banner"] = pct
                banner_text = (
                    f"↻ 正在更新中 · 正在下载新版本 {tag}"
                    f"（{min(99, pct)}%），请勿关闭程序")
                self._post_to_ui(
                    lambda m=banner_text: self._show_update_banner(m))
            if pct >= progress_state["last"] + 25:
                progress_state["last"] = pct
                text = f"更新下载中… {min(99, pct)}%"
                self._post_to_ui(lambda m=text: self._log(m))

        def _run():
            try:
                allowed = None
                prefix = result.get("allowed_asset_prefix")
                if result.get("source") == "mirror" and prefix:
                    allowed = [str(prefix)]
                download = download_update_asset(
                    asset_url, payload, expected_sha, progress_cb=_progress,
                    allowed_prefixes=allowed)
                if not download.get("ok"):
                    raise RuntimeError(download.get("error") or "更新包下载失败")
                self._post_to_ui(
                    lambda: self._show_update_banner(
                        f"↻ 正在更新中 · 正在校验并准备新版本 {tag}…，请勿关闭程序"))
                shutil.copy2(payload, helper)
                digest = hashlib.sha256()
                with open(helper, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(chunk)
                if digest.hexdigest() != download.get("sha256"):
                    raise RuntimeError("更新辅助文件校验失败")
                info = dict(result)
                info["asset_sha256"] = download.get("sha256")
                info["download_tls_fallback"] = bool(download.get("tls_fallback"))
                self._post_to_ui(
                    lambda: self._handle_update_prepared(info, paths))
            except Exception as exc:
                error = str(exc)
                self._post_to_ui(
                    lambda: self._handle_update_install_error(result, error))

        threading.Thread(
            target=_run, daemon=True, name="AUST-update-install").start()

    def _handle_update_install_error(self, result, error):
        if self._quitting:
            return
        paths = update_paths(sys.executable)
        self._cleanup_update_temp(paths)
        self._fallback_manual_update(result, error)
        self._schedule_auto_update_check()

    def _handle_update_prepared(self, result, paths):
        if self._quitting:
            self._cleanup_update_temp(paths)
            return
        tag = str(result.get("tag") or f"v{result.get('latest', '?')}")
        self._show_update_banner(
            f"↻ 正在更新中 · 即将退出并替换为新版本 {tag}，请稍候…")
        if result.get("download_tls_fallback"):
            self._log(
                "注意：更新包下载时 HTTPS 证书校验失败，已降级下载并通过 SHA256 校验")
        target = paths["target"]
        helper = paths["helper"]
        payload = paths["payload"]
        expected_sha = str(result.get("asset_sha256") or "")
        command = [
            helper,
            "--apply-update",
            "--update-old-pid", str(os.getpid()),
            "--update-target", target,
            "--update-payload", payload,
            "--update-sha256", expected_sha,
        ]
        try:
            subprocess.Popen(
                command, cwd=os.path.dirname(target), close_fds=True)
        except Exception as exc:
            self._handle_update_install_error(
                result, f"启动更新辅助程序失败：{exc}")
            return
        self._log(
            "更新包下载与校验完成，更新辅助程序已启动；"
            "正在退出旧版本以完成替换...")
        self._log(
            "替换成功后会自动启动新版本；config.json 与账号配置保留，"
            f"旧版优先备份为 {os.path.basename(paths['backup'])}；"
            "如程序目录不允许写备份，会自动改存备用位置或跳过备份")
        self._quitting = True
        self._cancel_update_check_timer()
        self._cancel_pending_update_prompt()
        try:
            self.after(180, self.destroy)
        except Exception:
            self.destroy()

    def _center_window(self):
        if center_window_native(self, offset_y=0):
            return
        try:
            self.update_idletasks()
            width = self.winfo_width()
            height = self.winfo_height()
            x = max(0, (self.winfo_screenwidth() - width) // 2)
            y = max(0, (self.winfo_screenheight() - height) // 2 - 18)
            self.geometry(f"+{x}+{y}")
        except Exception:
            pass

    def destroy(self):
        """窗口关闭时清理"""
        self._quitting = True
        try:
            if link_boost.is_boost_enabled():
                link_boost.disable_boost()
        except Exception:
            pass
        try:
            self._fx_timer_res.release()
        except Exception:
            pass
        self._stop_tray_icon()
        if self._monitor_timer_id:
            try:
                self.after_cancel(self._monitor_timer_id)
            except Exception:
                pass
            self._monitor_timer_id = None
        if self._interval_apply_timer_id:
            try:
                self.after_cancel(self._interval_apply_timer_id)
            except Exception:
                pass
            self._interval_apply_timer_id = None
        if self._update_check_timer_id:
            try:
                self.after_cancel(self._update_check_timer_id)
            except Exception:
                pass
            self._update_check_timer_id = None
        if self._pending_update_timer_id:
            try:
                self.after_cancel(self._pending_update_timer_id)
            except Exception:
                pass
            self._pending_update_timer_id = None
        if self._hud is not None:
            try:
                self._hud.destroy()
            except Exception:
                pass
            self._hud = None
        if self._check_timer_id:
            self.after_cancel(self._check_timer_id)
        if self._auto_save_timer_id:
            self.after_cancel(self._auto_save_timer_id)
        if self._auto_retry_timer_id:
            self.after_cancel(self._auto_retry_timer_id)
        if self._startup_retry_timer_id:
            try:
                self.after_cancel(self._startup_retry_timer_id)
            except Exception:
                pass
            self._startup_retry_timer_id = None
        if self._pending_timer_id:
            try:
                self.after_cancel(self._pending_timer_id)
            except Exception:
                pass
        if self._fx_timer_id:
            try:
                self.after_cancel(self._fx_timer_id)
            except Exception:
                pass
        super().destroy()

    def _check_network_once(self):
        """启动时检测外网是否可访问（后台线程，避免阻塞 UI）"""
        self._network_probe_active = True
        self._set_status("检测中...", "#FFA500")

        def _run():
            try:
                logged_in, logs = self._probe_network()
            except Exception as e:
                logged_in, logs = False, [f"检测出错: {str(e)[:80]}"]
            self.after(0, lambda: self._handle_startup_probe(logged_in, logs))

        threading.Thread(target=_run, daemon=True).start()

    def _cancel_startup_retry(self, reset=True):
        timer = self._startup_retry_timer_id
        self._startup_retry_timer_id = None
        if timer:
            try:
                self.after_cancel(timer)
            except Exception:
                pass
        if reset:
            self._startup_retry_count = 0

    def _retry_startup_probe(self):
        self._startup_retry_timer_id = None
        if (self._quitting or self._is_logged_in
                or self._manual_action_started or self._busy):
            return
        if self._monitor_is_active() and not self._monitor_window_is_open():
            self._cancel_startup_retry(reset=True)
            self._schedule_monitor()
            return
        self._log("启动检测：网络状态可能已变化，重新检测...")
        self._check_network_once()

    def _schedule_startup_retry(self):
        """开机网络未就绪时，按短间隔重新探测；超时后交给后台监测/手动。"""
        if self._quitting or self._is_logged_in or self._manual_action_started:
            return False
        delays = _STARTUP_RETRY_DELAYS_MS
        if self._startup_retry_count >= len(delays):
            self._startup_retry_count = 0
            if self._monitor_is_active():
                self._log("启动检测：等待网络就绪超时，转入后台监测继续尝试")
                self._schedule_monitor(_MONITOR_FAST_MS)
            else:
                self._log("启动检测：等待网络就绪超时，跳过自动登录；可稍后手动登录")
            return False
        delay = delays[self._startup_retry_count]
        self._startup_retry_count += 1
        self._set_status("等待网络...", "#FFA500")
        self._log(
            f"启动检测：尚未确认校园网/网络未就绪，{max(1, delay // 1000)} 秒后重新检测"
            f"（{self._startup_retry_count}/{len(delays)}）")
        self._startup_retry_timer_id = self.after(
            delay, self._retry_startup_probe)
        return True

    def _logs_indicate_non_campus_online(self, logs):
        for line in logs or []:
            if "外网可访问，但未检测到校园网门户" in line:
                return True
        return False

    def _handle_startup_probe(self, logged_in: bool, logs: list):
        """启动探测完成后：已在线则跳过自动登录，否则尝试自动登录。"""
        self._network_probe_active = False
        # 启动探测最多可能持续十几秒；如果期间用户已经手动登录/刷新，
        # 不要把过期的探测结果覆盖到更新的状态上。
        if self._manual_action_started or self._busy or self._is_logged_in:
            self._cancel_startup_retry(reset=True)
            self._log("启动探测完成，但期间已有手动操作或在线状态，跳过过期结果")
            if self._monitor_is_active():
                self._schedule_monitor(_MONITOR_QUICK_RETRY_MS)
            return
        campus_hint = self._logs_indicate_campus_portal(logs)
        self._apply_network_state(
            logged_in, logs,
            non_campus=self._logs_indicate_non_campus(logs))
        if logged_in:
            self._cancel_startup_retry(reset=True)
            self._log("启动检测：已确认在校园网且在线，跳过自动登录")
            if self._monitor_is_active():
                self._monitor_failures = 0
                self._monitor_ghost_streak = 0
                self._schedule_monitor()
            return
        if not campus_hint:
            # 开机阶段 Wi-Fi/DHCP/门户可能尚未就绪：外网不可用时短暂重试，
            # 等网络起来后再确认是否校园网；非校园网在线只额外确认一次。
            if self._monitor_is_active() and not self._monitor_window_is_open():
                self._cancel_startup_retry(reset=True)
                self._log("启动检测：当前不在监测时段，等待监测时段再检测")
                self._schedule_monitor()
                return
            non_campus_online = self._logs_indicate_non_campus_online(logs)
            if (not non_campus_online) or self._startup_retry_count == 0:
                if self._schedule_startup_retry():
                    return
                # 重试次数用完：已记录超时/转入监测或停止自动登录
                if self._monitor_is_active() or self._quitting:
                    return
                return
            # 确认是非校园网（外网正常但门户不可达）：不自动发登录请求。
            if self._monitor_is_active():
                self._log("启动检测：未检测到校园网门户，后台监测将等待校园网连接")
                self._schedule_monitor()
            else:
                self._log("启动检测：未检测到校园网门户（可能未连接校园网），跳过自动登录")
            return
        self._cancel_startup_retry(reset=True)
        if self._monitor_is_active():
            self._log("启动检测：当前未登录，后台监测将自动尝试登录")
            self._schedule_monitor(_MONITOR_FAST_MS)
            return
        self._auto_login_on_startup()

    def _probe_network(self):
        """
        检测外网是否可访问（纯网络 I/O，必须在后台线程执行）。
        依次尝试多个外网站点，若响应内容被校园网门户劫持则判定为未登录。
        返回 (logged_in, logs)。
        """
        cfg = load_config()
        server = cfg.get("server", "")
        if cfg.get("isp") == "student_free":
            status = check_portal_online(server)
            logs = ["校内免费资源模式：查询校内认证状态（chkstatus）"]
            if status.get("online") is True:
                logs.append("  chkstatus → 已在线")
                logs.append("  校园门户可达 → 已确认在校园网")
                return True, logs
            if status.get("online") is False:
                logs.append(f"  chkstatus → 未在线（result={status.get('result')}）")
            else:
                logs.append(f"  chkstatus → 无法确认：{status.get('error', '')}")
            if status.get("campus") is False:
                logs.append("  未检测到校园网门户（当前可能不是校园网）")
            return False, logs

        portal_keywords = [
            "10.255.0.19", "Dr.COM", "请输入账号", "登录密码",
            "教职工请选择", "学生请选择", "运营商出口登录",
        ]

        test_urls = [
            "http://www.baidu.com",
            "http://www.qq.com",
            "http://www.bilibili.com",
        ]

        logs = []
        saw_campus_hijack = False
        for url in test_urls:
            ok, content = _fetch_http_bounded(url, timeout=4, hard_timeout=5)
            if not ok:
                logs.append(f"  {url} → 连接失败")
                continue

            # 判断是否是校园网门户劫持页面
            if any(kw in content for kw in portal_keywords):
                strong = any(
                    kw in content for kw in ("10.255.0.19", "Dr.COM"))
                saw_campus_hijack = True
                logs.append(
                    f"  {url} → 被劫持到{'校园网' if strong else ''}门户页")
                continue

            logs.append(f"  {url} → 可访问")
            # 外网可访问不等于已登录校园网：必须确认当前确实接入了
            # AUST 门户（10.255.0.19），否则可能只是家庭 Wi-Fi/热点。
            if detect_campus_portal(server, timeout=1.5):
                logs.append("  校园门户可达 → 已确认在校园网")
                return True, logs
            logs.append(
                "  外网可访问，但未检测到校园网门户（当前可能不是校园网）")
            return False, logs

        if not saw_campus_hijack:
            logs.append("  未检测到校园网门户（当前可能不是校园网）")
        return False, logs

    def _apply_network_state(self, logged_in: bool, logs: list,
                             non_campus: bool = False):
        """在 UI 线程应用网络检测结果（只更新状态和日志，不碰按钮）"""
        try:
            free_mode = load_config().get("isp") == "student_free"
        except Exception:
            free_mode = False
        non_campus = bool(
            non_campus or self._logs_indicate_non_campus(logs))
        for line in logs:
            self._log(line)
        if logged_in:
            self._is_logged_in = True
            self._connection_state = "online"
            self._monitor_seen_online = True
            self._set_status("已登录 ✓", "#2CC985")
            self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
            self._log("→ 校内认证在线，免费资源已连接" if free_mode
                      else "→ 外网正常，校园网已连接")
        elif non_campus:
            self._is_logged_in = False
            self._connection_state = "offline"
            self._set_status("未连接校园网", "gray")
            self._log("→ 未检测到校园网门户，当前可能不是校园网")
        else:
            self._is_logged_in = False
            self._connection_state = "offline"
            self._set_status("未登录", "gray")
            self._log("→ 校内认证离线，未连接校园网" if free_mode
                      else "→ 外网不可访问或被劫持，未登录校园网")

    def _on_refresh(self):
        """刷新按钮：检测外网是否可以访问（后台线程，避免阻塞 UI）"""
        self._manual_action_started = True
        self._cancel_startup_retry(reset=True)
        if self._diag_mode:
            self._diag_wrap_refresh()
            return
        if self._busy:
            return  # 已有操作在进行，忽略本次刷新
        self._monitor_epoch += 1
        self._cancel_monitor_timer()
        self._auto_retry_count = 0
        self._cancel_auto_retry()

        self._current_op = "refresh"
        self._set_buttons_enabled(False)
        self.btn_refresh.configure(text="检测中")
        self._set_status("检测中...", "#FFA500")
        self._log("正在检测外网...")
        self.update_idletasks()

        def _run():
            try:
                logged_in, logs = self._probe_network()
            except Exception as e:
                logged_in, logs = False, [f"检测出错: {str(e)[:80]}"]
            self.after(0, lambda: self._finish_network_check(logged_in, logs))

        threading.Thread(target=_run, daemon=True).start()

    def _finish_network_check(self, logged_in: bool, logs: list):
        """刷新完成：应用结果并恢复按钮"""
        self._apply_network_state(logged_in, logs)
        self._set_buttons_enabled(True)
        self.btn_refresh.configure(text="刷新")
        if self._monitor_is_active():
            if logged_in:
                self._monitor_failures = 0
                self._monitor_ghost_streak = 0
                self._schedule_monitor()
            else:
                self._schedule_monitor(_MONITOR_FAST_MS)

    # ==================== 构建界面 ====================

    def _raw(self, key):
        pair = _PALETTE.get(key)
        if isinstance(pair, tuple):
            return pair[0] if self._theme == "light" else pair[1]
        return pair or "#000000"

    def _build_ui(self):
        self.configure(fg_color=_PALETTE["bg"])

        shell = ctk.CTkFrame(self, fg_color=_PALETTE["bg"])
        shell.pack(fill="both", expand=True, padx=16, pady=(12, 14))

        # ---- HUD masthead (Canvas; echoes the boot splash) ----
        self._hud_band = tk.Canvas(
            shell, height=70, highlightthickness=0, bd=0, bg=self._raw("bg"))
        self._hud_band.pack(fill="x", pady=(0, 8))
        self._hud_band.bind("<Configure>", lambda event: self._draw_hud_band())
        self._draw_hud_band()

        # ---- tabs + theme switch ----
        nav = ctk.CTkFrame(shell, fg_color=_PALETTE["bg"])
        nav.pack(fill="x", pady=(0, 8))
        self.tab_buttons = {}
        tab_widths = {"登录": 106, "配置": 106, "断网诊断": 124, "联机增强": 124}
        for name, index in (("登录", "01"), ("配置", "02"),
                            ("断网诊断", "03"), ("联机增强", "04")):
            button = HudButton(
                nav, colors=self._raw, bg_key="bg",
                text=f"{index} / {name}", width=tab_widths[name],
                height=50,
                shape="tab", variant="tab", font_size=13,
                command=lambda value=name: self._select_tab(value))
            button.pack(side="left", padx=(0, 6))
            self.tab_buttons[name] = button
        self.btn_theme = HudButton(
            nav, colors=self._raw, bg_key="bg",
            text=("☾ 深色" if self._theme == "light" else "☀ 暖白"),
            width=92, height=44, shape="slant", variant="outline", font_size=12,
            command=self._toggle_theme)
        self.btn_theme.pack(side="right")

        # ---- global update banner (hidden unless an update is running) ----
        self._update_banner = ctk.CTkFrame(
            shell, fg_color=("#f7e8c8", "#2c2417"), corner_radius=2,
            border_width=1, border_color=("#b38a4d", "#d8b67e"))
        self._update_banner_label = ctk.CTkLabel(
            self._update_banner, text="", anchor="w", justify="left",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=("#5c3f0d", "#ffe0a3"), wraplength=560)
        self._update_banner_label.pack(fill="x", padx=12, pady=8)

        # ---- content surface ----
        self._tab_host = ctk.CTkFrame(
            shell, fg_color=_PALETTE["surface"], corner_radius=3,
            border_width=1, border_color=_PALETTE["line"])
        self._tab_host.pack(fill="both", expand=True)
        self.tab_login = ctk.CTkFrame(self._tab_host, fg_color=_PALETTE["surface"])
        self.tab_config = ctk.CTkFrame(self._tab_host, fg_color=_PALETTE["surface"])
        self.tab_netdiag = ctk.CTkFrame(self._tab_host, fg_color=_PALETTE["surface"])
        self.tab_linkboost = ctk.CTkFrame(self._tab_host, fg_color=_PALETTE["surface"])
        self.tabview = _TabFacade(self)

        self._build_login_tab()
        self._build_config_tab()
        self._build_netdiag_tab()
        self._build_linkboost_tab()
        self._select_tab("登录")

    def _build_login_tab(self):
        wrap = ctk.CTkFrame(self.tab_login, fg_color=_PALETTE["surface"])
        wrap.pack(fill="both", expand=True, padx=16, pady=(14, 14))

        status_card = ctk.CTkFrame(
            wrap, fg_color=_PALETTE["surface_2"], corner_radius=2,
            border_width=1, border_color=_PALETTE["line_soft"])
        status_card.pack(fill="x", pady=(0, 6))

        self._activity_bar = HudActivityBar(
            wrap, colors=self._raw, bg_key="surface", height=18)
        self._activity_bar.pack(fill="x", pady=(0, 10))

        left = ctk.CTkFrame(status_card, fg_color=_PALETTE["surface_2"])
        left.pack(side="left", fill="y", padx=(14, 8), pady=10)
        ctk.CTkLabel(
            left, text="// CONNECTION STATUS", anchor="w",
            font=ctk.CTkFont(family="Consolas", size=8),
            text_color=_PALETTE["metal"]).pack(anchor="w")
        status_row = ctk.CTkFrame(left, fg_color=_PALETTE["surface_2"])
        status_row.pack(anchor="w", pady=(2, 0))
        self.lbl_status_dot = HudPulse(
            status_row, colors=self._raw, theme_getter=lambda: self._theme,
            bg_key="surface_2", size=16, color=_STATUS_COLORS["gray"])
        self.lbl_status_dot.pack(side="left", padx=(0, 6))
        self._pulse_widgets.append(self.lbl_status_dot)
        self.lbl_status = ctk.CTkLabel(
            status_row, text="未登录", text_color=_STATUS_COLORS["gray"],
            font=ctk.CTkFont(size=17, weight="bold"))
        self.lbl_status.pack(side="left")

        right = ctk.CTkFrame(status_card, fg_color=_PALETTE["surface_2"])
        right.pack(side="right", padx=(6, 12), pady=8)
        last_row = ctk.CTkFrame(right, fg_color=_PALETTE["surface_2"])
        last_row.pack(anchor="e", pady=(0, 7))
        ctk.CTkLabel(
            last_row, text="上次", font=ctk.CTkFont(size=10),
            text_color=_PALETTE["faint"]).pack(side="left", padx=(0, 6))
        self.lbl_last = ctk.CTkLabel(
            last_row, text="--", font=ctk.CTkFont(family="Consolas", size=10),
            text_color=_PALETTE["text_soft"])
        self.lbl_last.pack(side="left")

        tool_row = ctk.CTkFrame(right, fg_color=_PALETTE["surface_2"])
        tool_row.pack(anchor="e")
        self.lbl_diag = ctk.CTkLabel(
            tool_row, text="", text_color=_PALETTE["danger"],
            font=ctk.CTkFont(size=10, weight="bold"))
        self.lbl_diag.pack(side="left", padx=(0, 6))
        self.btn_diag = HudButton(
            tool_row, colors=self._raw, bg_key="surface_2",
            text="诊断", width=88, height=40, shape="mini", variant="ghost",
            font_size=12,
            command=self._toggle_diag_mode)
        self.btn_diag.pack(side="left", padx=(0, 6))
        self.btn_refresh = HudButton(
            tool_row, colors=self._raw, bg_key="surface_2",
            text="刷新", width=78, height=40, shape="mini", variant="ghost",
            font_size=12,
            command=self._on_refresh)
        self.btn_refresh.pack(side="left")

        # ---- primary actions ----
        actions = ctk.CTkFrame(wrap, fg_color=_PALETTE["surface"])
        actions.pack(fill="x", pady=(0, 8))
        actions.grid_columnconfigure(0, weight=1)
        actions.grid_columnconfigure(1, weight=1)

        self.btn_login = HudButton(
            actions, colors=self._raw, bg_key="surface",
            text="▸  一键登录", height=64, shape="chamfer", variant="primary",
            font_size=16, cut=16, command=self._on_login)
        self.btn_login.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.btn_logout = HudButton(
            actions, colors=self._raw, bg_key="surface",
            text="×  一键注销", height=64, shape="chamfer_alt", variant="danger",
            font_size=16, cut=16, command=self._on_logout)
        self.btn_logout.grid(row=0, column=1, sticky="ew", padx=(6, 0))

        self.btn_reconnect = HudButton(
            wrap, colors=self._raw, bg_key="surface",
            text="↻  强制重连", height=52, shape="slant", variant="outline",
            font_size=13, cut=12, command=self._on_reconnect)
        self.btn_reconnect.pack(fill="x", pady=(0, 12))

        # ---- terminal log ----
        log_head = ctk.CTkFrame(wrap, fg_color=_PALETTE["surface"])
        log_head.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(
            log_head, text="//", anchor="w",
            font=ctk.CTkFont(family="Consolas", size=10, weight="bold"),
            text_color=_PALETTE["metal"]).pack(side="left", padx=(0, 6))
        ctk.CTkLabel(
            log_head, text="运行日志", anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=_PALETTE["text"]).pack(side="left")
        log_pulse = HudPulse(
            log_head, colors=self._raw, theme_getter=lambda: self._theme,
            bg_key="surface", size=9, color=_STATUS_COLORS["#2CC985"])
        log_pulse.pack(side="right", padx=(6, 0), pady=(4, 0))
        self._pulse_widgets.append(log_pulse)
        ctk.CTkLabel(
            log_head, text="SESSION LOG", anchor="e",
            font=ctk.CTkFont(family="Consolas", size=8),
            text_color=_PALETTE["faint"]).pack(side="right", pady=(2, 0))

        self.log_text = ctk.CTkTextbox(
            wrap, height=170, corner_radius=2, border_width=1,
            border_color=_PALETTE["console_border"],
            fg_color=_PALETTE["console_bg"], text_color=_PALETTE["console_text"],
        scrollbar_button_color=_PALETTE["scroll"],
        scrollbar_button_hover_color=_PALETTE["scroll_hover"],
        font=ctk.CTkFont(family="Consolas", size=14))
        self.log_text.pack(fill="both", expand=True)
        self._log("程序已启动，请先配置账号信息。")

    def _build_config_tab(self):
        wrap = ctk.CTkFrame(self.tab_config, fg_color=_PALETTE["surface"])
        wrap.pack(fill="both", expand=True, padx=16, pady=(12, 10))

        head = ctk.CTkFrame(wrap, fg_color=_PALETTE["surface"])
        head.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(
            head, text="登录配置", anchor="w",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=_PALETTE["text"]).pack(side="left")
        ctk.CTkLabel(
            head, text="LOCAL PROFILE", anchor="w",
            font=ctk.CTkFont(family="Consolas", size=8),
            text_color=_PALETTE["faint"]).pack(side="left", padx=(10, 0), pady=(4, 0))
        self.btn_save = HudButton(
            head, colors=self._raw, bg_key="surface",
            text="▣  保存配置", width=126, height=42, shape="chamfer",
            variant="primary", font_size=12, command=self._on_save)
        self.btn_save.pack(side="right")

        form = ctk.CTkFrame(
            wrap, fg_color=_PALETTE["surface_2"], corner_radius=2,
            border_width=1, border_color=_PALETTE["line_soft"])
        form.pack(fill="x")
        form.grid_columnconfigure(1, weight=1)

        label_style = ctk.CTkFont(size=11)
        field_style = dict(
            height=40, corner_radius=2, border_width=1,
            fg_color=_PALETTE["field"], border_color=_PALETTE["field_border"],
            text_color=_PALETTE["text"], placeholder_text_color=_PALETTE["faint"],
            font=ctk.CTkFont(size=12))

        ctk.CTkLabel(form, text="账号", anchor="w", font=label_style,
                     text_color=_PALETTE["muted"]).grid(
            row=0, column=0, sticky="w", padx=(14, 8), pady=(8, 4))
        self.entry_user = ctk.CTkEntry(
            form, placeholder_text="请输入校园网账号", **field_style)
        self.entry_user.grid(row=0, column=1, sticky="ew", padx=(0, 14), pady=(8, 4))
        self.entry_user.bind("<KeyRelease>", lambda e: self._schedule_auto_save())

        ctk.CTkLabel(form, text="密码", anchor="w", font=label_style,
                     text_color=_PALETTE["muted"]).grid(
            row=1, column=0, sticky="w", padx=(14, 8), pady=4)
        pw_frame = ctk.CTkFrame(form, fg_color=_PALETTE["surface_2"])
        pw_frame.grid(row=1, column=1, sticky="ew", padx=(0, 14), pady=4)
        pw_frame.grid_columnconfigure(0, weight=1)
        self.entry_pw = ctk.CTkEntry(
            pw_frame, placeholder_text="请输入密码", show="●", **field_style)
        self.entry_pw.grid(row=0, column=0, sticky="ew")
        self.entry_pw.bind("<KeyRelease>", lambda e: self._schedule_auto_save())
        self.btn_toggle_pw = HudButton(
            pw_frame, colors=self._raw, bg_key="surface_2",
            text="显示", width=64, height=42, shape="mini", variant="ghost",
            font_size=12,
            command=self._toggle_password)
        self.btn_toggle_pw.grid(row=0, column=1, padx=(6, 0))

        ctk.CTkLabel(form, text="运营商", anchor="w", font=label_style,
                     text_color=_PALETTE["muted"]).grid(
            row=2, column=0, sticky="w", padx=(14, 8), pady=4)
        self.combo_isp = ctk.CTkComboBox(
            form, values=list(ISP_LABELS.values()),
            height=36, corner_radius=2, border_width=1,
            fg_color=_PALETTE["field"], border_color=_PALETTE["field_border"],
            button_color=_PALETTE["field"], button_hover_color=_PALETTE["ghost_hover"],
            dropdown_fg_color=_PALETTE["surface"],
            dropdown_hover_color=_PALETTE["tab_hover"],
            dropdown_text_color=_PALETTE["text"], text_color=_PALETTE["text"],
            font=ctk.CTkFont(size=12), dropdown_font=ctk.CTkFont(size=11),
            command=lambda _: self._schedule_auto_save())
        self.combo_isp.grid(row=2, column=1, sticky="ew", padx=(0, 14), pady=4)

        ctk.CTkLabel(form, text="服务器", anchor="w", font=label_style,
                     text_color=_PALETTE["muted"]).grid(
            row=3, column=0, sticky="w", padx=(14, 8), pady=4)
        self.entry_server = ctk.CTkEntry(
            form, placeholder_text="10.255.0.19", **field_style)
        self.entry_server.grid(row=3, column=1, sticky="ew", padx=(0, 14), pady=4)
        self.entry_server.bind("<KeyRelease>", lambda e: self._schedule_auto_save())

        switch_style = dict(
            switch_width=44, switch_height=22, corner_radius=11,
            fg_color=("#c9c1b2", "#333b46"),
            progress_color=("#8f6b32", "#d8b67e"),
            button_color=("#f8f4ec", "#f2eee6"),
            button_hover_color=("#ffffff", "#ffffff"),
            text_color=_PALETTE["text_soft"], font=ctk.CTkFont(size=12))
        update_switch_style = dict(
            switch_width=38, switch_height=20, corner_radius=10,
            fg_color=("#c9c1b2", "#333b46"),
            progress_color=("#8f6b32", "#d8b67e"),
            button_color=("#f8f4ec", "#f2eee6"),
            button_hover_color=("#ffffff", "#ffffff"),
            text_color=_PALETTE["text_soft"], font=ctk.CTkFont(size=10))

        self.switch_auto = ctk.CTkSwitch(
            form, text="开机自动启动本程序",
            command=self._on_auto_start_changed, **switch_style)
        self.switch_auto.grid(row=4, column=0, columnspan=2, sticky="w",
                              padx=14, pady=(8, 2))

        self.switch_silent = ctk.CTkSwitch(
            form, text="开机自启动不显示此窗口",
            command=self._on_silent_start_changed, **switch_style)
        self.switch_silent.grid(row=5, column=0, columnspan=2, sticky="w",
                                padx=14, pady=(0, 0))

        self.lbl_silent_hint = ctk.CTkLabel(
            form,
            text="开启后，开机自启动只自动登录校园网，不显示此窗口",
            text_color=_PALETTE["faint"], font=ctk.CTkFont(size=10),
            anchor="w", justify="left", wraplength=480)
        self.lbl_silent_hint.grid(row=6, column=0, columnspan=2, sticky="w",
                                  padx=14, pady=(2, 2))

        monitor_row = ctk.CTkFrame(form, fg_color=_PALETTE["surface_2"])
        monitor_row.grid(row=7, column=0, columnspan=2, sticky="w",
                         padx=14, pady=(6, 2))
        self.switch_monitor = ctk.CTkSwitch(
            monitor_row, text="后台持续监测（断线自动登录）",
            command=self._on_monitor_changed, **switch_style)
        self.switch_monitor.pack(side="left")
        ctk.CTkLabel(
            monitor_row, text="检测间隔", font=ctk.CTkFont(size=10),
            text_color=_PALETTE["muted"]).pack(side="left", padx=(16, 4))
        self.entry_interval = ctk.CTkEntry(
            monitor_row, width=62, justify="center",
            **{**field_style, "height": 34})
        self.entry_interval.pack(side="left")
        self.entry_interval.bind("<KeyRelease>", self._on_interval_changed)
        self.entry_interval.bind("<Return>", self._on_interval_commit)
        self.entry_interval.bind("<FocusOut>", self._on_interval_commit)
        ctk.CTkLabel(
            monitor_row, text="秒（5–3600）", font=ctk.CTkFont(size=10),
            text_color=_PALETTE["faint"]).pack(side="left", padx=(4, 0))

        self.lbl_monitor_hint = ctk.CTkLabel(
            form,
            text="定时检测网络；断线自动登录，幽灵会话自动重连；手动注销后暂停自动重连",
            text_color=_PALETTE["faint"], font=ctk.CTkFont(size=10),
            anchor="w", justify="left", wraplength=480)
        self.lbl_monitor_hint.grid(row=8, column=0, columnspan=2, sticky="w",
                                   padx=14, pady=(2, 2))

        time_combo_style = dict(
            height=34, width=88, corner_radius=2, border_width=1,
            fg_color=_PALETTE["field"], border_color=_PALETTE["field_border"],
            button_color=_PALETTE["field"], button_hover_color=_PALETTE["ghost_hover"],
            dropdown_fg_color=_PALETTE["surface"],
            dropdown_hover_color=_PALETTE["tab_hover"],
            dropdown_text_color=_PALETTE["text"], text_color=_PALETTE["text"],
            font=ctk.CTkFont(size=11), dropdown_font=ctk.CTkFont(size=10))

        schedule_frame = ctk.CTkFrame(form, fg_color=_PALETTE["surface_2"])
        schedule_frame.grid(row=9, column=0, columnspan=2, sticky="w",
                            padx=14, pady=(2, 0))
        self.switch_schedule = ctk.CTkSwitch(
            schedule_frame, text="仅指定时段监测",
            command=self._on_schedule_changed, **switch_style)
        self.switch_schedule.pack(side="left")
        ctk.CTkLabel(
            schedule_frame, text="从", font=ctk.CTkFont(size=10),
            text_color=_PALETTE["muted"]).pack(side="left", padx=(12, 4))
        self.combo_start = ctk.CTkComboBox(
            schedule_frame, values=_TIME_OPTIONS,
            command=lambda _: self._on_schedule_changed(),
            **time_combo_style)
        self.combo_start.pack(side="left")
        ctk.CTkLabel(
            schedule_frame, text="到", font=ctk.CTkFont(size=10),
            text_color=_PALETTE["muted"]).pack(side="left", padx=(8, 4))
        self.combo_end = ctk.CTkComboBox(
            schedule_frame, values=_TIME_OPTIONS,
            command=lambda _: self._on_schedule_changed(),
            **time_combo_style)
        self.combo_end.pack(side="left")

        guard_row = ctk.CTkFrame(form, fg_color=_PALETTE["surface_2"])
        guard_row.grid(row=10, column=0, columnspan=2, sticky="w",
                       padx=14, pady=(4, 4))
        self.switch_guard = ctk.CTkSwitch(
            guard_row, text="外部注销保护（最近有键鼠操作时暂停自动重连）",
            command=self._on_guard_changed, **switch_style)
        self.switch_guard.pack(side="left")
        self.switch_close = ctk.CTkSwitch(
            guard_row, text="关闭窗口时最小化",
            command=self._on_close_minimize_changed, **switch_style)
        self.switch_close.pack(side="left", padx=(18, 0))

        footer = ctk.CTkFrame(wrap, fg_color=_PALETTE["surface"])
        footer.pack(fill="x", pady=(4, 0))
        ctk.CTkLabel(
            footer, text="▣  密码仅保存在本地 config.json 中",
            font=ctk.CTkFont(size=10), text_color=_PALETTE["faint"]).pack(side="left")
        self.btn_check_update = HudButton(
            footer, colors=self._raw, bg_key="surface",
            text="检查更新", width=94, height=40, shape="mini",
            variant="ghost", font_size=11,
            command=self._on_check_update_clicked)
        self.btn_check_update.pack(side="right")
        self.switch_update = ctk.CTkSwitch(
            footer, text="自动检查更新",
            command=self._on_auto_update_changed,
            **update_switch_style)
        self.switch_update.pack(side="right", padx=(0, 10))
        self.lbl_version = ctk.CTkLabel(
            footer, text=f"v{APP_VERSION}",
            font=ctk.CTkFont(family="Consolas", size=9),
            text_color=_PALETTE["faint"])
        self.lbl_version.pack(side="right", padx=(0, 8))

    def _build_netdiag_tab(self):
        wrap = ctk.CTkFrame(self.tab_netdiag, fg_color=_PALETTE["surface"])
        wrap.pack(fill="both", expand=True, padx=16, pady=(12, 10))

        head = ctk.CTkFrame(wrap, fg_color=_PALETTE["surface"])
        head.pack(fill="x", pady=(0, 8))
        title_col = ctk.CTkFrame(head, fg_color=_PALETTE["surface"])
        title_col.pack(side="left")
        ctk.CTkLabel(
            title_col, text="断网诊断", anchor="w",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=_PALETTE["text"]).pack(anchor="w")
        ctk.CTkLabel(
            title_col, text="NETWORK DIAGNOSTICS · READ ONLY", anchor="w",
            font=ctk.CTkFont(family="Consolas", size=8),
            text_color=_PALETTE["metal"]).pack(anchor="w")
        actions = ctk.CTkFrame(head, fg_color=_PALETTE["surface"])
        actions.pack(side="right")
        self.btn_netdiag_copy = HudButton(
            actions, colors=self._raw, bg_key="surface",
            text="复制报告", width=104, height=42, shape="mini",
            variant="ghost", font_size=12,
            command=self._on_netdiag_copy)
        self.btn_netdiag_copy.pack(side="right", padx=(6, 0))
        self.btn_netdiag_run = HudButton(
            actions, colors=self._raw, bg_key="surface",
            text="开始诊断", width=120, height=42, shape="chamfer",
            variant="primary", cut=10, font_size=12,
            command=self._on_netdiag_run)
        self.btn_netdiag_run.pack(side="right")
        self.btn_netdiag_copy.configure(state="disabled")

        summary_card = ctk.CTkFrame(
            wrap, fg_color=_PALETTE["surface_2"], corner_radius=2,
            border_width=1, border_color=_PALETTE["line_soft"])
        summary_card.pack(fill="x", pady=(0, 8))
        top = ctk.CTkFrame(summary_card, fg_color=_PALETTE["surface_2"])
        top.pack(fill="x", padx=12, pady=(8, 0))
        ctk.CTkLabel(
            top, text="// DIAGNOSIS", anchor="w",
            font=ctk.CTkFont(family="Consolas", size=8, weight="bold"),
            text_color=_PALETTE["metal"]).pack(side="left")
        self.lbl_netdiag_time = ctk.CTkLabel(
            top, text="尚未检测", anchor="e",
            font=ctk.CTkFont(family="Consolas", size=9),
            text_color=_PALETTE["faint"])
        self.lbl_netdiag_time.pack(side="right")
        self.lbl_netdiag_title = ctk.CTkLabel(
            summary_card, text="尚未检测", anchor="w",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=_PALETTE["text"])
        self.lbl_netdiag_title.pack(fill="x", padx=12, pady=(3, 2))
        self.lbl_netdiag_detail = ctk.CTkLabel(
            summary_card,
            text="点击「开始诊断」只读检查本机网络配置、校园门户、外网和最近登录结果。",
            anchor="w", justify="left", wraplength=505,
            font=ctk.CTkFont(size=10),
            text_color=_PALETTE["muted"])
        self.lbl_netdiag_detail.pack(fill="x", padx=12)
        self.lbl_netdiag_suggest = ctk.CTkLabel(
            summary_card, text="", anchor="w", justify="left",
            wraplength=505, font=ctk.CTkFont(size=10),
            text_color=_PALETTE["text_soft"])
        self.lbl_netdiag_suggest.pack(fill="x", padx=12, pady=(2, 8))

        self.netdiag_results = ctk.CTkScrollableFrame(
            wrap, fg_color=_PALETTE["surface"], corner_radius=2,
            border_width=1, border_color=_PALETTE["line_soft"])
        self.netdiag_results.pack(fill="both", expand=True)
        self._netdiag_placeholder = ctk.CTkLabel(
            self.netdiag_results,
            text="暂无诊断结果\n点击「开始诊断」检查：网卡 / IP / 网关 / DNS / 代理与 VPN / 校园门户 / 外网 / 最近登录结果",
            justify="center", wraplength=440,
            font=ctk.CTkFont(size=10),
            text_color=_PALETTE["faint"])
        self._netdiag_placeholder.pack(fill="x", padx=12, pady=28)

    def _netdiag_clear_results(self):
        self._netdiag_placeholder = None
        for child in self.netdiag_results.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass

    def _netdiag_set_summary(self, level, title, detail="", suggestions=None,
                             time_text=""):
        color = _NETDIAG_COLORS.get(level, _NETDIAG_COLORS["info"])
        self.lbl_netdiag_title.configure(text=title, text_color=color)
        self.lbl_netdiag_detail.configure(text=detail or "")
        if suggestions:
            shown = suggestions[:3]
            text = "建议：" + "  ".join(f"{index + 1}) {item}"
                                      for index, item in enumerate(shown))
            if len(suggestions) > 3:
                text += "  …（完整内容见报告）"
            self.lbl_netdiag_suggest.configure(text=text)
        else:
            self.lbl_netdiag_suggest.configure(text="")
        self.lbl_netdiag_time.configure(text=time_text or "尚未检测")

    def _netdiag_render(self, result):
        self._netdiag_clear_results()
        summary = result.get("summary") or {}
        level = str(summary.get("level") or "unknown")
        self._netdiag_set_summary(
            level, str(summary.get("title") or "无法确定断网原因"),
            str(summary.get("detail") or ""),
            summary.get("suggestions") or [],
            str(result.get("generated_at") or ""))
        self._netdiag_report = str(result.get("report") or "")
        try:
            self.btn_netdiag_copy.configure(
                state="normal" if self._netdiag_report else "disabled")
        except Exception:
            pass
        checks = result.get("checks") or []
        if not checks:
            ctk.CTkLabel(
                self.netdiag_results, text="没有可显示的诊断项。",
                text_color=_PALETTE["faint"]).pack(padx=12, pady=20)
            return
        current_group = None
        for item in checks:
            group = str(item.get("group") or "其他")
            if group != current_group:
                current_group = group
                ctk.CTkLabel(
                    self.netdiag_results, text=f"// {group}", anchor="w",
                    font=ctk.CTkFont(family="Consolas", size=9, weight="bold"),
                    text_color=_PALETTE["metal"]).pack(
                        fill="x", padx=(4, 8), pady=(6, 2))
            status = str(item.get("status") or "unknown")
            color = _NETDIAG_COLORS.get(status, _NETDIAG_COLORS["unknown"])
            row = ctk.CTkFrame(
                self.netdiag_results, fg_color=_PALETTE["surface_2"],
                corner_radius=2, border_width=1,
                border_color=_PALETTE["line_soft"])
            row.pack(fill="x", padx=(2, 8), pady=2)
            ctk.CTkLabel(
                row, text=_NETDIAG_SYMBOLS.get(status, "?"), width=22,
                font=ctk.CTkFont(size=13, weight="bold"),
                text_color=color).pack(side="left", padx=(8, 4), pady=(5, 5),
                                       anchor="n")
            text_col = ctk.CTkFrame(row, fg_color=_PALETTE["surface_2"])
            text_col.pack(side="left", fill="x", expand=True,
                          padx=(0, 8), pady=(5, 5))
            ctk.CTkLabel(
                text_col, text=str(item.get("title") or ""), anchor="w",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=_PALETTE["text"]).pack(anchor="w")
            ctk.CTkLabel(
                text_col, text=str(item.get("detail") or ""), anchor="w",
                justify="left", wraplength=440,
                font=ctk.CTkFont(size=10),
                text_color=_PALETTE["muted"]).pack(anchor="w")
            hint = str(item.get("hint") or "")
            if hint:
                ctk.CTkLabel(
                    text_col, text=hint, anchor="w", justify="left",
                    wraplength=440, font=ctk.CTkFont(size=9),
                    text_color=_PALETTE["faint"]).pack(anchor="w", pady=(1, 0))

    def _on_netdiag_copy(self):
        report = self._netdiag_report
        if not report:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(report)
            self.update_idletasks()
            self._log("断网诊断报告已复制到剪贴板")
        except Exception as exc:
            self._log(f"复制诊断报告失败：{str(exc)[:80]}")

    def _on_netdiag_run(self):
        if self._netdiag_running or self._quitting:
            return
        self._netdiag_running = True
        self._netdiag_seq += 1
        seq = self._netdiag_seq
        try:
            cfg = load_config()
        except Exception:
            cfg = {}
        last_login = dict(self._last_login_result) if isinstance(
            self._last_login_result, dict) else None
        last_login_at = self._last_login_at
        try:
            self.btn_netdiag_run.configure(state="disabled", text="检测中...")
            self.btn_netdiag_copy.configure(state="disabled")
        except Exception:
            pass
        self._netdiag_clear_results()
        ctk.CTkLabel(
            self.netdiag_results,
            text="正在检测本机网络配置、校园门户与外网，请稍候…",
            justify="center", wraplength=440,
            font=ctk.CTkFont(size=10),
            text_color=_PALETTE["muted"]).pack(fill="x", padx=12, pady=28)
        self._netdiag_set_summary(
            "info", "正在检测…",
            "读取网卡/IP/网关/DNS/代理与 VPN，并探测校园门户和外网；通常需要几秒。",
            [], "")

        def _run():
            try:
                result = diagnose_network(
                    cfg, last_login=last_login, last_login_at=last_login_at)
            except Exception as exc:
                result = {
                    "ok": False,
                    "generated_at": datetime.datetime.now().strftime(
                        "%Y-%m-%d %H:%M:%S"),
                    "summary": {
                        "level": "warn", "title": "诊断执行失败",
                        "detail": str(exc)[:200], "suggestions": [],
                    },
                    "checks": [],
                    "report": f"断网诊断执行失败：{exc}",
                }
            self._post_to_ui(
                lambda: self._handle_netdiag_result(seq, result))

        threading.Thread(
            target=_run, daemon=True, name="AUST-netdiag").start()

    def _handle_netdiag_result(self, seq, result):
        if self._quitting or seq != self._netdiag_seq:
            return
        self._netdiag_running = False
        try:
            self.btn_netdiag_run.configure(state="normal", text="开始诊断")
        except Exception:
            pass
        self._netdiag_render(result)
        summary = result.get("summary") or {}
        self._log(
            f"断网诊断：{summary.get('title', '诊断完成')}（详情见「断网诊断」页）")

    # ==================== 联机增强 ====================

    def _build_linkboost_tab(self):
        wrap = ctk.CTkFrame(self.tab_linkboost, fg_color=_PALETTE["surface"])
        wrap.pack(fill="both", expand=True, padx=16, pady=(12, 10))

        head = ctk.CTkFrame(wrap, fg_color=_PALETTE["surface"])
        head.pack(fill="x", pady=(0, 8))
        title_col = ctk.CTkFrame(head, fg_color=_PALETTE["surface"])
        title_col.pack(side="left")
        ctk.CTkLabel(
            title_col, text="联机增强", anchor="w",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=_PALETTE["text"]).pack(anchor="w")
        ctk.CTkLabel(
            title_col, text="GAME LINK BOOST · LOCAL ONLY", anchor="w",
            font=ctk.CTkFont(family="Consolas", size=8),
            text_color=_PALETTE["metal"]).pack(anchor="w")
        actions = ctk.CTkFrame(head, fg_color=_PALETTE["surface"])
        actions.pack(side="right")
        self.btn_linkboost_toggle = HudButton(
            actions, colors=self._raw, bg_key="surface",
            text="开启联机增强", width=140, height=42, shape="chamfer",
            variant="ghost", cut=10, font_size=12,
            command=self._on_linkboost_toggle)
        self.btn_linkboost_toggle.pack(side="right", padx=(6, 0))
        self.btn_linkboost_detect = HudButton(
            actions, colors=self._raw, bg_key="surface",
            text="开始检测", width=112, height=42, shape="chamfer",
            variant="primary", cut=10, font_size=12,
            command=self._on_linkboost_detect)
        self.btn_linkboost_detect.pack(side="right")

        summary_card = ctk.CTkFrame(
            wrap, fg_color=_PALETTE["surface_2"], corner_radius=2,
            border_width=1, border_color=_PALETTE["line_soft"])
        summary_card.pack(fill="x", pady=(0, 8))
        top = ctk.CTkFrame(summary_card, fg_color=_PALETTE["surface_2"])
        top.pack(fill="x", padx=12, pady=(8, 0))
        ctk.CTkLabel(
            top, text="// GAME LINK", anchor="w",
            font=ctk.CTkFont(family="Consolas", size=8, weight="bold"),
            text_color=_PALETTE["metal"]).pack(side="left")
        self.lbl_linkboost_time = ctk.CTkLabel(
            top, text="尚未检测", anchor="e",
            font=ctk.CTkFont(family="Consolas", size=9),
            text_color=_PALETTE["faint"])
        self.lbl_linkboost_time.pack(side="right")
        self.lbl_linkboost_title = ctk.CTkLabel(
            summary_card, text="尚未检测", anchor="w",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=_PALETTE["text"])
        self.lbl_linkboost_title.pack(fill="x", padx=12, pady=(3, 2))
        self.lbl_linkboost_detail = ctk.CTkLabel(
            summary_card,
            text="点击「开始检测」查看连接方式、外网参考延迟与抖动；开启联机增强会临时启用游戏模式、高性能电源和 Wi-Fi 最高性能，关闭或退出程序时恢复。",
            anchor="w", justify="left", wraplength=505,
            font=ctk.CTkFont(size=10),
            text_color=_PALETTE["muted"])
        self.lbl_linkboost_detail.pack(fill="x", padx=12, pady=(0, 8))

        self.linkboost_results = ctk.CTkScrollableFrame(
            wrap, fg_color=_PALETTE["surface"], corner_radius=2,
            border_width=1, border_color=_PALETTE["line_soft"])
        self.linkboost_results.pack(fill="both", expand=True)
        self._linkboost_placeholder = ctk.CTkLabel(
            self.linkboost_results,
            text="暂无检测结果\n点击「开始检测」查看：连接方式 / 外网参考延迟 / 抖动与丢包 / 网关 / 代理与 VPN / 本机优化状态",
            justify="center", wraplength=430,
            font=ctk.CTkFont(size=10),
            text_color=_PALETTE["faint"])
        self._linkboost_placeholder.pack(fill="x", padx=12, pady=28)

    def _linkboost_clear_results(self):
        self._linkboost_placeholder = None
        for child in self.linkboost_results.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass

    def _linkboost_set_summary(self, level, title, detail="", time_text=""):
        color = _NETDIAG_COLORS.get(level, _NETDIAG_COLORS["info"])
        self.lbl_linkboost_title.configure(text=title, text_color=color)
        self.lbl_linkboost_detail.configure(text=detail or "")
        self.lbl_linkboost_time.configure(text=time_text or "尚未检测")

    def _linkboost_update_toggle(self):
        on = bool(self._linkboost_boost_on)
        try:
            self.btn_linkboost_toggle.configure(
                text="关闭联机增强" if on else "开启联机增强",
                variant="danger" if on else "ghost")
        except Exception:
            pass

    def _linkboost_row(self, group, title, detail, status="info", hint=""):
        current = getattr(self, "_linkboost_current_group", None)
        if group and group != current:
            self._linkboost_current_group = group
            ctk.CTkLabel(
                self.linkboost_results, text=f"// {group}", anchor="w",
                font=ctk.CTkFont(family="Consolas", size=9, weight="bold"),
                text_color=_PALETTE["metal"]).pack(
                    fill="x", padx=(4, 8), pady=(6, 2))
        color = _NETDIAG_COLORS.get(status, _NETDIAG_COLORS["unknown"])
        row = ctk.CTkFrame(
            self.linkboost_results, fg_color=_PALETTE["surface_2"],
            corner_radius=2, border_width=1,
            border_color=_PALETTE["line_soft"])
        row.pack(fill="x", padx=(2, 8), pady=2)
        ctk.CTkLabel(
            row, text=_NETDIAG_SYMBOLS.get(status, "?"), width=22,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=color).pack(side="left", padx=(8, 4), pady=(5, 5),
                                   anchor="n")
        text_col = ctk.CTkFrame(row, fg_color=_PALETTE["surface_2"])
        text_col.pack(side="left", fill="x", expand=True,
                      padx=(0, 8), pady=(5, 5))
        ctk.CTkLabel(
            text_col, text=title, anchor="w",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=_PALETTE["text"]).pack(anchor="w")
        ctk.CTkLabel(
            text_col, text=detail, anchor="w", justify="left",
            wraplength=425, font=ctk.CTkFont(size=10),
            text_color=_PALETTE["muted"]).pack(anchor="w")
        if hint:
            ctk.CTkLabel(
                text_col, text=hint, anchor="w", justify="left",
                wraplength=425, font=ctk.CTkFont(size=9),
                text_color=_PALETTE["faint"]).pack(anchor="w", pady=(1, 0))

    def _linkboost_suggestions(self, info, latency):
        kind = str((info or {}).get("kind") or "unknown")
        suggestions = []
        if kind == "wifi":
            suggestions.append("优先使用网线连接；Wi-Fi 更容易出现抖动和丢包。")
        if (info or {}).get("vpn_hints") or (info or {}).get("proxy_enabled"):
            suggestions.append("检测到 VPN/代理/虚拟网卡，如非必要可在游戏时临时关闭。")
        loss = latency.get("loss_pct") if latency else None
        avg = latency.get("latency_ms") if latency else None
        jitter = latency.get("jitter_ms") if latency else None
        if loss:
            suggestions.append("检测到丢包，先排查网线/Wi-Fi 信号或校园网出口拥塞。")
        if avg is not None and avg > 80:
            suggestions.append("外网参考延迟偏高（>80ms），本机优化帮助有限，可尝试换校园网出口或游戏区服。")
        if jitter is not None and jitter > 15:
            suggestions.append("抖动偏大，建议优先有线并关闭后台下载/视频。")
        if self._linkboost_boost_on:
            suggestions.append("联机增强已开启；如笔记本发热或耗电明显，可随时关闭。")
        else:
            suggestions.append("可开启联机增强：临时启用游戏模式、高性能电源和 Wi-Fi 最高性能，关闭/退出时恢复。")
        suggestions.append("联机增强只优化本机设置，不改变校园网出口路由，不保证降低到游戏服务器的延迟。")
        return suggestions

    def _linkboost_render(self, report):
        self._linkboost_clear_results()
        self._linkboost_current_group = None
        info = report.get("info") or {}
        latency = report.get("latency") or {}
        kind = str(info.get("kind") or "unknown")
        kind_label = {
            "wired": "有线连接", "wifi": "Wi-Fi 连接",
            "vpn": "VPN/虚拟网卡", "unknown": "未知连接",
        }.get(kind, kind)
        server = report.get("server") or "10.255.0.19"
        measured_at = latency.get("measured_at") or ""
        boost_on = bool(self._linkboost_boost_on)
        avg = latency.get("latency_ms")
        jitter = latency.get("jitter_ms")
        loss = latency.get("loss_pct")
        suggestions = self._linkboost_suggestions(info, latency)

        if kind == "wifi":
            level, title = "warn", "当前为 Wi-Fi 连接"
            detail = f"外网参考延迟 {avg if avg is not None else '--'} ms，抖动 {jitter if jitter is not None else '--'} ms，"
            detail += f"丢包 {loss if loss is not None else '--'}%；建议优先使用网线。"
        elif not latency.get("ok"):
            level, title = "warn", "未能测得外网延迟"
            detail = "ICMP 与 TCP 回退均失败；可能是当前无外网或网络受限。"
        elif loss:
            level, title = "warn", f"外网参考延迟 {avg} ms（有丢包）"
            detail = f"平均 {avg} ms，抖动 {jitter} ms，丢包 {loss}%；当前{kind_label}。"
        elif avg is not None and avg > 80:
            level, title = "warn", f"外网参考延迟偏高：{avg} ms"
            detail = f"平均 {avg} ms，抖动 {jitter} ms，丢包 0%；当前{kind_label}。本机优化对路由帮助有限。"
        elif boost_on:
            level, title = "ok", "联机增强已开启"
            detail = f"当前{kind_label}；外网参考延迟 {avg} ms，抖动 {jitter} ms，丢包 {loss}%。本机优化已启用，关闭或退出程序时恢复。"
        else:
            level, title = "ok", "检测完成"
            detail = f"当前{kind_label}；外网参考延迟 {avg} ms，抖动 {jitter} ms，丢包 {loss}%。可开启联机增强进一步优化本机设置。"
        self._linkboost_set_summary(level, title, detail, measured_at or "--")

        # Connection group
        conn_detail = f"{kind_label}：{info.get('adapter') or '未知适配器'}"
        if info.get("link_speed"):
            conn_detail += f"（{info['link_speed']}）"
        if info.get("ip"):
            conn_detail += f"；IP {info['ip']}"
        if info.get("gateway"):
            conn_detail += f"；网关 {info['gateway']}"
        conn_hint = ""
        if kind == "wifi":
            conn_hint = "Wi-Fi 更易受干扰；如条件允许请改用网线。"
        elif kind == "vpn":
            conn_hint = "主路由可能经过 VPN/虚拟网卡，可能影响延迟与 NAT 类型。"
        self._linkboost_row("连接", "连接方式", conn_detail,
                            "ok" if kind == "wired" else "warn", conn_hint)

        results = latency.get("results") or []
        if results:
            parts = []
            for item in results:
                if item.get("ok"):
                    parts.append(
                        f"{item['target']} {item.get('avg_ms')}ms/丢包{item.get('loss_pct')}%")
                else:
                    parts.append(f"{item['target']} 失败")
            self._linkboost_row(
                "连接", "延迟样本", "；".join(parts),
                "ok" if latency.get("ok") else "warn",
                "外网参考延迟为公共节点 ICMP/TCP 结果，不是游戏服务器实测值。")
        gw = latency.get("gateway") or {}
        if gw:
            gw_detail = (
                f"网关 {gw.get('target')}：平均 {gw.get('avg_ms')} ms，抖动 {gw.get('jitter_ms')} ms，丢包 {gw.get('loss_pct')}%"
                if gw.get("ok") else f"网关 {gw.get('target')} 未响应")
            self._linkboost_row("连接", "网关延迟", gw_detail,
                                "ok" if gw.get("ok") else "info")

        # Local state group
        proxy_bits = []
        if info.get("proxy_enabled"):
            proxy_bits.append("系统代理已启用" + (f"：{info.get('proxy_server')}" if info.get("proxy_server") else ""))
        vpn_hints = info.get("vpn_hints") or []
        if vpn_hints:
            proxy_bits.append("VPN/虚拟网卡：" + "、".join(vpn_hints[:4]))
        if proxy_bits:
            self._linkboost_row(
                "本机状态", "代理/VPN", "；".join(proxy_bits), "warn",
                "VPN/代理/加速器可能改变路由，建议游戏时确认是否需要它们。")
        else:
            self._linkboost_row(
                "本机状态", "代理/VPN", "未检测到系统代理或常见 VPN/虚拟网卡。", "ok")

        if boost_on:
            parts = []
            for item in self._linkboost_boost_items or []:
                status_label = {
                    "applied": "已应用", "already": "原本已启用",
                    "failed": "失败", "skipped": "跳过", "restored": "已恢复",
                }.get(item.get("status"), str(item.get("status") or ""))
                parts.append(f"{item.get('title')}：{status_label}")
            detail = "；".join(parts) if parts else "已开启"
            failed = any(item.get("status") == "failed"
                         for item in (self._linkboost_boost_items or []))
            self._linkboost_row(
                "本机状态", "联机增强", detail,
                "warn" if failed else "ok",
                "关闭增强或退出程序时会恢复原电源计划/游戏模式/录制设置。")
        else:
            self._linkboost_row(
                "本机状态", "联机增强", "未开启。", "info",
                "开启后会临时启用游戏模式、高性能电源和 Wi-Fi 最高性能；不会修改校园网路由。")

        # Advice group
        self._linkboost_row(
            "建议", "使用建议",
            "  ".join(f"{index + 1}) {item}" for index, item in enumerate(suggestions)),
            "info")
        self._linkboost_row(
            "建议", "检测范围",
            "本机连接/电源/游戏模式 + 公共节点参考延迟；不识别具体游戏，不修改校园网账号或出口。",
            "info")

    def _on_linkboost_detect(self):
        if self._linkboost_running or self._quitting:
            return
        self._linkboost_running = True
        self._linkboost_seq += 1
        seq = self._linkboost_seq
        try:
            cfg = load_config()
        except Exception:
            cfg = {}
        server = str(cfg.get("server") or "10.255.0.19")
        try:
            self.btn_linkboost_detect.configure(state="disabled", text="检测中...")
            self.btn_linkboost_toggle.configure(state="disabled")
        except Exception:
            pass
        self._linkboost_clear_results()
        ctk.CTkLabel(
            self.linkboost_results,
            text="正在检测连接方式、网关与外网参考延迟（约 3–6 秒）…",
            justify="center", wraplength=430,
            font=ctk.CTkFont(size=10),
            text_color=_PALETTE["muted"]).pack(fill="x", padx=12, pady=28)
        self._linkboost_set_summary(
            "info", "正在检测…",
            "读取当前网卡与网关，并测量公共节点参考延迟（ICMP，失败时回退 TCP）。", "")

        def _run():
            try:
                info = link_boost.collect_link_info(server)
                latency = link_boost.measure_latency(info.get("gateway", ""))
                result = {
                    "info": info, "latency": latency, "server": server,
                    "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            except Exception as exc:
                result = {"error": f"检测失败: {str(exc)[:160]}"}
            self._post_to_ui(
                lambda: self._handle_linkboost_detect(seq, result))

        threading.Thread(
            target=_run, daemon=True, name="AUST-linkboost").start()

    def _handle_linkboost_detect(self, seq, result):
        if self._quitting or seq != self._linkboost_seq:
            return
        self._linkboost_running = False
        try:
            self.btn_linkboost_detect.configure(state="normal", text="开始检测")
            self.btn_linkboost_toggle.configure(state="normal")
        except Exception:
            pass
        if not result.get("info"):
            error = result.get("error", "未知错误")
            self._linkboost_clear_results()
            self._linkboost_set_summary(
                "warn", "检测失败", error, "")
            self._log(f"联机增强检测失败：{error}")
            return
        self._linkboost_report = result
        self._linkboost_render(result)
        latency = result.get("latency") or {}
        self._log(
            f"联机增强检测：{result['info'].get('adapter') or '未知网卡'}，"
            f"外网参考延迟 {latency.get('latency_ms')} ms，"
            f"抖动 {latency.get('jitter_ms')} ms，丢包 {latency.get('loss_pct')}%")

    def _on_linkboost_toggle(self):
        if self._linkboost_running or self._quitting:
            return
        self._linkboost_running = True
        self._linkboost_seq += 1
        seq = self._linkboost_seq
        target_on = not self._linkboost_boost_on
        try:
            self.btn_linkboost_detect.configure(state="disabled")
            self.btn_linkboost_toggle.configure(
                state="disabled", text="处理中...")
        except Exception:
            pass
        self._linkboost_set_summary(
            "info",
            "正在开启联机增强…" if target_on else "正在关闭联机增强…",
            "临时切换游戏模式/电源计划；关闭或退出程序时会恢复原设置。",
            "")

        def _run():
            try:
                result = (link_boost.enable_boost() if target_on
                          else link_boost.disable_boost())
            except Exception as exc:
                result = {
                    "ok": False,
                    "enabled": self._linkboost_boost_on,
                    "items": [],
                    "error": f"设置失败: {str(exc)[:160]}",
                }
            if self._quitting and link_boost.is_boost_enabled():
                try:
                    link_boost.disable_boost()
                except Exception:
                    pass
            self._post_to_ui(
                lambda: self._handle_linkboost_toggle(seq, result, target_on))

        threading.Thread(
            target=_run, daemon=True, name="AUST-linkboost-toggle").start()

    def _handle_linkboost_toggle(self, seq, result, target_on):
        if self._quitting or seq != self._linkboost_seq:
            return
        self._linkboost_running = False
        self._linkboost_boost_on = bool(result.get("enabled"))
        self._linkboost_boost_items = list(result.get("items") or [])
        try:
            self.btn_linkboost_detect.configure(state="normal", text="开始检测")
            self.btn_linkboost_toggle.configure(state="normal")
        except Exception:
            pass
        self._linkboost_update_toggle()
        if result.get("error"):
            self._linkboost_set_summary(
                "warn", "联机增强设置失败", str(result.get("error")),
                datetime.datetime.now().strftime("%H:%M:%S"))
        elif self._linkboost_boost_on:
            self._linkboost_set_summary(
                "ok", "联机增强已开启",
                "已临时启用本机游戏优化；关闭增强或退出程序时恢复原电源计划/游戏模式/录制设置。"
                "点击「开始检测」可查看当前延迟。",
                datetime.datetime.now().strftime("%H:%M:%S"))
            self._log("联机增强：已开启（游戏模式/高性能电源/Wi-Fi 最高性能，退出时恢复）")
        else:
            self._linkboost_set_summary(
                "info", "联机增强已关闭",
                "已恢复原电源计划、游戏模式/录制和无线节能设置。",
                datetime.datetime.now().strftime("%H:%M:%S"))
            self._log("联机增强：已关闭，已恢复原设置")
        if self._linkboost_report:
            self._linkboost_render(self._linkboost_report)

    # ==================== 主题 / 标签切换 ====================

    def _on_tab_changed(self, value):
        """标签页切换（保留旧入口，供内部/测试兼容）"""
        self._select_tab(value)

    def _select_tab(self, value):
        if value not in ("登录", "配置", "断网诊断", "联机增强"):
            return
        self._active_tab = value
        for frame in (self.tab_login, self.tab_config, self.tab_netdiag,
                      self.tab_linkboost):
            frame.pack_forget()
        target = {
            "登录": self.tab_login,
            "配置": self.tab_config,
            "断网诊断": self.tab_netdiag,
            "联机增强": self.tab_linkboost,
        }[value]
        target.pack(fill="both", expand=True)
        self._update_tab_styles()

    def _update_tab_styles(self):
        for name, button in self.tab_buttons.items():
            button.set_selected(name == self._active_tab)

    def _toggle_theme(self):
        self._apply_theme("dark" if self._theme == "light" else "light")

    def _apply_theme(self, theme, persist=True):
        if theme not in ("light", "dark"):
            return
        self._theme = theme
        ctk.set_appearance_mode(theme)
        if hasattr(self, "btn_theme"):
            self.btn_theme.configure(
                text=("☾ 深色" if theme == "light" else "☀ 暖白"))
        self._draw_hud_band()
        self._refresh_hud_widgets()
        if hasattr(self, "tab_buttons"):
            self._update_tab_styles()
        if persist:
            try:
                config = load_config()
                config["ui_theme"] = theme
                save_config(config)
            except Exception:
                pass

    def _refresh_hud_widgets(self):
        def walk(widget):
            for child in widget.winfo_children():
                if isinstance(child, (HudActivityBar, HudButton, HudPulse)):
                    try:
                        child.refresh_theme()
                    except Exception:
                        pass
                walk(child)

        try:
            walk(self)
        except Exception:
            pass

    def _draw_hud_band(self):
        canvas = getattr(self, "_hud_band", None)
        if canvas is None:
            return
        width = canvas.winfo_width()
        if width < 80:
            width = 500
        height = 70

        canvas.delete("all")
        canvas.configure(bg=self._raw("bg"))
        ink = self._raw("text")
        muted = self._raw("muted")
        faint = self._raw("faint")
        amber = self._raw("metal")
        metal_line = self._raw("metal_line")
        teal = self._raw("accent_2")
        line = self._raw("line")
        surface = self._raw("surface")
        grid = self._raw("hud_grid")

        canvas.create_rectangle(0, 0, width, height, fill=self._raw("banner"), outline="")
        for x in range(0, width + 1, 44):
            canvas.create_line(x, 0, x, height, fill=grid)
        for y in (18, 52):
            canvas.create_line(0, y, width, y, fill=grid)

        # left angled plate + brand emblem
        canvas.create_polygon(0, 0, 304, 0, 274, height, 0, height,
                              fill=surface, outline="")
        canvas.create_line(304, 0, 274, height, fill=amber, width=1)
        canvas.create_polygon(26, 12, 48, 34, 26, 56, 4, 34,
                              outline=amber, fill=surface, width=1)
        canvas.create_polygon(26, 20, 40, 34, 26, 48, 12, 34,
                              outline=metal_line, fill="")
        canvas.create_text(26, 34, text="A", fill=ink,
                           font=("Bahnschrift", 16, "bold"))
        canvas.create_rectangle(41, 9, 47, 15, fill=teal, outline="", tags="hudblink")

        # brand text
        canvas.create_text(62, 7, text="AUST", anchor="nw", fill=ink,
                           font=("Bahnschrift", 20, "bold"))
        canvas.create_text(63, 42, text="校园网认证终端  //  NETWORK ACCESS",
                           anchor="w", fill=muted,
                           font=("Microsoft YaHei UI", 9))

        # right side readouts
        canvas.create_text(width - 14, 17, text="SECURE AUTH TERMINAL", anchor="e",
                           fill=amber, font=("Consolas", 8, "bold"))
        canvas.create_text(width - 14, 33, text="HUD-SYS // CAMPUS LINK", anchor="e",
                           fill=faint, font=("Consolas", 8))
        canvas.create_text(width - 14, 49, text="LOCAL ONLY", anchor="e",
                           fill=faint, font=("Consolas", 7))

        # caution stripes top-right
        stripe_x = width - 150
        for i in range(9):
            x = stripe_x + i * 17
            canvas.create_polygon(x, 0, x + 8, 0, x + 15, 6, x + 7, 6,
                                  fill=amber if i % 2 == 0 else line, outline="")

        # corner brackets + bottom rail
        canvas.create_line(6, 6, 20, 6, fill=metal_line)
        canvas.create_line(6, 6, 6, 20, fill=metal_line)
        canvas.create_line(width - 6, 6, width - 20, 6, fill=metal_line)
        canvas.create_line(width - 6, 6, width - 6, 20, fill=metal_line)
        canvas.create_line(width - 6, height - 6, width - 20, height - 6, fill=metal_line)
        canvas.create_line(width - 6, height - 6, width - 6, height - 20, fill=metal_line)
        canvas.create_line(0, height - 1, width, height - 1, fill=line)
        canvas.create_rectangle(0, height - 3, 44, height - 1, fill=amber, outline="")
        canvas.create_rectangle(width - 24, height - 3, width, height - 1, fill=teal, outline="")
        canvas.create_rectangle(-18, 6, -9, 64, fill=teal, outline="",
                                stipple="gray25", tags="hudscan")

    # ==================== 配置逻辑 ====================

    def _schedule_auto_save(self):
        """输入变化后延迟 800ms 自动保存，避免频繁写盘"""
        if self._auto_save_timer_id:
            self.after_cancel(self._auto_save_timer_id)
        self._auto_save_timer_id = self.after(800, self._do_auto_save)

    def _do_auto_save(self):
        """自动保存配置（静默，无弹窗）"""
        config = self._collect_config()
        if not config["username"] or not config["password"]:
            return  # 必填字段缺一个时不保存，也不打扰用户
        if save_config(config):
            self._log("配置已自动保存")

    def _collect_config(self) -> dict:
        """从 UI 控件读取当前配置，返回 dict"""
        label_to_key = {v: k for k, v in ISP_LABELS.items()}
        try:
            interval = max(5, min(3600, int(self.entry_interval.get().strip())))
        except (TypeError, ValueError):
            interval = self._monitor_interval_seconds
        config = load_config()
        config.update({
            "username": self.entry_user.get().strip(),
            "password": self.entry_pw.get(),
            "isp": label_to_key.get(self.combo_isp.get(), "student_telecom"),
            "server": self.entry_server.get().strip(),
            "auto_start": bool(self.switch_auto.get()),
            "auto_start_silent": bool(self.switch_silent.get()),
            "background_monitor": bool(self.switch_monitor.get()),
            "monitor_schedule_enabled": bool(self.switch_schedule.get()),
            "monitor_start_time": self.combo_start.get(),
            "monitor_end_time": self.combo_end.get(),
            "monitor_manual_logout_guard": bool(self.switch_guard.get()),
            "minimize_on_close": bool(self.switch_close.get()),
            "monitor_interval_seconds": interval,
            "auto_check_updates": bool(self.switch_update.get()),
            "last_update_check": self._last_update_check,
            "skipped_update_version": self._skipped_update_version,
            "update_feed_url": self._update_feed_url,
        })
        return config

    def _load_config(self):
        cfg = load_config()
        self.entry_user.insert(0, cfg.get("username", ""))
        self.entry_pw.insert(0, cfg.get("password", ""))
        self.combo_isp.set(ISP_LABELS.get(cfg.get("isp", "student_telecom"), "学生电信出口"))
        self.entry_server.insert(0, cfg.get("server", "10.255.0.19"))

        # 先校正开机自启：修复旧路径/丢失的 Run 项；若 Windows 已禁用则尊重
        # 系统状态并提示（不擅自覆盖用户在任务管理器/优化软件里的选择）。
        auto_status = {}
        try:
            auto_status = ensure_auto_start(
                os.path.abspath(sys.executable),
                desired_enabled=bool(cfg.get("auto_start", False)),
                desired_silent=bool(cfg.get("auto_start_silent", False)))
        except Exception as exc:
            auto_status = {"error": str(exc)}
        if auto_status.get("windows_disabled"):
            if cfg.get("auto_start"):
                self._log(
                    "开机自启：检测到 Windows 启动应用/系统优化工具已禁用本程序；"
                    "如需恢复请在配置页重新开启「开机自动启动本程序」")
                try:
                    save_config({**cfg, "auto_start": False})
                except Exception:
                    pass
                self._autostart_notice = (
                    "检测到开机自启已被 Windows 启动应用或系统优化工具禁用，"
                    "已暂时关闭。\n\n如需恢复，请在配置页重新打开"
                    "「开机自动启动本程序」（会清除系统禁用标记）。")
        elif auto_status.get("error"):
            self._log(f"开机自启自动修复失败：{auto_status['error']}")
            self._autostart_notice = (
                "开机自启设置可能未生效：\n\n"
                f"{auto_status['error']}\n\n"
                "请检查安全软件/启动项管理，或在配置页重新开关一次。")
        elif auto_status.get("repaired"):
            self._log("开机自启：已自动修复为当前程序路径/参数")

        # 加载开机自启状态（从注册表读取，而非 config.json，确保真实状态）
        auto_start = is_auto_start_enabled()
        if auto_start:
            self.switch_auto.select()
        else:
            self.switch_auto.deselect()

        # 加载静默自启状态（从注册表读取）
        silent = is_auto_start_silent()
        if silent:
            self.switch_silent.select()
        else:
            self.switch_silent.deselect()
        if auto_start:
            self._log("开机自启：已开启" + ("（静默启动）" if silent else ""))

        # 后台持续监测由 config.json 保存；运行状态在 _on_monitor_changed 中立即生效
        self._background_monitor = bool(cfg.get("background_monitor", False))
        if self._background_monitor:
            self.switch_monitor.select()
        else:
            self.switch_monitor.deselect()

        self._monitor_schedule_enabled = bool(cfg.get("monitor_schedule_enabled", False))
        self._monitor_start_time = cfg.get("monitor_start_time", "08:00")
        self._monitor_end_time = cfg.get("monitor_end_time", "22:00")
        self._monitor_manual_logout_guard = bool(
            cfg.get("monitor_manual_logout_guard", True))
        if self._monitor_schedule_enabled:
            self.switch_schedule.select()
        else:
            self.switch_schedule.deselect()
        if self._monitor_start_time not in _TIME_OPTIONS:
            self._monitor_start_time = "08:00"
        self.combo_start.set(self._monitor_start_time)
        if self._monitor_end_time not in _TIME_OPTIONS:
            self._monitor_end_time = "22:00"
        self.combo_end.set(self._monitor_end_time)
        if self._monitor_manual_logout_guard:
            self.switch_guard.select()
        else:
            self.switch_guard.deselect()
        self._minimize_on_close = bool(cfg.get("minimize_on_close", False))
        if self._minimize_on_close:
            self.switch_close.select()
        else:
            self.switch_close.deselect()
        try:
            self._monitor_interval_seconds = max(
                5, min(3600, int(cfg.get("monitor_interval_seconds", 30))))
        except (TypeError, ValueError):
            self._monitor_interval_seconds = 30
        self.entry_interval.delete(0, "end")
        self.entry_interval.insert(0, str(self._monitor_interval_seconds))
        self._auto_check_updates = bool(cfg.get("auto_check_updates", True))
        raw_last = cfg.get("last_update_check", 0)
        try:
            raw_last_int = max(0, int(raw_last or 0))
        except (TypeError, ValueError):
            raw_last_int = 0
        safe_last = sanitize_last_update_check(raw_last_int)
        if safe_last != raw_last_int:
            self._log(
                f"配置中的上次更新检查时间异常（{raw_last_int}，未来时间），"
                "已重置自动检查计时")
            try:
                save_config({**cfg, "last_update_check": safe_last})
            except Exception:
                pass
            cfg["last_update_check"] = safe_last
        self._last_update_check = safe_last
        self._skipped_update_version = str(
            cfg.get("skipped_update_version", "") or "").strip()
        self._update_feed_url = str(
            cfg.get("update_feed_url", "") or "").strip()
        if self._auto_check_updates:
            self.switch_update.select()
        else:
            self.switch_update.deselect()
        if hasattr(self, "lbl_version"):
            self.lbl_version.configure(text=f"v{APP_VERSION}")
        self._monitor_window_was_open = self._monitor_window_is_open()
        self._update_monitor_indicator()

        if cfg.get("username"):
            self._log(f"已加载配置: {cfg['username']} / {cfg.get('isp','telecom')}")

    def _toggle_password(self):
        current = self.entry_pw.cget("show")
        self.entry_pw.configure(show="" if current else "●")
        self.btn_toggle_pw.configure(text=("隐藏" if current else "显示"))

    def _on_save(self):
        """手动保存 — 弹窗确认"""
        config = self._collect_config()
        if not config["username"] or not config["password"]:
            messagebox.showwarning("提示", "请填写账号和密码")
            return
        if save_config(config):
            messagebox.showinfo("成功", "配置已保存！")
            self._log("配置已更新")
            self._resume_monitor_after_config_save()
        else:
            messagebox.showerror("错误", "保存失败，请检查文件权限")

    def _on_auto_start_changed(self):
        """开机自启开关切换时，立即写入注册表（同时带上当前静默状态）"""
        enabled = bool(self.switch_auto.get())
        silent = bool(self.switch_silent.get())
        ok = set_auto_start(enabled, silent=silent)
        if ok:
            status = "已开启" if enabled else "已关闭"
            if enabled and silent:
                status += "（静默模式）"
            self._log(f"开机自启{status}")
            self._schedule_auto_save()
        else:
            self._log("开机自启设置失败")
            # 回滚界面开关到注册表中的真实状态，避免界面与实际不一致
            if is_auto_start_enabled():
                self.switch_auto.select()
            else:
                self.switch_auto.deselect()
            messagebox.showerror("错误", "设置开机自启失败，请检查权限")

    def _on_silent_start_changed(self):
        """静默自启开关切换时，如果开机自启已开启则同步更新注册表"""
        silent = bool(self.switch_silent.get())
        auto_enabled = bool(self.switch_auto.get())
        if auto_enabled:
            # 同步更新注册表中的命令（带/不带 --silent）
            ok = set_auto_start(True, silent=silent)
            if ok:
                status = "静默模式已开启" if silent else "静默模式已关闭"
                self._log(f"开机自启{status}")
            else:
                self._log("静默自启设置失败")
                if is_auto_start_silent():
                    self.switch_silent.select()
                else:
                    self.switch_silent.deselect()
                messagebox.showerror("错误", "设置静默自启失败，请检查权限")
        self._schedule_auto_save()

    # ==================== 后台持续监测 ====================

    def _monitor_is_active(self):
        """是否允许自动检测/自动登录（未暂停、未挂起、未退出）。"""
        return bool(
            self._background_monitor and not self._monitor_paused
            and not self._monitor_suspended and not self._quitting)

    @staticmethod
    def _hhmm_minutes(value):
        try:
            hour, minute = str(value).strip().split(":")
            hour, minute = int(hour), int(minute)
            if 0 <= hour < 24 and 0 <= minute < 60:
                return hour * 60 + minute
        except (TypeError, ValueError):
            pass
        return None

    def _monitor_window_is_open(self):
        """是否处于用户设定的监测时段内；未启用时段时视为全天。"""
        if not self._monitor_schedule_enabled:
            return True
        start = self._hhmm_minutes(self._monitor_start_time)
        end = self._hhmm_minutes(self._monitor_end_time)
        if start is None or end is None or start == end:
            return True
        now = datetime.datetime.now()
        current = now.hour * 60 + now.minute
        if start < end:
            return start <= current < end
        return current >= start or current < end

    def _monitor_window_text(self):
        if not self._monitor_schedule_enabled:
            return "全天"
        return f"{self._monitor_start_time}–{self._monitor_end_time}"

    def _monitor_next_wake_ms(self):
        """时段外：下一次检查时间。最长 60 秒，避免时钟调整导致长时间不醒。"""
        if not self._monitor_schedule_enabled:
            return max(1000, self._monitor_interval_seconds * 1000)
        start = self._hhmm_minutes(self._monitor_start_time)
        end = self._hhmm_minutes(self._monitor_end_time)
        if start is None or end is None or start == end:
            return max(1000, self._monitor_interval_seconds * 1000)
        now = datetime.datetime.now()
        target = now.replace(hour=start // 60, minute=start % 60,
                             second=0, microsecond=0)
        if target <= now:
            target += datetime.timedelta(days=1)
        wait_ms = (target - now).total_seconds() * 1000
        return max(1000, min(int(wait_ms) + 300, _MONITOR_WINDOW_WAKE_MAX_MS))

    def _sync_monitor_window_state(self):
        """检测并记录进入/离开监测时段的转换，返回当前是否在时段内。"""
        now_open = self._monitor_window_is_open()
        previous = self._monitor_window_was_open
        self._monitor_window_was_open = now_open
        if previous is not None and previous != now_open and self._monitor_is_active():
            if now_open:
                self._monitor_failures = 0
                self._monitor_ghost_streak = 0
                self._log(f"后台监测：已进入监测时段（{self._monitor_window_text()}）")
            else:
                self._log(
                    f"后台监测：已离开监测时段（{self._monitor_window_text()}），"
                    "暂停自动检测，程序保持后台运行")
        self._update_monitor_indicator()
        return now_open

    def _should_guard_external_logout(self):
        """最近有键鼠操作且之前在线：可能是用户从网页/门户手动注销。"""
        if not self._monitor_manual_logout_guard or not self._monitor_seen_online:
            return False
        idle = _user_idle_seconds()
        return idle is not None and idle <= _MONITOR_MANUAL_GUARD_SECONDS

    def _logs_indicate_campus_portal(self, logs):
        """从探测日志判断是否出现了 AUST 校园网门户的痕迹。"""
        keywords = (
            "被劫持到校园网门户页", "10.255.0.19", "Dr.COM",
            "教职工请选择", "学生请选择", "运营商出口登录",
            "chkstatus → 已在线", "chkstatus → 未在线",
        )
        for line in logs or []:
            if any(keyword in line for keyword in keywords):
                return True
        return False

    def _logs_indicate_non_campus(self, logs):
        """探测日志是否明确表明当前不在校园网（连的是其他网络）。"""
        keywords = (
            "未检测到校园网门户",
            "当前可能不是校园网",
        )
        for line in logs or []:
            if any(keyword in line for keyword in keywords):
                return True
        return False

    def _interval_text(self):
        seconds = self._monitor_interval_seconds
        if seconds >= 60 and seconds % 60 == 0:
            return f"{seconds // 60} 分钟"
        return f"{seconds} 秒"

    def _apply_interval(self, value):
        value = max(5, min(3600, int(value)))
        if value == self._monitor_interval_seconds:
            self._update_monitor_indicator()
            return
        self._monitor_interval_seconds = value
        self._cancel_monitor_timer()
        if self._monitor_is_active():
            if self._busy or self._network_probe_active or self._monitor_checking:
                self._schedule_monitor(_MONITOR_QUICK_RETRY_MS)
            else:
                self._schedule_monitor(value * 1000)
        self._update_monitor_indicator()
        self._log(f"后台监测：检测间隔已设为 {self._interval_text()}（{value} 秒）")
        self._schedule_auto_save()

    def _apply_interval_from_entry(self):
        self._interval_apply_timer_id = None
        raw = self.entry_interval.get().strip()
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return
        if 5 <= value <= 3600 and value != self._monitor_interval_seconds:
            self._apply_interval(value)

    def _on_interval_changed(self, event=None):
        if self._interval_apply_timer_id:
            try:
                self.after_cancel(self._interval_apply_timer_id)
            except Exception:
                pass
        try:
            self._interval_apply_timer_id = self.after(
                450, self._apply_interval_from_entry)
        except Exception:
            self._interval_apply_timer_id = None

    def _on_interval_commit(self, event=None):
        if self._interval_apply_timer_id:
            try:
                self.after_cancel(self._interval_apply_timer_id)
            except Exception:
                pass
            self._interval_apply_timer_id = None
        raw = self.entry_interval.get().strip()
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = None
        if value is None or not 5 <= value <= 3600:
            self.entry_interval.delete(0, "end")
            self.entry_interval.insert(0, str(self._monitor_interval_seconds))
            self._log(
                f"后台监测：检测间隔需为 5–3600 秒，"
                f"已恢复为 {self._monitor_interval_seconds} 秒")
            return
        self.entry_interval.delete(0, "end")
        self.entry_interval.insert(0, str(value))
        if value != self._monitor_interval_seconds:
            self._apply_interval(value)

    def _monitor_delay_ms(self):
        base = max(1000, int(self._monitor_interval_seconds * 1000))
        if self._monitor_failures <= 0:
            return base
        exponent = min(self._monitor_failures - 1, 4)
        max_delay = max(_MONITOR_RETRY_MAX_MS, base)
        return min(max_delay, base * (2 ** exponent))

    def _update_monitor_indicator(self):
        """更新活动条空闲文案与配置页提示，不主动发起检测。"""
        idle_text = "STANDBY"
        if self._background_monitor:
            if self._monitor_paused or self._monitor_suspended:
                idle_text = "PAUSED"
            elif not self._monitor_window_is_open():
                idle_text = "OFF HOURS"
            else:
                idle_text = "MONITOR ON"
        if self._activity_bar is not None:
            try:
                self._activity_bar.set_idle_text(idle_text)
            except Exception:
                pass
        if hasattr(self, "lbl_monitor_hint"):
            if self._monitor_paused:
                reason = self._monitor_pause_reason or "手动注销"
                hint = f"{reason}，已暂停自动重连；点击「一键登录」或重新开启监测可恢复"
            elif self._monitor_suspended:
                reason = self._monitor_suspend_reason or "需要手动处理"
                hint = f"自动重连已暂停：{reason}；点击「一键登录」、保存配置或重新开启监测可恢复"
            elif self._monitor_schedule_enabled:
                window = self._monitor_window_text()
                if self._monitor_window_is_open():
                    hint = (f"监测时段 {window}；断线自动登录，幽灵会话自动重连；"
                            "手动注销后暂停自动重连")
                else:
                    hint = (f"当前不在监测时段（{window}），程序仍在后台运行，"
                            "不自动检测；到点自动恢复")
            else:
                hint = (f"每 {self._interval_text()}检测一次；断线自动登录，"
                        "幽灵会话自动重连；手动注销后暂停自动重连")
            try:
                self.lbl_monitor_hint.configure(text=hint)
            except Exception:
                pass
        if hasattr(self, "lbl_silent_hint"):
            if self._background_monitor:
                hint = "后台监测开启时，本项会让开机自启隐藏到系统托盘并持续监测，不会自动退出"
            else:
                hint = "开启后，开机自启动只自动登录校园网，不显示此窗口"
            try:
                self.lbl_silent_hint.configure(text=hint)
            except Exception:
                pass

    def _cancel_monitor_timer(self):
        timer = self._monitor_timer_id
        if timer:
            self._monitor_timer_id = None
            try:
                self.after_cancel(timer)
            except Exception:
                pass

    def _schedule_monitor(self, delay_ms=None):
        self._cancel_monitor_timer()
        if self._quitting or not self._monitor_is_active():
            return
        if not self._monitor_window_is_open():
            delay_ms = self._monitor_next_wake_ms()
        elif delay_ms is None:
            delay_ms = self._monitor_delay_ms()
        self._monitor_timer_id = self.after(
            max(100, int(delay_ms)), self._on_monitor_tick)

    def _resume_monitor(self, log_message=None, immediate=False):
        """清除暂停/挂起状态，恢复后台自动重连。"""
        was_paused = self._monitor_paused or self._monitor_suspended
        self._monitor_paused = False
        self._monitor_suspended = False
        self._monitor_suspend_reason = ""
        self._monitor_pause_reason = "手动注销"
        self._monitor_failures = 0
        self._monitor_ghost_streak = 0
        self._update_monitor_indicator()
        if not self._background_monitor:
            return
        if log_message and was_paused:
            self._log(log_message)
        self._schedule_monitor(_MONITOR_FAST_MS if immediate else None)

    def _resume_monitor_after_config_save(self):
        if self._background_monitor and self._monitor_suspended:
            self._resume_monitor("后台监测：配置已更新，自动重连已恢复", immediate=True)

    def _pause_monitor_for_manual_logout(self, log_message=None, reason="手动注销"):
        """暂停自动重连：本程序注销，或检测到最近有键鼠操作（可能外部手动注销）。"""
        if not self._background_monitor or self._quitting:
            return
        was_paused = self._monitor_paused
        self._cancel_monitor_timer()
        self._monitor_paused = True
        self._monitor_suspended = False
        self._monitor_suspend_reason = ""
        self._monitor_pause_reason = reason
        self._monitor_seen_online = False
        self._monitor_failures = 0
        self._monitor_ghost_streak = 0
        self._update_monitor_indicator()
        if not was_paused:
            self._log(log_message or (
                "后台监测：检测到手动注销，已暂停自动重连；"
                "点击「一键登录」或重新开启监测可恢复"))

    def _suspend_monitor(self, reason: str):
        """账号异常或幽灵会话持续无法恢复时，停止自动重连并提示用户。"""
        self._cancel_monitor_timer()
        self._monitor_suspended = True
        self._monitor_suspend_reason = reason
        self._monitor_seen_online = False
        self._update_monitor_indicator()
        self._log(f"后台监测：自动重连已暂停（{reason}）；点击「一键登录」或重新开启监测可恢复")

    def _on_monitor_changed(self):
        enabled = bool(self.switch_monitor.get())
        self._background_monitor = enabled
        self._monitor_epoch += 1
        if enabled:
            self._auto_retry_count = 0
            self._cancel_auto_retry()
            self._monitor_paused = False
            self._monitor_suspended = False
            self._monitor_suspend_reason = ""
            self._monitor_pause_reason = "手动注销"
            self._monitor_failures = 0
            self._monitor_ghost_streak = 0
            self._monitor_seen_online = bool(self._is_logged_in)
            self._monitor_non_campus_logged = False
            self._monitor_window_was_open = self._monitor_window_is_open()
            self._update_monitor_indicator()
            window_note = ""
            if self._monitor_schedule_enabled:
                window_note = f"；监测时段 {self._monitor_window_text()}"
                if not self._monitor_window_is_open():
                    window_note += "，当前不在时段内，程序将在后台等待"
            self._log(f"后台持续监测已开启（每 {self._interval_text()}检测一次"
                      f"{window_note}；手动注销后暂停自动重连）")
            self._schedule_monitor(
                max(1000, self._monitor_interval_seconds * 1000)
                if self._diag_mode else _MONITOR_FAST_MS)
        else:
            self._cancel_monitor_timer()
            self._monitor_paused = False
            self._monitor_suspended = False
            self._monitor_suspend_reason = ""
            self._monitor_pause_reason = "手动注销"
            self._update_monitor_indicator()
            self._log("后台持续监测已关闭")
        self._do_auto_save()

    def _on_schedule_changed(self):
        self._monitor_schedule_enabled = bool(self.switch_schedule.get())
        self._monitor_start_time = self.combo_start.get()
        self._monitor_end_time = self.combo_end.get()
        self._cancel_monitor_timer()
        self._sync_monitor_window_state()
        if self._monitor_is_active():
            self._schedule_monitor(_MONITOR_FAST_MS)
        self._do_auto_save()

    def _on_guard_changed(self):
        self._monitor_manual_logout_guard = bool(self.switch_guard.get())
        self._update_monitor_indicator()
        self._do_auto_save()

    def _on_close_minimize_changed(self):
        self._minimize_on_close = bool(self.switch_close.get())
        self._do_auto_save()

    def _on_monitor_tick(self):
        self._monitor_timer_id = None
        if self._quitting or not self._monitor_is_active():
            return
        if not self._sync_monitor_window_state():
            self._schedule_monitor()
            return
        if self._diag_mode:
            self._schedule_monitor(max(1000, self._monitor_interval_seconds * 1000))
            return
        if (self._busy or self._network_probe_active or self._monitor_checking
                or self._pending_login or self._auto_retry_timer_id):
            self._schedule_monitor(_MONITOR_QUICK_RETRY_MS)
            return
        self._monitor_start_check()

    def _monitor_start_check(self):
        if self._quitting or not self._monitor_is_active():
            return
        if not self._sync_monitor_window_state():
            self._schedule_monitor()
            return
        if self._busy or self._network_probe_active or self._monitor_checking:
            self._schedule_monitor(_MONITOR_QUICK_RETRY_MS)
            return
        self._monitor_checking = True
        epoch = self._monitor_epoch
        cfg = load_config()

        def _run():
            try:
                ghost = False
                campus = True
                if cfg.get("isp") == "student_free":
                    status = check_portal_online(cfg.get("server", ""))
                    online = status.get("online") is True
                    campus_value = status.get("campus")
                    campus = (bool(campus_value) if campus_value is not None
                              else status.get("online") is not None)
                    logs = ["校内免费资源模式：查询校内认证状态（chkstatus）"]
                    if online:
                        logs.append("  chkstatus → 已在线")
                    elif status.get("online") is False:
                        logs.append(f"  chkstatus → 未在线（result={status.get('result')}）")
                    else:
                        logs.append(f"  chkstatus → 无法确认：{status.get('error', '')}")
                else:
                    online, logs = self._probe_network()
                    logs = list(logs)
                    campus = bool(online)
                    if not online:
                        # 只有看到校园网门户劫持痕迹才继续探测 10.255.0.19；
                        # 家庭/其他网络没外网时不应向校园网服务器发登录请求。
                        campus = self._logs_indicate_campus_portal(logs)
                        if campus:
                            status = check_portal_online(cfg.get("server", ""))
                            campus_value = status.get("campus")
                            if campus_value is None:
                                campus_value = status.get("online") is not None
                            campus = bool(campus_value)
                            if status.get("online") is True:
                                ghost = True
                                logs.append("  门户 chkstatus → 已在线（外网仍不可用）")
                            elif status.get("online") is False:
                                logs.append(f"  门户 chkstatus → 未在线（result={status.get('result')}）")
                            else:
                                logs.append(f"  门户 chkstatus → 无法确认：{status.get('error', '')}")
                        else:
                            logs.append("  未检测到校园网门户，可能未连接校园网")
            except Exception as e:
                online, ghost, logs, campus = (
                    False, False, [f"后台检测出错: {str(e)[:100]}"], False)
            self.after(0, lambda: self._handle_monitor_check(
                online, ghost, list(logs), epoch, cfg, campus))

        threading.Thread(target=_run, daemon=True).start()

    def _handle_monitor_check(self, online, ghost, logs, epoch, cfg, campus=True):
        self._monitor_checking = False
        if self._quitting or not self._monitor_is_active():
            return
        if epoch != self._monitor_epoch or self._busy or self._pending_login:
            self._schedule_monitor(_MONITOR_QUICK_RETRY_MS)
            return
        window_open = self._sync_monitor_window_state()
        if online:
            changed = (not self._is_logged_in) or self._connection_state != "online"
            self._is_logged_in = True
            self._connection_state = "online"
            self._monitor_seen_online = True
            self._monitor_non_campus_logged = False
            self._monitor_failures = 0
            self._monitor_ghost_streak = 0
            self._set_status("已登录 ✓", "#2CC985")
            if changed:
                self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
                self._log("后台监测：连接正常")
            self._schedule_monitor()
            return
        if not window_open:
            # 检测期间正好离开监测时段：只更新状态，不启动自动登录/重连。
            self._is_logged_in = False
            self._connection_state = "ghost" if ghost else "offline"
            self._set_status("疑似幽灵会话" if ghost else "未登录",
                             "#FFA500" if ghost else "gray")
            self._schedule_monitor()
            return
        if not campus:
            self._is_logged_in = False
            self._connection_state = "offline"
            self._monitor_seen_online = False
            self._set_status("未连接校园网", "gray")
            if not self._monitor_non_campus_logged:
                self._monitor_non_campus_logged = True
                self._log(
                    "后台监测：外网不可用且未检测到校园网门户，"
                    "可能未连接校园网，不发送登录请求")
            self._schedule_monitor()
            return
        self._monitor_non_campus_logged = False
        if ghost:
            if self._monitor_ghost_streak >= _MONITOR_GHOST_LIMIT:
                self._suspend_monitor("连续多次检测到幽灵会话")
                return
            self._monitor_ghost_streak += 1
            self._is_logged_in = False
            self._connection_state = "ghost"
            self._set_status("疑似幽灵会话", "#FFA500")
            self._log("后台监测：检测到幽灵会话（门户显示在线但外网不可用），正在自动强制重连...")
            self._monitor_auto_recover(cfg, epoch)
            return
        self._is_logged_in = False
        self._connection_state = "offline"
        self._set_status("未登录", "gray")
        if self._should_guard_external_logout():
            self._set_status("已暂停自动重连", "#FFA500")
            self._pause_monitor_for_manual_logout(
                log_message=(
                    "后台监测：检测到最近有键鼠操作，疑似手动断开，已暂停自动重连；"
                    "如非手动断开，请点击「一键登录」或重新开启监测"),
                reason="检测到最近有键鼠操作，可能为手动断开")
            return
        self._log("后台监测：检测到校园网断开，正在自动登录...")
        self._monitor_auto_login(cfg, epoch)

    def _monitor_auto_login(self, cfg, epoch):
        if self._quitting or not self._monitor_is_active():
            return
        if not self._monitor_window_is_open():
            self._schedule_monitor()
            return
        if epoch != self._monitor_epoch or self._busy or self._pending_login:
            self._schedule_monitor(_MONITOR_QUICK_RETRY_MS)
            return
        if not cfg.get("username") or not cfg.get("password"):
            self._suspend_monitor("未配置账号或密码")
            return
        self._monitor_epoch += 1
        action_epoch = self._monitor_epoch
        self._cancel_auto_retry()
        self._current_op = "login"
        self._set_buttons_enabled(False)
        self._set_status("自动登录中...", "#FFA500")
        self._log("后台监测：正在发送登录请求...")

        def _run():
            try:
                result = self._do_login_with_verify(cfg)
            except Exception as e:
                result = {"success": False, "message": f"自动登录异常: {e}", "retryable": True}
            self.after(0, lambda: self._handle_monitor_login_result(
                result, cfg, action_epoch))

        threading.Thread(target=_run, daemon=True).start()

    def _remember_login_result(self, result):
        """Keep the latest login result for the read-only network diagnostics."""
        try:
            self._last_login_result = dict(result) if isinstance(result, dict) else None
            self._last_login_at = datetime.datetime.now()
        except Exception:
            self._last_login_result = None
            self._last_login_at = None

    def _handle_monitor_login_result(self, result, cfg, action_epoch):
        self._set_buttons_enabled(True)
        self._remember_login_result(result)
        self._cancel_startup_retry(reset=True)
        user_intervened = action_epoch != self._monitor_epoch
        if result.get("ghost"):
            self._is_logged_in = False
            self._connection_state = "ghost"
            self._set_status("疑似幽灵会话", "#FFA500")
            self._log(result.get("message", "登录后外网仍不可用（疑似幽灵会话）"))
            self._log("后台监测：准备自动强制重连...")
            if user_intervened or not self._monitor_is_active():
                return
            if not self._monitor_window_is_open():
                self._schedule_monitor()
                return
            if self._monitor_ghost_streak >= _MONITOR_GHOST_LIMIT:
                self._suspend_monitor("连续多次检测到幽灵会话")
                return
            self._monitor_ghost_streak += 1
            self._monitor_auto_recover(cfg, self._monitor_epoch)
            return
        if result.get("success"):
            self._is_logged_in = True
            self._connection_state = "online"
            self._monitor_seen_online = True
            self._monitor_failures = 0
            self._monitor_ghost_streak = 0
            self._set_status("已登录 ✓", "#2CC985")
            self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
            self._log("后台监测：自动登录成功，继续监测")
            if not user_intervened and self._monitor_is_active():
                self._schedule_monitor()
            return
        self._is_logged_in = False
        self._connection_state = "offline"
        self._set_status("登录失败 ✗", "#FF6B6B")
        self._log(result.get("message", "自动登录失败"))
        if user_intervened or not self._monitor_is_active():
            return
        if not self._monitor_window_is_open():
            self._schedule_monitor()
            return
        if result.get("retryable", True) is False:
            self._suspend_monitor("账号或配置异常")
            return
        self._monitor_failures += 1
        delay = (_MONITOR_LOGIN_FIRST_RETRY_MS
                 if self._monitor_failures <= 1 else self._monitor_delay_ms())
        self._log(f"后台监测：将在 {max(1, delay // 1000)} 秒后重试")
        self._schedule_monitor(delay)

    def _monitor_auto_recover(self, cfg, epoch):
        if self._quitting or not self._monitor_is_active():
            return
        if not self._monitor_window_is_open():
            self._schedule_monitor()
            return
        if epoch != self._monitor_epoch or self._busy or self._pending_login:
            self._schedule_monitor(_MONITOR_QUICK_RETRY_MS)
            return
        self._monitor_epoch += 1
        action_epoch = self._monitor_epoch
        self._cancel_auto_retry()
        self._current_op = "reconnect"
        self._set_buttons_enabled(False)
        self._set_status("自动重连中...", "#FFA500")
        self._log("后台监测：正在自动强制重连（清除幽灵会话）...")

        def _run():
            try:
                self._log_async("  → 正在注销旧会话...")
                logout_result = send_logout_request(cfg["server"])
                self._log_async(f"  → 注销结果: {logout_result.get('message', '')}")
                if not logout_result.get("success"):
                    self._log_async("  → 注销未确认，重试一次...")
                    logout_result = send_logout_request(cfg["server"])
                    self._log_async(f"  → 重试注销: {logout_result.get('message', '')}")
                self._log_async("  → 正在重新登录...")
                result = self._do_login_with_verify(cfg)
                result["logout_message"] = logout_result.get("message", "")
            except Exception as e:
                result = {"success": False, "message": f"自动重连异常: {e}", "retryable": True}
            self.after(0, lambda: self._handle_monitor_reconnect_result(
                result, cfg, action_epoch))

        threading.Thread(target=_run, daemon=True).start()

    def _handle_monitor_reconnect_result(self, result, cfg, action_epoch):
        self._set_buttons_enabled(True)
        user_intervened = action_epoch != self._monitor_epoch
        if result.get("ghost"):
            self._is_logged_in = False
            self._connection_state = "ghost"
            self._set_status("重连后仍不通", "#FFA500")
            self._log(result.get("message", "重连后外网仍不通"))
            if user_intervened or not self._monitor_is_active():
                return
            if not self._monitor_window_is_open():
                self._schedule_monitor()
                return
            self._monitor_failures += 1
            delay = self._monitor_delay_ms()
            self._log(f"后台监测：将在 {max(1, delay // 1000)} 秒后再次检测")
            self._schedule_monitor(delay)
            return
        if result.get("success"):
            self._is_logged_in = True
            self._connection_state = "online"
            self._monitor_seen_online = True
            self._monitor_failures = 0
            self._monitor_ghost_streak = 0
            self._set_status("已登录 ✓", "#2CC985")
            self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
            self._log("后台监测：自动重连成功，继续监测")
            if not user_intervened and self._monitor_is_active():
                self._schedule_monitor()
            return
        self._is_logged_in = False
        self._connection_state = "offline"
        self._set_status("重连失败 ✗", "#FF6B6B")
        self._log(result.get("message", "自动重连失败"))
        if user_intervened or not self._monitor_is_active():
            return
        if not self._monitor_window_is_open():
            self._schedule_monitor()
            return
        if result.get("retryable", True) is False:
            self._suspend_monitor("账号或配置异常")
            return
        self._monitor_failures += 1
        delay = self._monitor_delay_ms()
        self._log(f"后台监测：将在 {max(1, delay // 1000)} 秒后再次检测")
        self._schedule_monitor(delay)

    # ==================== 登录/注销逻辑 ====================

    def _log(self, msg: str):
        now = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_text.insert("end", f"[{now}] {msg}\n")
        self.log_text.see("end")

    def _log_async(self, msg: str):
        """从后台线程安全地写日志"""
        self.after(0, lambda: self._log(msg))

    def _set_status(self, text: str, color: str = "gray"):
        mapped = _STATUS_COLORS.get(color, color)
        self.lbl_status.configure(text=text, text_color=mapped)
        self.lbl_status_dot.set_color(mapped)

    def _set_buttons_enabled(self, enabled: bool):
        self._busy = not enabled
        if enabled:
            self._current_op = None
        state = "normal" if enabled else "disabled"
        # Keep login clickable while another operation is running, so a
        # follow-up login click can be queued instead of silently swallowed.
        self.btn_login.configure(state="normal")
        self.btn_logout.configure(state=state)
        self.btn_reconnect.configure(state=state)
        self.btn_refresh.configure(state=state)
        if enabled and self._pending_login:
            if self._pending_timer_id:
                try:
                    self.after_cancel(self._pending_timer_id)
                except Exception:
                    pass
            self._pending_timer_id = self.after(160, self._run_pending_login)

    def _run_pending_login(self):
        self._pending_timer_id = None
        if not self._pending_login:
            return
        if self._busy:
            self._pending_timer_id = self.after(160, self._run_pending_login)
            return
        self._pending_login = False
        self._on_login()

    # ---- 登录 ----

    def _cancel_auto_retry(self):
        if self._auto_retry_timer_id:
            try:
                self.after_cancel(self._auto_retry_timer_id)
            except Exception:
                pass
            self._auto_retry_timer_id = None

    def _on_login(self):
        self._manual_action_started = True
        self._cancel_startup_retry(reset=True)
        self._monitor_epoch += 1
        self._cancel_monitor_timer()
        self._resume_monitor("后台监测：检测到手动登录，自动重连已恢复", immediate=True)
        # Never send a duplicate login when the app already knows it is online,
        # including while diagnostic mode is active.
        if not self._busy and self._is_logged_in:
            self._monitor_seen_online = True
            self._log("当前已在线，无需重复登录；如需刷新状态请点击「刷新」")
            self._set_status("已登录 ✓", "#2CC985")
            return
        if self._diag_mode:
            if self._busy:
                self._log("已有操作进行中，请稍候再登录")
                return
            self._diag_wrap_login()
            return
        # 用户手动登录：取消尚未执行的自动重试，避免重复请求
        self._auto_retry_count = 0
        self._cancel_auto_retry()
        self._start_login(auto=False)

    def _start_login(self, auto: bool = False):
        if self._busy:
            if (not auto and self._current_op in ("logout", "refresh")
                    and not self._pending_login):
                # The user clicked login while logout/refresh is still running.
                # Queue it instead of dropping the click silently.
                self._pending_login = True
                self._set_status("已记录登录请求，等待当前操作完成...", "#FFA500")
                self._log("已记录登录请求，当前操作完成后自动执行")
            return

        self._pending_login = False
        if self._pending_timer_id:
            try:
                self.after_cancel(self._pending_timer_id)
            except Exception:
                pass
            self._pending_timer_id = None

        if self._is_logged_in:
            self._log("当前已在线，无需重复登录；如需刷新状态请点击「刷新」")
            self._set_status("已登录 ✓", "#2CC985")
            return

        cfg = load_config()
        if not cfg.get("username") or not cfg.get("password"):
            messagebox.showwarning("提示", "请先在「配置」页填写账号和密码")
            self.tabview.set("配置")
            return

        self._monitor_epoch += 1
        self._cancel_monitor_timer()
        self._current_op = "login"
        self._set_buttons_enabled(False)
        if auto:
            self._log("启动自动登录：正在发送登录请求...")
        else:
            self._log("正在发送登录请求...")
        self._set_status("登录中...", "#FFA500")

        def _do_login():
            result = self._do_login_with_verify(cfg)
            self.after(0, lambda: self._handle_login_result(result, auto))

        threading.Thread(target=_do_login, daemon=True).start()

    def _schedule_auto_retry(self):
        if self._auto_retry_count >= _AUTO_RETRY_LIMIT:
            self._log("自动登录重试次数已用完，请检查网络后手动登录")
            return
        first = self._auto_retry_count == 0
        self._auto_retry_count += 1
        delay_ms = (min(_AUTO_RETRY_DELAY_MS, _AUTO_RETRY_FIRST_DELAY_MS)
                    if first else _AUTO_RETRY_DELAY_MS)
        delay_seconds = max(1, delay_ms // 1000)
        self._log(f"将在 {delay_seconds} 秒后自动重试（{self._auto_retry_count}/{_AUTO_RETRY_LIMIT}）")
        self._set_status("等待网络...", "#FFA500")
        self._auto_retry_timer_id = self.after(delay_ms, self._retry_auto_login)

    def _retry_auto_login(self):
        self._auto_retry_timer_id = None
        if self._is_logged_in:
            return
        if self._busy:
            self._log("检测到其他操作正在进行，取消本次自动重试")
            return
        self._log("正在重试自动登录...")
        self._start_login(auto=True)

    def _handle_login_result(self, result: dict, auto: bool = False):
        self._set_buttons_enabled(True)
        self._remember_login_result(result)
        self._cancel_startup_retry(reset=True)
        self._cancel_auto_retry()
        if result.get("ghost"):
            # 服务器返回在线，但外网不通（幽灵会话）
            self._is_logged_in = False
            self._connection_state = "ghost"
            self._set_status("疑似幽灵会话", "#FFA500")
            self._log(result.get("message", "疑似幽灵会话"))
            for line in result.get("probe_logs", []):
                self._log(line)
            if self._monitor_is_active() and self._monitor_window_is_open():
                if self._monitor_ghost_streak >= _MONITOR_GHOST_LIMIT:
                    self._suspend_monitor("连续多次检测到幽灵会话")
                else:
                    self._monitor_ghost_streak += 1
                    self._log("后台监测：准备自动强制重连...")
                    self._monitor_auto_recover(load_config(), self._monitor_epoch)
            elif self._monitor_is_active():
                self._log("后台监测：当前不在监测时段，不自动重连；如需恢复请手动点击「强制重连」")
                self._schedule_monitor()
            else:
                self._log("建议点击「强制重连」")
            return
        if result["success"]:
            self._is_logged_in = True
            self._connection_state = "online"
            self._monitor_seen_online = True
            self._auto_retry_count = 0
            self._monitor_failures = 0
            self._monitor_ghost_streak = 0
            self._set_status("已登录 ✓", "#2CC985")
            self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
            self._log(result.get("message", "登录成功"))
            if self._monitor_is_active():
                self._schedule_monitor()
            return

        self._is_logged_in = False
        self._connection_state = "offline"
        self._set_status("登录失败 ✗", "#FF6B6B")
        # 账号密码错误时弹窗提示（自动登录启动时不弹窗打扰）
        msg = result.get("message", "")
        if not auto:
            account_check = classify_login_result(result)
            category = account_check.get("category")
            if category in ("arrears", "disabled", "kicked", "limit", "binding"):
                messagebox.showerror(
                    "登录失败",
                    f"{account_check.get('title', '登录失败')}\n\n"
                    f"{account_check.get('detail', '')}")
            elif category == "password" or "密码" in msg or result.get("raw_result") == 0:
                messagebox.showerror("登录失败", "账号或密码错误，请检查配置")
        self._log(result.get("message", "登录失败"))
        if not auto:
            self._log("提示：可打开「断网诊断」查看可能的断网原因")

        if auto:
            if self._monitor_is_active() and self._monitor_window_is_open():
                if result.get("retryable", True):
                    self._monitor_failures += 1
                    self._log(f"后台监测：将在 {max(1, self._monitor_delay_ms() // 1000)} 秒后重试")
                    self._schedule_monitor()
                else:
                    self._suspend_monitor("账号或配置异常")
            elif self._monitor_is_active():
                self._schedule_monitor()
            elif result.get("retryable", True):
                self._schedule_auto_retry()
            else:
                self._log("登录失败且无法通过重试恢复，已停止自动重试")
        elif self._monitor_is_active():
            if result.get("retryable", True) is False:
                self._suspend_monitor("账号或配置异常")
            elif not self._monitor_window_is_open():
                self._schedule_monitor()
            else:
                self._monitor_failures += 1
                self._log(f"后台监测：将在 {max(1, self._monitor_delay_ms() // 1000)} 秒后重试")
                self._schedule_monitor()

    # ---- 注销 ----

    def _on_logout(self):
        self._manual_action_started = True
        if self._busy:
            self._log("已有操作进行中，请稍候再注销")
            return

        self._monitor_epoch += 1
        self._cancel_monitor_timer()
        self._auto_retry_count = 0
        self._cancel_auto_retry()
        if self._pending_login:
            self._pending_login = False
            if self._pending_timer_id:
                try:
                    self.after_cancel(self._pending_timer_id)
                except Exception:
                    pass
                self._pending_timer_id = None

        if self._connection_state == "offline" and not self._is_logged_in:
            if self._background_monitor:
                self._set_status("已注销", "gray")
                self._pause_monitor_for_manual_logout()
            elif self.lbl_status.cget("text") != "已注销":
                self._set_status("未登录", "gray")
            self._log("当前已是未登录/注销状态，无需重复注销")
            return

        if self._diag_mode:
            self._diag_wrap_logout()
            return

        cfg = load_config()
        self._current_op = "logout"
        self._set_buttons_enabled(False)
        self._log("正在发送注销请求...")
        self._set_status("注销中...", "#FFA500")

        def _do_logout():
            result = send_logout_request(cfg["server"])
            self.after(0, lambda: self._handle_logout_result(result))

        threading.Thread(target=_do_logout, daemon=True).start()

    def _handle_logout_result(self, result: dict):
        self._set_buttons_enabled(True)
        if result["success"]:
            self._is_logged_in = False
            self._connection_state = "offline"
            self._set_status("已注销", "gray")
        else:
            self._is_logged_in = True
            self._connection_state = "unknown"
            self._set_status("注销失败", "#FF6B6B")
            if self._monitor_is_active():
                self._schedule_monitor(_MONITOR_QUICK_RETRY_MS)
        self._log(result["message"])
        if result["success"]:
            self._pause_monitor_for_manual_logout()

    def _do_login_with_verify(self, cfg: dict) -> dict:
        """发送登录请求，成功后验证真实联网（检测幽灵会话）。在后台线程调用。"""
        url = build_login_url(cfg["username"], cfg["password"], cfg["isp"], cfg["server"])
        result = send_login_request(url, cfg["server"])
        if result.get("success"):
            if cfg.get("isp") == "student_free":
                # 校内免费资源通常只有内网，不能用外网探测判定登录是否成功。
                self.after(0, lambda: self._log(
                    "校内免费资源模式：登录请求成功，已跳过外网验证"))
                result["probe_logs"] = ["校内免费资源模式：无需外网验证"]
                return result
            # Give the UI visible progress while the follow-up internet probe runs.
            self.after(0, lambda: self._set_status("验证网络...", "#FFA500"))
            self.after(0, lambda: self._log("登录请求已成功，正在验证外网..."))
            ok, probe_logs = self._verify_real_internet()
            probe_logs = list(probe_logs or [])
            # 刚登录后 BRAS/计费同步和校园门户可能还没完全就绪，立即判定幽灵会话
            # 会误报；失败后短暂等待再复测一次。
            if not ok:
                time.sleep(1.8)
                self.after(0, lambda: self._log("登录后首次外网验证未通过，稍后复测..."))
                ok, retry_logs = self._verify_real_internet()
                probe_logs.extend(retry_logs or [])
            result["probe_logs"] = probe_logs
            if not ok:
                result["ghost"] = True
                result["message"] = "服务器返回已登录，但外网仍不通（疑似幽灵会话）"
        return result

    def _verify_real_internet(self) -> tuple:
        """登录后验证真实联网。返回 (是否可上网, 探测日志)。"""
        return self._probe_network()

    def _on_reconnect(self):
        """强制重连：先注销旧会话，再重新登录（用于解决幽灵会话）"""
        self._manual_action_started = True
        if self._busy:
            self._log("已有操作进行中，请稍候再重连")
            return
        self._monitor_epoch += 1
        self._cancel_monitor_timer()
        self._resume_monitor("后台监测：检测到手动重连，自动重连已恢复", immediate=True)
        if self._pending_login:
            self._pending_login = False
            if self._pending_timer_id:
                try:
                    self.after_cancel(self._pending_timer_id)
                except Exception:
                    pass
                self._pending_timer_id = None
        self._auto_retry_count = 0
        self._cancel_auto_retry()
        cfg = load_config()
        if not cfg.get("username") or not cfg.get("password"):
            messagebox.showwarning("提示", "请先在「配置」页填写账号和密码")
            self.tabview.set("配置")
            return

        self._current_op = "reconnect"
        self._set_buttons_enabled(False)
        self._log("强制重连开始")
        self._set_status("重连中...", "#FFA500")

        def _run():
            self._log_async("  → 正在注销旧会话...")
            logout_result = send_logout_request(cfg["server"])
            self._log_async(f"  → 注销结果: {logout_result.get('message', '')}")
            if not logout_result.get("success"):
                # 旧会话可能残留；再试一次以尽量确保强制重连前已真正下线
                self._log_async("  → 注销未确认，重试一次...")
                logout_result = send_logout_request(cfg["server"])
                self._log_async(f"  → 重试注销: {logout_result.get('message', '')}")
            self._log_async("  → 正在重新登录...")
            result = self._do_login_with_verify(cfg)
            result["logout_message"] = logout_result.get("message", "")
            self.after(0, lambda: self._handle_reconnect_result(result))

        threading.Thread(target=_run, daemon=True).start()

    def _handle_reconnect_result(self, result: dict):
        self._set_buttons_enabled(True)
        if result.get("ghost"):
            self._is_logged_in = False
            self._connection_state = "ghost"
            self._set_status("重连后仍不通", "#FFA500")
            self._log(result.get("message", "重连后外网仍不通"))
            for line in result.get("probe_logs", []):
                self._log(line)
            if self._monitor_is_active() and self._monitor_window_is_open():
                self._monitor_ghost_streak += 1
                if self._monitor_ghost_streak >= _MONITOR_GHOST_LIMIT:
                    self._suspend_monitor("连续多次检测到幽灵会话")
                else:
                    self._monitor_failures += 1
                    delay = self._monitor_delay_ms()
                    self._log(f"后台监测：将在 {max(1, delay // 1000)} 秒后再次检测")
                    self._schedule_monitor(delay)
            elif self._monitor_is_active():
                self._schedule_monitor()
        elif result["success"]:
            self._is_logged_in = True
            self._connection_state = "online"
            self._monitor_seen_online = True
            self._monitor_failures = 0
            self._monitor_ghost_streak = 0
            self._set_status("已重连 ✓", "#2CC985")
            self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
            self._log(result.get("message", "重连成功"))
            if self._monitor_is_active():
                self._schedule_monitor()
        else:
            self._is_logged_in = False
            self._connection_state = "offline"
            self._set_status("重连失败 ✗", "#FF6B6B")
            self._log(result.get("message", "重连失败"))
            if self._monitor_is_active():
                if result.get("retryable", True) is False:
                    self._suspend_monitor("账号或配置异常")
                elif not self._monitor_window_is_open():
                    self._schedule_monitor()
                else:
                    self._monitor_failures += 1
                    delay = self._monitor_delay_ms()
                    self._log(f"后台监测：将在 {max(1, delay // 1000)} 秒后再次检测")
                    self._schedule_monitor(delay)

    # ==================== 诊断模式 ====================

    def _toggle_diag_mode(self):
        """切换诊断模式"""
        self._monitor_epoch += 1
        self._cancel_monitor_timer()
        self._diag_mode = not self._diag_mode
        if self._diag_mode:
            self.btn_diag.set_variant("danger")
            self.btn_diag.configure(text="退出诊断")
            self.lbl_diag.configure(text="● 诊断中")
            self._log("=" * 40)
            self._log("诊断模式已开启")
            self._log("点击刷新/登录/注销按钮查看原始响应")
            self._log("=" * 40)
        else:
            self.btn_diag.set_variant("ghost")
            self.btn_diag.configure(text="诊断")
            self.lbl_diag.configure(text="")
            self._log("诊断模式已关闭")
            if self._monitor_is_active():
                self._schedule_monitor(_MONITOR_FAST_MS)

    def _diag_show(self, title: str, url: str, raw: str):
        """在日志区显示诊断信息"""
        self._log(f"\n{'='*40}")
        self._log(f"[诊断] {title}")
        self._log(f"URL: {mask_url(url)[:120]}")
        self._log(f"响应:\n{raw[:2000]}")
        self._log(f"{'='*40}\n")

    def _run_diag_thread(self, runner):
        """Run a diagnostic request while driving the shared activity indicator."""
        self._diag_jobs += 1

        def _wrapped():
            try:
                runner()
            except Exception as exc:
                self.after(0, lambda: self._log(f"[诊断] 请求失败: {exc}"))
            finally:
                self.after(0, self._finish_diag_job)

        threading.Thread(target=_wrapped, daemon=True).start()

    def _finish_diag_job(self):
        self._diag_jobs = max(0, self._diag_jobs - 1)

    def _apply_diag_refresh_state(self, is_portal: bool):
        self._is_logged_in = not is_portal
        self._connection_state = "offline" if is_portal else "online"
        self._set_status("未登录" if is_portal else "已登录 ✓",
                         "gray" if is_portal else "#2CC985")

    def _diag_wrap_refresh(self):
        """诊断模式下的刷新：检测外网，显示原始响应"""
        self._set_status("检测中...", "#FFA500")
        self._log("[诊断] 刷新 → 检测外网访问...")

        def _run():
            try:
                import urllib.request
                req = urllib.request.Request("http://www.baidu.com", headers={"User-Agent": "Mozilla/5.0"})
                resp = urllib.request.urlopen(req, timeout=4)
                content = resp.read(1000).decode("utf-8", errors="replace")
                resp.close()

                portal_kw = ["10.255.0.19", "Dr.COM", "请输入账号", "教职工请选择", "学生请选择"]
                is_portal = any(kw in content for kw in portal_kw)
                verdict = "被劫持 → 未登录" if is_portal else "真实网站 → 已登录"

                info = f"URL: http://www.baidu.com\n\n响应内容 (前300字节):\n{content}\n\n判断: {verdict}"
                self.after(0, lambda: self._diag_show("外网检测", "http://www.baidu.com", info))
                self.after(0, lambda: self._apply_diag_refresh_state(is_portal))
            except Exception as e:
                info = f"请求失败: {e}"
                self.after(0, lambda: self._diag_show("外网检测", "http://www.baidu.com", info))

        self._run_diag_thread(_run)

    def _diag_wrap_login(self):
        """诊断模式下的登录：发送登录请求，显示原始响应"""
        cfg = load_config()
        if not cfg.get("username") or not cfg.get("password"):
            messagebox.showwarning("提示", "请先在「配置」页填写账号和密码")
            self.tabview.set("配置")
            return

        self._set_status("登录中...", "#FFA500")
        self._log("[诊断] 登录 → 发送登录请求...")

        def _run():
            url = build_login_url(cfg["username"], cfg["password"], cfg["isp"], cfg["server"])
            result = send_login_request(url, cfg["server"])
            raw = result.get("raw", "")
            safe_url = mask_url(url)
            info = f"URL: {safe_url}\n\n服务器响应:\n{raw[:2000]}"
            self.after(0, lambda: self._diag_show("登录请求", safe_url, info))
            self.after(0, lambda: self._apply_diag_state("login", result))

        self._run_diag_thread(_run)

    def _diag_wrap_logout(self):
        """诊断模式下的注销：发送注销请求，显示原始响应"""
        cfg = load_config()
        self._set_status("注销中...", "#FFA500")
        self._log("[诊断] 注销 → 发送注销请求...")

        def _run():
            url = build_logout_url(cfg["server"])
            result = send_logout_request(cfg["server"])
            raw = result.get("raw", "")
            info = f"URL: {url}\n\n服务器响应:\n{raw[:2000]}"
            self.after(0, lambda: self._diag_show("注销请求", url, info))
            self.after(0, lambda: self._apply_diag_state("logout", result))

        self._run_diag_thread(_run)

    def _apply_diag_state(self, action: str, result: dict):
        """Diagnostic actions still keep the visible connection state honest."""
        success = bool(result.get("success"))
        if action == "login":
            self._is_logged_in = success
            self._connection_state = "online" if success else "offline"
            if success:
                self._monitor_seen_online = True
                self._set_status("已登录 ✓", "#2CC985")
                self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
            else:
                self._set_status("登录失败 ✗", "#FF6B6B")
        else:
            if success:
                self._is_logged_in = False
                self._connection_state = "offline"
                self._set_status("已注销", "gray")
            else:
                self._is_logged_in = True
                self._connection_state = "unknown"
                self._set_status("注销失败", "#FF6B6B")
        self._log(result.get("message", "诊断请求完成"))

    def _auto_login_on_startup(self):
        """启动时尝试登录（有配置且尚未在线时）"""
        cfg = load_config()
        if not cfg.get("username") or not cfg.get("password"):
            self._log("未配置账号，请在「配置」页填写")
            return
        if self._is_logged_in:
            self._log("当前已在线，跳过启动自动登录")
            return
        if self._busy:
            self._log("已有操作进行，跳过启动自动登录")
            return
        self._auto_retry_count = 0
        self._log("启动自动登录...")
        self._start_login(auto=True)

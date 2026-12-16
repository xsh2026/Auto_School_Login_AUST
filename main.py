"""
AUST 校园网自动登录工具 — 程序入口
"""

import sys
import os
import argparse
import traceback

try:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
except NameError:
    BASE_DIR = os.getcwd()

SRC_DIR = os.path.join(BASE_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--silent", action="store_true",
                        help="静默模式：自动登录后退出，不显示窗口；开启后台监测时改为最小化后台运行")
    args = parser.parse_args()

    if args.silent:
        monitor_enabled = False
        try:
            from core.config import load_config
            monitor_enabled = bool(load_config().get("background_monitor"))
        except Exception:
            pass
        if monitor_enabled:
            # 后台监测需要持续运行并保留手动注销/关闭窗口的入口，
            # 因此以最小化 GUI 的方式启动，而不是登录后退出。
            _run_gui(start_minimized=True)
        else:
            _run_silent()
    else:
        _run_gui()


_GUI_MUTEX_NAME = "Local\\AUST_School_Login_GUI"


def _acquire_gui_lock():
    """单实例锁：避免多个窗口/后台监测实例同时登录。

    返回 True 表示无需锁定（非 Windows）或加锁成功；返回 None 表示已有实例，
    此时应直接退出。加锁失败时放行，避免因为系统 API 异常导致程序完全打不开。
    """
    if os.name != "nt":
        return True
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool
        handle = kernel32.CreateMutexW(None, False, _GUI_MUTEX_NAME)
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            if not _activate_existing_window():
                _show_info(
                    "AUST 校园网自动登录已在运行。\n\n"
                    "请从任务栏打开现有窗口；如需重启，请先退出已有程序。",
                    "程序已在运行")
            return None
        return handle
    except Exception:
        return True


def _release_gui_lock(handle):
    if os.name != "nt" or not handle or handle is True:
        return
    try:
        import ctypes
        ctypes.WinDLL("kernel32").CloseHandle(handle)
    except Exception:
        pass


def _activate_existing_window() -> bool:
    """把已运行窗口从后台恢复；失败时由调用方退回文字提示。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        hwnd = user32.FindWindowW(None, "AUST 校园网自动登录")
        if not hwnd:
            return False
        # A window hidden to the tray may be withdrawn; SW_SHOW first then restore.
        user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _run_gui(start_minimized: bool = False):
    lock = _acquire_gui_lock()
    if lock is None:
        return
    try:
        from ui.main_window import MainWindow
        app = MainWindow(start_minimized=start_minimized)
        app.mainloop()
    except ImportError as e:
        _show_error(f"缺少依赖: {e}\n\n请运行: pip install customtkinter requests Pillow")
    except Exception as e:
        _show_error(f"程序启动失败:\n{e}\n\n{traceback.format_exc()}")
    finally:
        _release_gui_lock(lock)


# 静默登录重试参数
# 开机后先等一段时间给 WiFi / DHCP 留出时间；前几分钟快速重试，
# 之后放慢频率，总时长可由 config.json 里的 silent_retry_minutes 配置（默认 60 分钟）。
_INITIAL_DELAY = 20         # 首次尝试前的等待（秒）
_FAST_RETRY_INTERVAL = 20   # 初始快速重试间隔（秒）
_FAST_WINDOW = 180          # 快速重试阶段持续时间（秒）
_RETRY_INTERVAL = 60        # 之后的常规重试间隔（秒）
_DEFAULT_RETRY_MINUTES = 60
_LOG_MAX_BYTES = 512 * 1024 # 静默日志超过 512KB 时自动轮转


def _run_silent():
    """静默模式：开机后自动登录，失败则重试，成功或超时后退出。"""
    import time

    try:
        from core.login import (
            build_login_url,
            send_login_request,
            check_login_status,
            portal_reachable,
            internet_reachable,
        )
        from core.config import load_config
    except ImportError as e:
        _log_silent(f"导入模块失败: {e}")
        return

    cfg = load_config()
    username = cfg.get("username", "")
    password = cfg.get("password", "")

    if not username or not password:
        _log_silent("未配置账号或密码，静默登录跳过")
        return

    server = cfg.get("server", "10.255.0.19")
    isp = cfg.get("isp", "student_telecom")
    try:
        retry_minutes = max(1, min(180, int(cfg.get("silent_retry_minutes", _DEFAULT_RETRY_MINUTES))))
    except (TypeError, ValueError):
        retry_minutes = _DEFAULT_RETRY_MINUTES

    # 开机先等一段时间，等 WiFi 连接就绪
    time.sleep(_INITIAL_DELAY)
    started_at = time.monotonic()
    deadline = started_at + retry_minutes * 60
    attempt = 0
    ghost_attempts = 0
    ghost_hint_logged = False

    while True:
        attempt += 1
        if not portal_reachable(server):
            _log_silent(f"第 {attempt} 次：网络未就绪（{server}）")
        else:
            # 先确认真实外网；已在线且能上网时不再发送登录请求
            if internet_reachable():
                _log_silent("当前已在线且外网可用，无需重复登录")
                return

            status = check_login_status(server)
            if status.get("logged_in"):
                # 状态查询本身也可能触发认证，再确认一次外网，避免紧接着重复登录
                if internet_reachable():
                    _log_silent("认证检查通过：当前已在线且外网可用")
                    return
                ghost_attempts += 1
                _log_silent(f"第 {attempt} 次：状态显示已在线但外网不可用（疑似幽灵会话 {ghost_attempts} 次）")
                if ghost_attempts >= 3 and not ghost_hint_logged:
                    ghost_hint_logged = True
                    _log_silent("多次疑似幽灵会话，建议在图形界面点击「强制重连」")

            # 发送登录请求
            url = build_login_url(username, password, isp, server)
            result = send_login_request(url, server)
            if result.get("success"):
                # 登录请求成功还不够，必须确认真的能访问外网
                if internet_reachable():
                    _log_silent("登录成功且外网可用：" + str(result.get("message", "")))
                    return
                ghost_attempts += 1
                _log_silent(f"第 {attempt} 次：登录请求返回成功但外网仍不可用（疑似幽灵会话 {ghost_attempts} 次）")
                if ghost_attempts >= 3 and not ghost_hint_logged:
                    ghost_hint_logged = True
                    _log_silent("多次疑似幽灵会话，建议在图形界面点击「强制重连」")
            else:
                _log_silent(f"第 {attempt} 次登录失败: {result.get('message', '')}")
                if result.get("retryable") is False:
                    _log_silent("账号或账号状态异常，重试无法解决；已停止自动重试")
                    return

        now = time.monotonic()
        if now >= deadline:
            break
        if now - started_at < _FAST_WINDOW:
            interval = _FAST_RETRY_INTERVAL
        else:
            interval = _RETRY_INTERVAL
        time.sleep(min(interval, max(0, deadline - now)))

    _log_silent(f"已重试 {attempt} 次（约 {retry_minutes} 分钟）仍未成功，放弃；下次启动会再次尝试")


def _network_ready(server: str, timeout: int = 3) -> bool:
    """判断认证服务器是否可达（兼容旧调用；内部使用只读的 portal_reachable）。"""
    from core.login import portal_reachable
    return portal_reachable(server, timeout=timeout)


def _log_silent(msg: str):
    """静默模式下写入日志文件；超过 512KB 自动轮转，最多保留一份 .1 备份。"""
    log_path = os.path.join(BASE_DIR, "silent_error.log")
    try:
        from datetime import datetime
        if os.path.exists(log_path) and os.path.getsize(log_path) > _LOG_MAX_BYTES:
            backup_path = log_path + ".1"
            try:
                if os.path.exists(backup_path):
                    os.remove(backup_path)
                os.replace(log_path, backup_path)
            except OSError:
                pass
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{now}] {msg}\n")
    except Exception:
        pass


# 兼容旧名称（避免外部脚本或历史代码引用时报错）
_log_silent_error = _log_silent


def _show_error(msg: str):
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("AUST 校园网登录 - 错误", msg)
    except Exception:
        err_file = os.path.join(BASE_DIR, "error.log")
        with open(err_file, "w", encoding="utf-8") as f:
            f.write(msg)


def _show_info(msg: str, title: str = "提示"):
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(title, msg)
        root.destroy()
    except Exception:
        pass


if __name__ == "__main__":
    main()

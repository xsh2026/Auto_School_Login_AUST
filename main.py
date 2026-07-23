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
                        help="静默模式：自动登录后退出，不显示窗口")
    args = parser.parse_args()

    if args.silent:
        _run_silent()
    else:
        try:
            from ui.main_window import MainWindow
            app = MainWindow()
            app.mainloop()
        except ImportError as e:
            _show_error(f"缺少依赖: {e}\n\n请运行: pip install customtkinter requests Pillow")
        except Exception as e:
            _show_error(f"程序启动失败:\n{e}\n\n{traceback.format_exc()}")


def _run_silent():
    """静默模式：自动登录后退出，不显示任何窗口"""
    import time
    import urllib.request

    try:
        from core.login import (
            build_login_url, send_login_request, check_login_status,
            send_logout_request,
        )
        from core.config import load_config
    except ImportError as e:
        _log_silent_error(f"导入模块失败: {e}")
        return

    cfg = load_config()
    username = cfg.get("username", "")
    password = cfg.get("password", "")

    if not username or not password:
        _log_silent_error("未配置账号或密码，静默登录跳过")
        return

    server = cfg.get("server", "10.255.0.19")

    # 等待网络就绪（最多 30 秒）
    for i in range(15):
        try:
            req = urllib.request.Request(
                f"http://{server}/", headers={"User-Agent": "Mozilla/5.0"})
            urllib.request.urlopen(req, timeout=2)
            break
        except Exception:
            time.sleep(2)
    else:
        _log_silent_error("网络未就绪，静默登录退出")

    # 检查是否已登录
    status = check_login_status(server)
    if status.get("logged_in"):
        return  # 已登录，无需操作

    # 发送登录请求
    url = build_login_url(username, password, cfg.get("isp", "student_telecom"), server)
    result = send_login_request(url, server)


def _log_silent_error(msg: str):
    """静默模式下将错误写入日志文件"""
    log_path = os.path.join(BASE_DIR, "silent_error.log")
    try:
        from datetime import datetime
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{now}] {msg}\n")
    except Exception:
        pass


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


if __name__ == "__main__":
    main()

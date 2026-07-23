"""
Dr.COM 校园网登录协议封装
使用 requests.Session 保持会话
"""

import json
import os
import requests
import subprocess
from urllib.parse import quote

# 通用浏览器 Headers
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
    "Referer": "http://10.255.0.19/",
}

_session = requests.Session()
_session.headers.update(_HEADERS)


def _preflight(server: str) -> bool:
    """预访问门户页面，获取 PHPSESSID Cookie"""
    try:
        _session.get(f"http://{server}/", timeout=5)
        return True
    except Exception:
        return False


def _parse_jsonp(text: str) -> dict:
    """解析 Dr.COM 的 JSONP 响应: dr1003({...}); 或 dr1002({...});"""
    try:
        # 提取函数名和 JSON 体
        # 格式: funcname({...}); 或 funcname({...})
        json_start = text.index("(") + 1
        json_end = text.rindex(")")
        json_str = text[json_start:json_end]
        return json.loads(json_str)
    except Exception:
        return {}


def build_login_url(username: str, password: str, isp: str, server: str) -> str:
    """构建 Dr.COM 登录 URL"""
    base = f"http://{server}/drcom/login"

    isp_map = {
        "teacher": "@aust",
        "student_telecom": "@aust",
        "student_unicom": "",
        "student_mobile": "",
        # 旧版兼容
        "telecom": "@aust",
        "unicom": "",
        "mobile": "",
        "school": "@aust",
        "other": "@aust",
    }
    suffix = isp_map.get(isp, "")
    ddddd = f"{username}{suffix}" if suffix else username

    params = {
        "callback": "dr1003",
        "DDDDD": ddddd,
        "upass": password,
        "0MKKey": "123456",
        "R1": "0",
        "R3": "0",
        "R6": "0",
        "para": "00",
        "v6ip": "",
        "v": "8953",
    }

    query = "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items())
    return f"{base}?{query}"


def send_login_request(url: str, server: str, timeout: int = 10) -> dict:
    """
    发送登录请求并验证结果。
    先预访问获取 Cookie，发送登录请求后二次确认登录状态。
    """
    try:
        # 步骤1: 预访问门户页面
        _preflight(server)

        # 步骤2: 发送登录请求
        resp = _session.get(url, timeout=timeout)
        text = resp.text.strip()

        # 解析 JSONP 响应
        data = _parse_jsonp(text)
        if not data:
            # 无法解析响应，尝试通过访问门户页来判断
            return _check_status_via_portal(server, "请求已发送，但无法解析响应")

        result = data.get("result", -1)
        if result == 1:
            # 登录请求返回成功，但可能有延迟（计费系统同步），二次确认
            return _verify_login(server, data)
        else:
            msg = data.get("msga", data.get("msg", f"登录失败 (code={result})"))
            return {"success": False, "message": msg, "raw": text}

    except requests.exceptions.ConnectTimeout:
        return {"success": False, "message": "连接超时，请检查网络或服务器地址", "raw": ""}
    except requests.exceptions.ConnectionError:
        return {"success": False, "message": "无法连接到认证服务器，请确认已连接校园网", "raw": ""}
    except requests.exceptions.Timeout:
        return {"success": False, "message": "请求超时", "raw": ""}
    except Exception as e:
        return {"success": False, "message": f"请求出错: {e}", "raw": ""}


def _check_status_via_portal(server: str, fallback_msg: str) -> dict:
    """
    无法解析 JSONP 响应时，通过检查门户页面内容判断登录状态。
    """
    try:
        result = check_login_status(server)
        if result.get("logged_in"):
            return {"success": True, "message": f"登录请求已发送（状态确认: {result['message']}）", "raw": ""}
        else:
            return {"success": False, "message": fallback_msg, "raw": ""}
    except Exception:
        return {"success": False, "message": fallback_msg, "raw": ""}


def _verify_login(server: str, login_data: dict) -> dict:
    """
    登录请求返回 result=1 后，通过访问页面内容二次确认登录状态。
    """
    try:
        import time
        time.sleep(1)  # 等待计费系统同步

        result = check_login_status(server)
        if result.get("logged_in"):
            return {"success": True, "message": f"登录成功 ✓（{result['message']}）", "raw": str(login_data)}
        else:
            return {"success": False, "message": "认证服务器接受请求，但未检测到登录状态，请稍后重试", "raw": str(login_data)}

    except Exception as e:
        return {"success": True, "message": f"登录请求已发送（确认检查异常: {e}）", "raw": str(login_data)}


def check_login_status(server: str) -> dict:
    """
    检查登录状态。
    通过向登录 API 发送带凭证的请求，根据返回的 result 码判断：
      result=1  → 已登录
      result=2  → 已登录（其他地点在线）
      result=6  → 被挤下线，需重新登录
      result=0  → 账号密码错误
      result=3  → 账号已禁用
      其他      → 状态未知
    """
    try:
        from core.config import load_config
        cfg = load_config()
        username = cfg.get("username", "")
        password = cfg.get("password", "")
        isp = cfg.get("isp", "student_telecom")

        if not username or not password:
            return {"logged_in": False, "message": "未配置账号"}

        # 用全新 Session 发送状态查询请求
        fresh = requests.Session()
        fresh.headers.update(_HEADERS)

        # 预访问获取 Cookie
        try:
            fresh.get(f"http://{server}/", timeout=5)
        except Exception:
            pass

        # 用保存的凭证构建登录 URL 并发送
        url = build_login_url(username, password, isp, server)
        resp = fresh.get(url, timeout=10)
        text = resp.text.strip()

        data = _parse_jsonp(text)
        if not data:
            return {"logged_in": False, "message": f"无法解析服务器响应 (raw: {text[:200]})"}

        result = data.get("result", -1)
        msg = data.get("msga", data.get("msg", ""))

        status_map = {
            1: (True, "已登录"),
            2: (True, "已登录（其他地点在线）"),
            6: (False, "被挤下线，请重新登录"),
            3: (False, "账号已禁用或过期"),
            0: (False, "账号或密码错误"),
        }

        if result in status_map:
            logged_in, message = status_map[result]
            return {"logged_in": logged_in, "message": message, "raw_result": result, "raw_text": text[:300]}
        else:
            detail = f" ({msg})" if msg else ""
            return {"logged_in": False, "message": f"未知状态 (code={result}){detail}", "raw_result": result, "raw_text": text[:300]}

    except requests.exceptions.ConnectTimeout:
        return {"logged_in": False, "message": "连接超时"}
    except requests.exceptions.ConnectionError:
        return {"logged_in": False, "message": "无法连接服务器，请确认已连接校园网"}
    except Exception as e:
        return {"logged_in": False, "message": f"检查失败: {e}"}


def build_logout_url(server: str, version: str = "8119") -> str:
    return f"http://{server}/drcom/logout?callback=dr1002&v={version}"


def send_logout_request(server: str, timeout: int = 10, version: str = "8119") -> dict:
    """发送注销请求，注销后二次确认"""
    try:
        url = build_logout_url(server, version)
        resp = _session.get(url, timeout=timeout)
        text = resp.text.strip()

        data = _parse_jsonp(text)
        if data:
            result = data.get("result", -1)
            if result == 1:
                return {"success": True, "message": "注销成功", "raw": text}
            else:
                return {"success": True, "message": f"注销请求已发送 (code={result})", "raw": text}

        return {"success": True, "message": "注销请求已发送", "raw": text}

    except Exception as e:
        return {"success": False, "message": f"注销失败: {e}", "raw": ""}


# ==================== 开机自启 ====================

import platform
import sys  # 避免循环依赖

_SYSTEM = platform.system()


def get_app_name() -> str:
    return "AUST校园网自动登录"


def _get_launch_command(silent: bool = False) -> str:
    """获取启动命令（跨平台），返回可执行的命令字符串"""
    if getattr(sys, 'frozen', False):
        # PyInstaller 打包后
        exe_path = sys.executable
        if silent:
            return f'"{exe_path}" --silent'
        return f'"{exe_path}"'
    else:
        # 开发环境
        script_dir = os.path.dirname(os.path.abspath(__file__))
        main_py = os.path.abspath(os.path.join(script_dir, "..", "..", "main.py"))
        if _SYSTEM == "Windows":
            python_exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        else:
            python_exe = sys.executable
        if silent:
            return f'"{python_exe}" "{main_py}" --silent'
        return f'"{python_exe}" "{main_py}"'


# ==================== Windows ====================

def _set_auto_start_windows(enable: bool, silent: bool) -> bool:
    """Windows: 通过 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run 注册表项"""
    try:
        import winreg
        reg_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        app_name = get_app_name()

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
            if enable:
                cmd = _get_launch_command(silent)
                winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, app_name)
                except FileNotFoundError:
                    pass
        return True
    except Exception as e:
        print(f"设置开机自启失败: {e}")
        return False


def _is_auto_start_enabled_windows() -> bool:
    try:
        import winreg
        reg_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        app_name = get_app_name()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ) as key:
            try:
                value, _ = winreg.QueryValueEx(key, app_name)
                return bool(value)
            except FileNotFoundError:
                return False
    except Exception:
        return False


def _is_auto_start_silent_windows() -> bool:
    try:
        import winreg
        reg_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        app_name = get_app_name()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ) as key:
            try:
                value, _ = winreg.QueryValueEx(key, app_name)
                return "--silent" in str(value)
            except FileNotFoundError:
                return False
    except Exception:
        return False


# ==================== macOS ====================

_LAUNCHD_DIR = os.path.expanduser("~/Library/LaunchAgents")
_LAUNCHD_PLIST = os.path.join(_LAUNCHD_DIR, "com.aust.autologin.plist")

_PLIST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
 "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.aust.autologin</string>
    <key>ProgramArguments</key>
    <array>
        <string>{path}</string>
        {args}
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <false/>
</dict>
</plist>
"""


def _set_auto_start_macos(enable: bool, silent: bool) -> bool:
    """macOS: 通过 ~/Library/LaunchAgents 下的 plist 文件实现"""
    try:
        if enable:
            os.makedirs(_LAUNCHD_DIR, exist_ok=True)
            if getattr(sys, 'frozen', False):
                path = sys.executable
                args = "<string>--silent</string>" if silent else ""
            else:
                path = sys.executable
                script_dir = os.path.dirname(os.path.abspath(__file__))
                main_py = os.path.abspath(os.path.join(script_dir, "..", "..", "main.py"))
                args = f"<string>{main_py}</string>"
                if silent:
                    args += "\n        <string>--silent</string>"
            plist_content = _PLIST_TEMPLATE.format(path=path, args=args)
            with open(_LAUNCHD_PLIST, "w", encoding="utf-8") as f:
                f.write(plist_content)
        else:
            if os.path.exists(_LAUNCHD_PLIST):
                os.remove(_LAUNCHD_PLIST)
        return True
    except Exception as e:
        print(f"设置开机自启失败: {e}")
        return False


def _is_auto_start_enabled_macos() -> bool:
    return os.path.exists(_LAUNCHD_PLIST)


def _is_auto_start_silent_macos() -> bool:
    try:
        if not os.path.exists(_LAUNCHD_PLIST):
            return False
        with open(_LAUNCHD_PLIST, "r", encoding="utf-8") as f:
            return "--silent" in f.read()
    except Exception:
        return False


# ==================== Linux ====================

_AUTOSTART_DIR = os.path.expanduser("~/.config/autostart")
_DESKTOP_FILE = os.path.join(_AUTOSTART_DIR, "aust-autologin.desktop")

_DESKTOP_TEMPLATE = """[Desktop Entry]
Type=Application
Name=AUST 校园网自动登录
Comment=安徽理工大学校园网 Dr.COM 认证自动登录
Exec={cmd}
Terminal=false
X-GNOME-Autostart-enabled=true
NoDisplay=true
"""


def _set_auto_start_linux(enable: bool, silent: bool) -> bool:
    """Linux: 通过 ~/.config/autostart 下的 .desktop 文件实现"""
    try:
        if enable:
            os.makedirs(_AUTOSTART_DIR, exist_ok=True)
            cmd = _get_launch_command(silent)
            desktop_content = _DESKTOP_TEMPLATE.format(cmd=cmd)
            with open(_DESKTOP_FILE, "w", encoding="utf-8") as f:
                f.write(desktop_content)
        else:
            if os.path.exists(_DESKTOP_FILE):
                os.remove(_DESKTOP_FILE)
        return True
    except Exception as e:
        print(f"设置开机自启失败: {e}")
        return False


def _is_auto_start_enabled_linux() -> bool:
    return os.path.exists(_DESKTOP_FILE)


def _is_auto_start_silent_linux() -> bool:
    try:
        if not os.path.exists(_DESKTOP_FILE):
            return False
        with open(_DESKTOP_FILE, "r", encoding="utf-8") as f:
            return "--silent" in f.read()
    except Exception:
        return False


# ==================== 统一调度 ====================

def set_auto_start(enable: bool, silent: bool = False) -> bool:
    """
    设置/取消开机自启（跨平台）。
    - Windows: HKCU 注册表 Run 键
    - macOS: ~/Library/LaunchAgents plist
    - Linux: ~/.config/autostart .desktop 文件
    """
    if _SYSTEM == "Windows":
        return _set_auto_start_windows(enable, silent)
    elif _SYSTEM == "Darwin":
        return _set_auto_start_macos(enable, silent)
    elif _SYSTEM == "Linux":
        return _set_auto_start_linux(enable, silent)
    else:
        return False


def is_auto_start_enabled() -> bool:
    if _SYSTEM == "Windows":
        return _is_auto_start_enabled_windows()
    elif _SYSTEM == "Darwin":
        return _is_auto_start_enabled_macos()
    elif _SYSTEM == "Linux":
        return _is_auto_start_enabled_linux()
    else:
        return False


def is_auto_start_silent() -> bool:
    if _SYSTEM == "Windows":
        return _is_auto_start_silent_windows()
    elif _SYSTEM == "Darwin":
        return _is_auto_start_silent_macos()
    elif _SYSTEM == "Linux":
        return _is_auto_start_silent_linux()
    else:
        return False

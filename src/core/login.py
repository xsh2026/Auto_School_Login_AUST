"""
Dr.COM 校园网登录协议封装
使用 requests.Session 保持会话
"""

import base64
import json
import os
import random
import re
import socket
import time
import uuid
import requests
import subprocess
from urllib.parse import parse_qs, quote, urlencode, urlparse

# 官方 ePortal 手机页使用的 UA（2026-12 抓包验证；ePortal 的协议参数与该终端类型一致）
_PORTAL_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 9 Pro Fold) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Edg/159.0.0.0 Mobile Safari/537.36"
)
# 官方 ePortal PC 页使用的 UA（2026-12 联通 PC 抓包）
_PC_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0"
)
_JS_VERSION = "4.5.1"
_EPORTAL_PORT = 801
_MOBILE_TERMINAL_TYPE = "2"
_PC_TERMINAL_TYPE = "1"

# 2026-12 联通 PC 抓包：官方 PC 页使用 terminal_type=1、R6=0、mac_type=0、
# 真实本机 MAC、桌面 UA、callback=dr1003。其余运营商沿用已核对的手机页参数。
_PC_TERMINAL_ISPS = frozenset({"student_unicom", "unicom"})
_LOCAL_MAC_CACHE = {}

# 通用浏览器 Headers
_HEADERS = {
    "User-Agent": _PORTAL_UA,
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
    "Referer": "http://10.255.0.19/",
}

_session = requests.Session()
_session.headers.update(_HEADERS)


def _preflight(server: str, headers: dict = None) -> bool:
    """预访问门户页面，获取 PHPSESSID Cookie"""
    try:
        if headers:
            _session.get(f"http://{server}/", timeout=5, headers=headers)
        else:
            _session.get(f"http://{server}/", timeout=5)
        return True
    except Exception:
        return False


def _server_host(server: str) -> str:
    """从 server 配置中提取主机名（兼容不带 scheme / 带端口写法）。"""
    value = (server or "").strip()
    if "://" in value:
        return urlparse(value).hostname or ""
    return value.split("/")[0].split(":")[0]


def _base_url(server: str) -> str:
    value = (server or "").strip().rstrip("/")
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        return value
    return "http://" + value


def _random_v() -> str:
    """ePortal 的 v 参数只是随机缓存破坏值（抓包中为 500~10499）。"""
    return str(random.randint(500, 10499))


def get_local_ip(server: str) -> str:
    """获取访问认证服务器时使用的本机 IPv4 地址（UDP connect 不发包）。"""
    host = _server_host(server)
    if not host:
        return ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.5)
            sock.connect((host, 80))
            return sock.getsockname()[0]
    except Exception:
        return ""


def terminal_mode_for_isp(isp: str) -> str:
    """Return 'pc' for carriers captured on the PC portal, else 'mobile'."""
    return "pc" if str(isp or "").strip().lower() in _PC_TERMINAL_ISPS else "mobile"


def _normalize_mac(value) -> str:
    """Normalize AA-BB-... / aa:bb:... to 12 lowercase hex chars; reject zeros."""
    text = re.sub(r"[^0-9A-Fa-f]", "", str(value or "")).lower()
    if len(text) != 12 or text == "000000000000":
        return ""
    return text


def _windows_mac_for_ip(ip: str) -> str:
    """Fast Windows MAC lookup via GetAdaptersInfo (ctypes); no PowerShell."""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        class IP_ADDR_STRING(ctypes.Structure):
            pass

        IP_ADDR_STRING._fields_ = [
            ("Next", ctypes.POINTER(IP_ADDR_STRING)),
            ("IpAddress", ctypes.c_char * 16),
            ("IpMask", ctypes.c_char * 16),
            ("Context", wintypes.DWORD),
        ]

        class IP_ADAPTER_INFO(ctypes.Structure):
            pass

        IP_ADAPTER_INFO._fields_ = [
            ("Next", ctypes.POINTER(IP_ADAPTER_INFO)),
            ("ComboIndex", wintypes.DWORD),
            ("AdapterName", ctypes.c_char * 260),
            ("Description", ctypes.c_char * 132),
            ("AddressLength", ctypes.c_uint),
            ("Address", ctypes.c_ubyte * 8),
            ("Index", wintypes.DWORD),
            ("Type", ctypes.c_uint),
            ("DhcpEnabled", ctypes.c_uint),
            ("CurrentIpAddress", ctypes.POINTER(IP_ADDR_STRING)),
            ("IpAddressList", IP_ADDR_STRING),
            ("GatewayList", IP_ADDR_STRING),
            ("DhcpServer", IP_ADDR_STRING),
            ("HaveWins", ctypes.c_int),
            ("PrimaryWinsServer", IP_ADDR_STRING),
            ("SecondaryWinsServer", IP_ADDR_STRING),
            ("LeaseObtained", wintypes.DWORD),
            ("LeaseExpires", wintypes.DWORD),
        ]

        iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
        get_adapters_info = iphlpapi.GetAdaptersInfo
        get_adapters_info.argtypes = [
            ctypes.POINTER(IP_ADAPTER_INFO),
            ctypes.POINTER(wintypes.ULONG),
        ]
        get_adapters_info.restype = wintypes.DWORD
        size = wintypes.ULONG(0)
        rc = get_adapters_info(None, ctypes.byref(size))
        if rc not in (0, 111) or not size.value:
            size = wintypes.ULONG(16384)
        buffer = (ctypes.c_ubyte * size.value)()
        rc = get_adapters_info(
            ctypes.cast(buffer, ctypes.POINTER(IP_ADAPTER_INFO)),
            ctypes.byref(size))
        if rc != 0:
            return ""
        pointer = ctypes.cast(buffer, ctypes.POINTER(IP_ADAPTER_INFO))
        fallback = ""
        visited = 0
        while pointer and visited < 64:
            visited += 1
            info = pointer.contents
            length = max(0, min(8, int(info.AddressLength or 0)))
            mac = _normalize_mac(bytes(info.Address[:length]).hex())
            addresses = []
            node = ctypes.pointer(info.IpAddressList)
            seen_nodes = 0
            while node and seen_nodes < 64:
                seen_nodes += 1
                address = node.contents.IpAddress.decode("ascii", "ignore").strip()
                if address:
                    addresses.append(address)
                node = node.contents.Next
            if mac:
                if ip and ip in addresses:
                    return mac
                if not fallback and any(
                        address not in ("0.0.0.0", "127.0.0.1")
                        for address in addresses):
                    fallback = mac
            pointer = info.Next
        return fallback
    except Exception:
        return ""


def get_local_mac(server: str = "", local_ip: str = "") -> str:
    """获取访问认证服务器所用网卡的 MAC（小写 12 位十六进制）。

    联通 PC 抓包中官方页面会带上真实本机 MAC；优先按本机 IP 匹配网卡，
    读不到时回退到默认路由网卡，再回退到 uuid.getnode()。
    结果按 IP 缓存，避免每次登录都启动 PowerShell。
    """
    ip = str(local_ip or "").strip()
    if not ip and server:
        ip = get_local_ip(server)
    cache_key = ip or str(server or "")
    if cache_key in _LOCAL_MAC_CACHE:
        return _LOCAL_MAC_CACHE[cache_key]
    mac = ""
    if os.name == "nt":
        mac = _windows_mac_for_ip(ip)
    if not mac and os.name == "nt":
        try:
            safe_ip = ip if re.fullmatch(r"[0-9A-Fa-f:.]+", ip) else ""
            script = (
                "$ErrorActionPreference='SilentlyContinue';"
                f"$ip='{safe_ip}';$addr=$null;"
                "if($ip){$addr=Get-NetIPAddress -AddressFamily IPv4 "
                "-IPAddress $ip | Select-Object -First 1};"
                "if(-not $addr){$route=Get-NetRoute -AddressFamily IPv4 "
                "-DestinationPrefix '0.0.0.0/0' | "
                "Sort-Object @{Expression={[int]$_.RouteMetric + "
                "[int]$_.InterfaceMetric}} | Select-Object -First 1;"
                "if($route){$addr=[pscustomobject]@{"
                "InterfaceIndex=$route.InterfaceIndex}}};"
                "if($addr){$a=Get-NetAdapter -InterfaceIndex "
                "$addr.InterfaceIndex | Select-Object -First 1;"
                "if($a){[Console]::Out.Write($a.MacAddress)}}"
            )
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive",
                 "-Command", script],
                capture_output=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            mac = _normalize_mac(
                (proc.stdout or b"").decode("utf-8", errors="ignore"))
        except Exception:
            mac = ""
    if not mac:
        try:
            node = uuid.getnode()
            # 本地管理/组播位为 1 时不是稳定的物理 MAC
            if not ((node >> 40) & 1):
                mac = _normalize_mac(f"{node:012x}")
        except Exception:
            mac = ""
    if mac:
        _LOCAL_MAC_CACHE[cache_key] = mac
    return mac


def _login_request_headers(url: str):
    """PC 终端登录请求使用桌面 UA（与抓包一致）；其余沿用手机 UA。"""
    try:
        query = parse_qs(urlparse(url).query)
        terminal_type = (query.get("terminal_type") or [""])[0]
        if terminal_type == _PC_TERMINAL_TYPE:
            return {"User-Agent": _PC_UA}
    except Exception:
        pass
    return None


def _account_with_suffix(username: str, isp: str) -> str:
    # 校园网官方 ePortal 登录页的出口下拉框（已从门户前端资源中核对）：
    #   教职工 @jzg / 学生电信 @aust / 学生联通 @unicom / 学生移动 @cmcc
    #   访问校内资源（免费）不带后缀，直接发送学号。
    # 2026-12 的移动/校内免费资源抓包也验证了这两种账号写法。
    isp_map = {
        "teacher": "@jzg",
        "student_telecom": "@aust",
        "student_unicom": "@unicom",
        "student_mobile": "@cmcc",
        "student_free": "",
        # 旧版兼容
        "telecom": "@aust",
        "unicom": "@unicom",
        "mobile": "@cmcc",
        "free": "",
        "school": "@aust",
        "other": "@aust",
    }
    suffix = isp_map.get(isp, "")
    return f"{username}{suffix}" if suffix else username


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


def mask_url(url: str) -> str:
    """隐藏登录 URL 中的账号和密码，避免写入日志或界面诊断信息。"""
    def _mask(match):
        return match.group(1) + "***"
    pattern = r"([?&](?:DDDDD|upass|user_account|user_password|wlan_user_mac|wlan_user_ip|wlan_user_ipv6)=)[^&]*"
    return re.sub(pattern, _mask, str(url))


def portal_reachable(server: str, timeout: int = 4) -> bool:
    """
    只读探测认证服务器是否可达。
    只向门户根路径发 GET；收到任意 HTTP 响应都视为可达，
    避免把 4xx / 跳转等正常响应误判成“网络未就绪”。
    """
    server = (server or "").strip().rstrip("/")
    if not server:
        return False
    if server.startswith(("http://", "https://")):
        url = server if server.endswith("/") else server + "/"
    else:
        url = f"http://{server}/"
    try:
        requests.get(url, headers=_HEADERS, timeout=timeout, allow_redirects=False)
        return True
    except Exception:
        return False


_PORTAL_KEYWORDS = (
    "10.255.0.19", "Dr.COM", "请输入账号", "登录密码",
    "教职工请选择", "学生请选择", "运营商出口登录",
)

_INTERNET_TEST_URLS = (
    "http://www.baidu.com",
    "http://www.qq.com",
    "http://www.bilibili.com",
    "https://www.baidu.com",
)


def internet_reachable(timeout: int = 4) -> bool:
    """
    只读探测真实外网访问，用于启动时判断“已在线”以及登录后的幽灵会话检测。
    若返回的是校园网门户劫持页，则视为未登录/不可上网。
    """
    for url in _INTERNET_TEST_URLS:
        try:
            resp = requests.get(url, headers=_HEADERS, timeout=timeout, allow_redirects=True)
            content = (resp.text or "")[:2000]
            if any(keyword in content for keyword in _PORTAL_KEYWORDS):
                continue
            return True
        except Exception:
            continue
    return False


def fetch_portal_context(server: str, timeout: int = 5):
    """
    读取 ePortal 页面配置，取得登录/注销所需的 program_index、page_index。
    只读 GET 请求（端口 801）；失败时返回 None，调用方会回退到旧版登录参数。
    """
    host = _server_host(server)
    if not host:
        return None
    local_ip = get_local_ip(host)
    b64_ip = base64.b64encode(local_ip.encode("utf-8")).decode("ascii") if local_ip else ""
    params = [
        ("callback", "dr1001"),
        ("program_index", ""),
        ("wlan_vlan_id", "1"),
        ("wlan_user_ip", b64_ip),
        ("wlan_user_ipv6", ""),
        ("wlan_user_ssid", ""),
        ("wlan_user_areaid", ""),
        ("wlan_ac_ip", ""),
        ("wlan_ap_mac", "000000000000"),
        ("gw_id", "000000000000"),
        ("page_index", ""),
        ("jsVersion", "4.X"),
        ("v", _random_v()),
        ("lang", "zh"),
    ]
    url = (
        f"http://{host}:{_EPORTAL_PORT}/eportal/portal/page/loadConfig?"
        + urlencode(params)
    )
    try:
        resp = _session.get(url, timeout=timeout)
        payload = _parse_jsonp(resp.text.strip())
        info = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(info, dict):
            return None
        program_index = str(info.get("program_index") or "")
        page_index = str(info.get("page_index") or "")
        if not program_index and not page_index:
            return None

        def _int_value(key):
            try:
                return int(info.get(key) or 0)
            except (TypeError, ValueError):
                return 0

        return {
            "program_index": program_index,
            "page_index": page_index,
            "login_method": _int_value("login_method"),
            "enable_r3": _int_value("enable_r3"),
            "en_md5": _int_value("en_md5"),
            "un_bind_mac": _int_value("un_bind_mac"),
            "register_mode": _int_value("register_mode"),
            "page_name": str(info.get("page_name") or ""),
            "local_ip": local_ip,
        }
    except Exception:
        return None


def detect_campus_portal(server: str, timeout: float = 1.5) -> bool:
    """只读判断当前是否接入 AUST 校园网门户（绝不发送登录请求）。

    先尝试读取 ePortal 页面配置（能区分 AUST 门户），失败后再探测门户根路径；
    外网可用但 10.255.0.19 不可达时返回 False，用于区分“已连外网”与
    “已连接校园网”。
    """
    server = str(server or "").strip()
    if not server:
        return False
    try:
        if fetch_portal_context(server, timeout=timeout):
            return True
    except Exception:
        pass
    try:
        return bool(portal_reachable(server, timeout=timeout))
    except Exception:
        return False


def check_portal_online(server: str, timeout: int = 4) -> dict:
    """
    只读查询校内认证状态（/drcom/chkstatus），不会发送账号密码，也不会触发登录。

    用于“访问校内资源（免费）”模式：该模式通常无法访问外网，不能再用百度等
    外网站点判断是否登录，需以门户的 result==1 为准。返回 online 为
    True / False，接口无法确认时为 None。
    """
    try:
        ctx = fetch_portal_context(server)
    except Exception:
        ctx = None
    if not ctx:
        # 无法读取校园门户配置时，不再向 10.255.0.19 发送 chkstatus 请求；
        # 这通常意味着当前不在校园网环境（或门户暂时不可达）。
        return {
            "online": None,
            "campus": False,
            "result": None,
            "error": "未检测到校园网门户",
        }
    params = [
        ("callback", "dr1002"),
        ("program_index", str(ctx.get("program_index", "") or "")),
        ("page_index", str(ctx.get("page_index", "") or "")),
        ("jsVersion", "4.X"),
        ("v", _random_v()),
        ("lang", "zh"),
    ]
    try:
        url = f"{_base_url(server)}/drcom/chkstatus?" + urlencode(params)
        resp = _session.get(url, timeout=timeout)
        data = _parse_jsonp(resp.text.strip())
        if not isinstance(data, dict):
            return {
                "online": None,
                "campus": True,
                "result": None,
                "error": "无法解析 chkstatus 响应",
            }
        result = data.get("result")
        return {
            "online": str(result) == "1",
            "campus": True,
            "result": result,
            "uid": data.get("uid", ""),
            "raw": resp.text[:300],
        }
    except Exception as e:
        return {"online": None, "campus": True, "result": None, "error": str(e)}


def build_login_url(username: str, password: str, isp: str, server: str, context: dict = None) -> str:
    """
    构建 Dr.COM 登录 URL。

    优先使用 2026-12 抓包验证过的官方完整参数（program_index / page_index / 终端信息等）；
    如果读不到 ePortal 页面配置，则回退到旧版精简参数，保证兼容性。
    """
    base = _base_url(server)
    account = _account_with_suffix(username, isp)
    terminal_mode = terminal_mode_for_isp(isp)
    context = context if context is not None else fetch_portal_context(server)

    if not context:
        params = [
            ("callback", "dr1003"),
            ("DDDDD", account),
            ("upass", password),
            ("0MKKey", "123456"),
            ("R1", "0"),
            ("R3", "0"),
            ("R6", "0"),
            ("para", "00"),
            ("v6ip", ""),
            ("v", "8953"),
        ]
        return f"{base}/drcom/login?" + "&".join(
            f"{k}={quote(str(v), safe='')}" for k, v in params
        )

    local_ip = context.get("local_ip") or get_local_ip(server)
    if terminal_mode == "pc":
        terminal_type = _PC_TERMINAL_TYPE
        portal_ua = _PC_UA
        r6_value = "0"
        mac_type = "0"
        callback = "dr1003"
        local_mac = get_local_mac(server, local_ip) or "000000000000"
    else:
        terminal_type = _MOBILE_TERMINAL_TYPE
        portal_ua = _PORTAL_UA
        r6_value = "1"
        mac_type = "1"
        callback = "dr1004"
        local_mac = "000000000000"
    params = [
        ("callback", callback),
        ("DDDDD", account),
        ("upass", password),
        ("0MKKey", "123456"),
        ("R1", "0"),
        ("R2", ""),
        ("R3", "0"),
        ("R6", r6_value),
        ("para", "00"),
        ("v6ip", ""),
        ("R7", "0"),
        ("user_account", account),
        ("user_password", password),
        ("wlan_user_ip", local_ip),
        ("wlan_user_ipv6", ""),
        ("authex_enable", ""),
        ("wlan_user_mac", local_mac),
        ("wlan_ac_name", ""),
        ("jsVersion", _JS_VERSION),
        ("terminal_type", terminal_type),
        ("lang", "zh-cn"),
        ("user_agent", portal_ua),
        ("enable_r3", str(context.get("enable_r3", 0))),
        ("mac_type", mac_type),
        ("rcn", ""),
        ("operate", "portal_login"),
        ("business_type", "1"),
        ("program_index", context.get("program_index", "")),
        ("page_index", context.get("page_index", "")),
        ("v", _random_v()),
        ("lang", "zh"),
    ]
    return f"{base}/drcom/login?" + "&".join(
        f"{k}={quote(str(v), safe='')}" for k, v in params
    )


def send_login_request(url: str, server: str, timeout: int = 10) -> dict:
    """
    发送登录请求并验证结果。
    先预访问获取 Cookie，发送登录请求后二次确认登录状态。
    """
    try:
        # 步骤1: 预访问门户页面
        headers = _login_request_headers(url)
        if headers:
            _preflight(server, headers=headers)
        else:
            _preflight(server)

        # 步骤2: 发送登录请求
        if headers:
            resp = _session.get(url, timeout=timeout, headers=headers)
        else:
            resp = _session.get(url, timeout=timeout)
        text = resp.text.strip()

        # 解析 JSONP 响应
        data = _parse_jsonp(text)
        if not data:
            # 无法解析响应，尝试通过访问门户页来判断
            return _check_status_via_portal(server, "请求已发送，但无法解析响应")

        result = data.get("result", -1)
        if result in (1, 2):
            # result=1 表示登录成功；result=2 表示账号已在线（可能在别处）。
            # 两者都通过访问状态接口二次确认，避免把“已在线”误报成登录失败。
            verified = _verify_login(server, data)
            if verified.get("success"):
                verified["already_online"] = result == 2
                if result == 2:
                    verified["message"] = "账号已在线（可能在其他地点在线），等待外网验证"
            else:
                verified["retryable"] = False
                if result == 2:
                    verified["message"] = "服务器提示账号已在线，但当前网络仍不可用，请尝试「强制重连」"
            return verified
        else:
            msg = data.get("msga", data.get("msg", f"登录失败 (code={result})"))
            return {
                "success": False,
                "message": msg,
                "raw": text,
                "raw_result": result,
                # 账号不存在 / 密码错误 / 账号停用，重试没有意义
                "retryable": result not in (0, 3),
            }

    except requests.exceptions.ConnectTimeout:
        return {"success": False, "message": "连接超时，请检查网络或服务器地址", "raw": "", "retryable": True}
    except requests.exceptions.ConnectionError:
        return {"success": False, "message": "无法连接到认证服务器，请确认已连接校园网", "raw": "", "retryable": True}
    except requests.exceptions.Timeout:
        return {"success": False, "message": "请求超时", "raw": "", "retryable": True}
    except Exception as e:
        return {"success": False, "message": f"请求出错: {e}", "raw": "", "retryable": True}


def _check_status_via_portal(server: str, fallback_msg: str) -> dict:
    """
    无法解析 JSONP 响应时，通过检查门户页面内容判断登录状态。
    """
    try:
        result = check_login_status(server)
        if result.get("logged_in"):
            return {"success": True, "message": f"登录请求已发送（状态确认: {result['message']}）", "raw": "", "already_online": True}
        else:
            return {"success": False, "message": fallback_msg, "raw": "", "retryable": True}
    except Exception:
        return {"success": False, "message": fallback_msg, "raw": "", "retryable": True}


def _verify_login(server: str, login_data: dict) -> dict:
    """
    登录请求返回 result=1/2 后等待计费系统同步。

    注意：不再像旧版那样立刻用同一组凭证再发一次登录请求做“状态确认”。
    官方页面在 result=1 后直接进入成功页；重复登录可能制造/加重幽灵会话。
    真实联网由上层的外网探测（GUI 启动登录 / 静默登录）负责确认。
    """
    try:
        time.sleep(1)  # 等待计费系统同步
        return {"success": True, "message": "登录成功 ✓", "raw": str(login_data)}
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
        if terminal_mode_for_isp(isp) == "pc":
            fresh.headers.update({"User-Agent": _PC_UA})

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


def build_logout_url(server: str, context: dict = None) -> str:
    """
    构建官方 /drcom/logout URL。
    ePortal 页面在注销时会自动带上 program_index / page_index / jsVersion / v / lang；
    缺少这些参数时服务器可能返回假的 result=1 而没有真正注销（幽灵会话的常见原因）。
    """
    base = _base_url(server)
    context = context if context is not None else fetch_portal_context(server)
    params = [("callback", "dr1003")]
    if context:
        params.extend([
            ("program_index", context.get("program_index", "")),
            ("page_index", context.get("page_index", "")),
        ])
    params.extend([
        ("jsVersion", _JS_VERSION),
        ("v", _random_v()),
        ("lang", "zh"),
    ])
    return f"{base}/drcom/logout?" + "&".join(
        f"{k}={quote(str(v), safe='')}" for k, v in params
    )


def send_logout_request(
    server: str,
    timeout: int = 10,
    context: dict = None,
    verify: bool = True,
) -> dict:
    """发送注销请求，并在默认情况下确认真实外网已断开，避免把假注销当成功。"""
    try:
        ctx = context if context is not None else fetch_portal_context(server)
        _preflight(server)
        url = build_logout_url(server, context=ctx)
        resp = _session.get(url, timeout=timeout)
        text = resp.text.strip()

        data = _parse_jsonp(text)
        if not data:
            return {
                "success": False,
                "message": "注销响应无法解析，注销结果未确认",
                "raw": text,
                "retryable": True,
            }

        result = data.get("result", -1)
        if result not in (1, "1", "ok"):
            return {
                "success": False,
                "message": data.get("msg", f"注销失败 (code={result})"),
                "raw": text,
                "retryable": True,
            }

        if verify:
            time.sleep(0.8)
            if internet_reachable(timeout=2):
                return {
                    "success": False,
                    "message": "注销请求返回成功，但外网仍可访问，注销可能未生效",
                    "raw": text,
                    "retryable": True,
                }

        return {"success": True, "message": "注销成功", "raw": text}

    except Exception as e:
        return {"success": False, "message": f"注销失败: {e}", "raw": "", "retryable": True}


# ==================== 开机自启 ====================

import platform
import sys  # 避免循环依赖

_SYSTEM = platform.system()


def get_app_name() -> str:
    return "AUST校园网自动登录"


def _get_launch_command(silent: bool = False, exe_path: str = "") -> str:
    """获取启动命令（跨平台），返回可执行的命令字符串"""
    if exe_path:
        # 安装/迁移时指向新目录的 exe，而不是当前安装器进程
        if silent:
            return f'"{exe_path}" --silent'
        return f'"{exe_path}"'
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

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_STARTUP_APPROVED_RUN = (
    r"Software\Microsoft\Windows\CurrentVersion\Explorer"
    r"\StartupApproved\Run")


def _startup_approval_disabled(data) -> bool:
    """Windows StartupApproved 二进制值：首字节奇数表示已禁用（常见 03）。"""
    if not isinstance(data, (bytes, bytearray)) or not data:
        return False
    return bool(data[0] & 1)


def _startup_approved_value_windows(app_name):
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, _STARTUP_APPROVED_RUN, 0,
                winreg.KEY_READ) as key:
            try:
                value, _ = winreg.QueryValueEx(key, app_name)
                return value
            except FileNotFoundError:
                return None
    except Exception:
        return None


def _clear_startup_approved_windows(app_name) -> bool:
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, _STARTUP_APPROVED_RUN, 0,
                winreg.KEY_SET_VALUE) as key:
            try:
                winreg.DeleteValue(key, app_name)
            except FileNotFoundError:
                pass
        return True
    except FileNotFoundError:
        return True
    except Exception:
        return False


def _read_run_command_windows(app_name) -> str:
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, _RUN_KEY, 0,
                winreg.KEY_READ) as key:
            try:
                value, _ = winreg.QueryValueEx(key, app_name)
                return str(value or "")
            except FileNotFoundError:
                return ""
    except Exception:
        return ""


def _set_auto_start_windows(enable: bool, silent: bool, exe_path: str = "") -> bool:
    """Windows: 通过 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run 注册表项"""
    try:
        import winreg
        app_name = get_app_name()

        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, _RUN_KEY, 0,
                winreg.KEY_SET_VALUE) as key:
            if enable:
                cmd = _get_launch_command(silent, exe_path=exe_path)
                winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, app_name)
                except FileNotFoundError:
                    pass
        # 任务管理器/系统优化工具可能把启动项标记为“已禁用”；
        # 重新开启时必须清掉 StartupApproved 的禁用标记，否则仍不会自启。
        _clear_startup_approved_windows(app_name)
        if enable and _startup_approval_disabled(
                _startup_approved_value_windows(app_name)):
            return False
        return True
    except Exception as e:
        print(f"设置开机自启失败: {e}")
        return False


def _is_auto_start_enabled_windows() -> bool:
    try:
        app_name = get_app_name()
        value = _read_run_command_windows(app_name)
        if not value:
            return False
        if _startup_approval_disabled(_startup_approved_value_windows(app_name)):
            return False
        return True
    except Exception:
        return False


def _is_auto_start_silent_windows() -> bool:
    try:
        app_name = get_app_name()
        return "--silent" in _read_run_command_windows(app_name)
    except Exception:
        return False


def is_auto_start_disabled() -> bool:
    """Run 项存在，但被 Windows 启动应用/优化工具标记为禁用。"""
    if _SYSTEM != "Windows":
        return False
    try:
        app_name = get_app_name()
        if not _read_run_command_windows(app_name):
            return False
        return _startup_approval_disabled(
            _startup_approved_value_windows(app_name))
    except Exception:
        return False


def get_auto_start_command() -> str:
    if _SYSTEM == "Windows":
        return _read_run_command_windows(get_app_name())
    return ""


def _commands_equal(left, right) -> bool:
    return os.path.normcase(str(left or "").strip()) == os.path.normcase(
        str(right or "").strip())


def ensure_auto_start(exe_path, desired_enabled=False,
                      desired_silent=False) -> dict:
    """启动时校正开机自启：修复丢失/旧路径；不覆盖 Windows 的“已禁用”。"""
    result = {
        "enabled": False, "silent": False, "windows_disabled": False,
        "repaired": False, "error": "", "command": "", "expected": "",
    }
    if _SYSTEM != "Windows":
        result["enabled"] = bool(is_auto_start_enabled())
        result["silent"] = bool(is_auto_start_silent())
        return result
    try:
        app_name = get_app_name()
        command = _read_run_command_windows(app_name)
        result["command"] = command
        if command and _startup_approval_disabled(
                _startup_approved_value_windows(app_name)):
            result["windows_disabled"] = True
            result["silent"] = "--silent" in command
            return result
        want = bool(desired_enabled) or bool(command)
        if not want:
            return result
        silent = (bool(desired_silent) if desired_enabled
                  else "--silent" in command)
        expected = _get_launch_command(
            silent, exe_path=os.path.abspath(str(exe_path)))
        result["expected"] = expected
        result["silent"] = silent
        if command and _commands_equal(command, expected):
            result["enabled"] = True
            return result
        ok = set_auto_start(True, silent=silent, exe_path=exe_path)
        result["enabled"] = bool(is_auto_start_enabled())
        result["silent"] = bool(is_auto_start_silent())
        result["repaired"] = bool(ok and result["enabled"])
        if not result["repaired"]:
            result["error"] = (
                "写入开机自启失败（可能被安全软件、启动项管理或组策略拦截）")
        return result
    except Exception as exc:
        result["error"] = f"检查开机自启失败：{exc}"
        return result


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

def set_auto_start(enable: bool, silent: bool = False,
                   exe_path: str = "") -> bool:
    """
    设置/取消开机自启（跨平台）。
    - Windows: HKCU 注册表 Run 键
    - macOS: ~/Library/LaunchAgents plist
    - Linux: ~/.config/autostart .desktop 文件
    """
    if _SYSTEM == "Windows":
        return _set_auto_start_windows(enable, silent, exe_path=exe_path)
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

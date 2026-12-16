"""
只读断网诊断。

采集本机网卡/IP/网关/DNS/代理/VPN 信息，探测校园门户与外网，
并结合最近一次登录失败的门户返回，给出可能原因与建议。

原则：
- 只读：不修改 IP/DNS/代理，不修复网络，不发送登录请求；
- 账号类结论仅来自门户在登录失败时的返回（欠费/停用/绑定等）；
- 诊断报告不包含密码、登录 URL；原始门户文案会做 URL 脱敏和长度限制。
"""

import datetime
import json
import os
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import requests

from core.login import (
    check_portal_online, fetch_portal_context, mask_url, portal_reachable,
)

STATUS_TEXT = {
    "ok": "正常",
    "warn": "注意",
    "fail": "异常",
    "info": "信息",
    "unknown": "未知",
}

EXTERNAL_TEST_URLS = (
    "http://www.baidu.com",
    "http://www.qq.com",
    "http://www.bilibili.com",
)
AUST_STRONG_KEYWORDS = ("10.255.0.19", "Dr.COM")
AUST_WEAK_KEYWORDS = (
    "请输入账号", "登录密码", "教职工请选择", "学生请选择",
    "运营商出口登录", "校园网认证",
)
GENERIC_PORTAL_KEYWORDS = (
    "认证", "登录", "上网", "portal", "login", "captive", "proxy", "wifi", "网络",
)
VPN_PATTERN = re.compile(
    r"vpn|tap|tun|wireguard|tailscale|zerotier|radmin|openvpn|clash|mihomo|"
    r"sing-box|v2ray|wintun|easyconnect|anyconnect",
    re.IGNORECASE,
)


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _field(obj, *names):
    if not isinstance(obj, dict):
        return None
    lowered = {str(key).lower(): value for key, value in obj.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


def _parse_snapshot_payload(payload):
    """Normalize PowerShell JSON into a stable snapshot dict."""
    if isinstance(payload, list):
        payload = payload[-1] if payload else {}
    if not isinstance(payload, dict):
        payload = {}
    adapters = []
    for item in _as_list(_field(payload, "adapters")):
        name = str(_field(item, "Name", "name") or "")
        if not name:
            continue
        adapters.append({
            "name": name,
            "description": str(_field(item, "InterfaceDescription", "Description") or ""),
            "status": str(_field(item, "Status") or ""),
            "link_speed": str(_field(item, "LinkSpeed") or ""),
        })
    ipv4 = []
    for item in _as_list(_field(payload, "ipv4")):
        address = str(_field(item, "IPAddress") or "")
        if not address:
            continue
        ipv4.append({
            "interface": str(_field(item, "InterfaceAlias") or ""),
            "address": address,
            "prefix": _field(item, "PrefixLength"),
            "state": str(_field(item, "AddressState") or ""),
        })
    routes = []
    for item in _as_list(_field(payload, "routes")):
        next_hop = str(_field(item, "NextHop") or "")
        if not next_hop:
            continue
        routes.append({
            "interface": str(_field(item, "InterfaceAlias") or ""),
            "next_hop": next_hop,
            "route_metric": _field(item, "RouteMetric"),
            "interface_metric": _field(item, "InterfaceMetric"),
        })
    dns = []
    for item in _as_list(_field(payload, "dns")):
        servers = []
        for server in _as_list(_field(item, "ServerAddresses")):
            text = str(server or "").strip()
            if text:
                servers.append(text)
        if servers:
            dns.append({
                "interface": str(_field(item, "InterfaceAlias") or ""),
                "servers": servers,
            })
    return {"adapters": adapters, "ipv4": ipv4, "routes": routes, "dns": dns}


def _read_proxy_settings():
    enabled = False
    server = ""
    auto_config = ""
    env_proxy = ""
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
                 "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name, "").strip()
        if value:
            env_proxy = value
            break
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
                try:
                    enabled = bool(winreg.QueryValueEx(key, "ProxyEnable")[0])
                except Exception:
                    enabled = False
                try:
                    server = str(winreg.QueryValueEx(key, "ProxyServer")[0] or "")
                except Exception:
                    server = ""
                try:
                    auto_config = str(winreg.QueryValueEx(key, "AutoConfigURL")[0] or "")
                except Exception:
                    auto_config = ""
        except Exception:
            pass
    return {
        "enabled": bool(enabled or env_proxy or auto_config),
        "server": server or env_proxy,
        "auto_config": auto_config,
        "from_env": bool(env_proxy),
    }


def _fallback_local_ip(server):
    try:
        host = str(server or "10.255.0.19").replace("http://", "").replace("https://", "")
        host = host.split("/", 1)[0].split(":", 1)[0]
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(1.0)
        probe.connect((host, 80))
        address = probe.getsockname()[0]
        probe.close()
        return address
    except Exception:
        return ""


def collect_network_snapshot(server="10.255.0.19"):
    """Collect local adapter/IP/gateway/DNS/proxy/VPN information (read-only)."""
    snapshot = {
        "platform": "Windows" if os.name == "nt" else os.name,
        "adapters": [],
        "ipv4": [],
        "routes": [],
        "dns": [],
        "proxy": _read_proxy_settings(),
        "vpn_hints": [],
        "errors": [],
        "available": False,
        "fallback_ip": "",
    }
    if os.name == "nt":
        script = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$out = [ordered]@{
  adapters = @(Get-NetAdapter | Select-Object Name,InterfaceDescription,Status,LinkSpeed,ifIndex)
  ipv4 = @(Get-NetIPAddress -AddressFamily IPv4 | Select-Object InterfaceAlias,IPAddress,PrefixLength,AddressState)
  routes = @(Get-NetRoute -AddressFamily IPv4 | Where-Object { $_.DestinationPrefix -eq '0.0.0.0/0' } | Select-Object InterfaceAlias,NextHop,RouteMetric,InterfaceMetric)
  dns = @(Get-DnsClientServerAddress -AddressFamily IPv4 | Select-Object InterfaceAlias,ServerAddresses)
}
$out | ConvertTo-Json -Depth 6 -Compress
"""
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive",
                 "-ExecutionPolicy", "Bypass", "-Command", script],
                capture_output=True, timeout=15, creationflags=flags)
            text = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
            if text.startswith("\ufeff"):
                text = text[1:]
            if proc.returncode == 0 and text:
                parsed = _parse_snapshot_payload(json.loads(text))
                snapshot.update(parsed)
                snapshot["available"] = bool(parsed["adapters"] or parsed["ipv4"])
            else:
                err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
                snapshot["errors"].append(err[:180] or "无法读取本机网络配置")
        except Exception as exc:
            snapshot["errors"].append(f"读取本机网络配置失败: {exc}")
    else:
        snapshot["errors"].append("当前平台仅支持基础本机网络信息")
    if not snapshot["ipv4"]:
        fallback = _fallback_local_ip(server)
        snapshot["fallback_ip"] = fallback
        if fallback:
            snapshot["errors"].append("未能读取完整网卡列表，仅检测到本机 IP")
    # 只把有默认路由的接口视为“正在参与网络”的接口；断开网卡上的
    # APIPA 地址不应把 TAP/虚拟网卡误报成活跃 VPN。
    active_interfaces = {route.get("interface") for route in snapshot["routes"]}
    names = []
    for adapter in snapshot["adapters"]:
        text = f"{adapter['name']} {adapter['description']}"
        is_active = (str(adapter.get("status", "")).lower() in ("up", "connected")
                     or adapter["name"] in active_interfaces)
        if is_active and VPN_PATTERN.search(text):
            names.append(adapter["name"] or adapter["description"])
    snapshot["vpn_hints"] = [name for name in names if name]
    return snapshot


def _dns_lookup(host, timeout=2.5):
    executor = ThreadPoolExecutor(max_workers=1)
    try:
        future = executor.submit(socket.getaddrinfo, host, 80, 0, socket.SOCK_STREAM)
        infos = future.result(timeout=timeout)
        addresses = []
        for info in infos:
            try:
                address = info[4][0]
                if address not in addresses:
                    addresses.append(address)
            except Exception:
                pass
        return bool(addresses), addresses[:2], ""
    except Exception as exc:
        return False, [], str(exc)
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def probe_dns(hosts=("www.baidu.com", "www.qq.com")):
    results = []
    for host in hosts:
        ok, addresses, error = _dns_lookup(host)
        results.append({
            "host": host,
            "ok": ok,
            "addresses": addresses,
            "error": error[:100] if error else "",
        })
    return {"ok": any(item["ok"] for item in results), "results": results}


def _same_site(host_a, host_b):
    def base(host):
        parts = [part for part in str(host or "").lower().split(".") if part]
        if parts and parts[0] in ("www", "m", "mobile"):
            parts = parts[1:]
        return ".".join(parts[-2:]) if len(parts) >= 2 else ".".join(parts)
    return bool(base(host_a)) and base(host_a) == base(host_b)


def _classify_external_content(original_url, final_url, text):
    content = str(text or "")[:4000]
    if (any(keyword in content for keyword in AUST_STRONG_KEYWORDS)
            or any(keyword in content for keyword in AUST_WEAK_KEYWORDS)):
        return "aust_portal"
    original_host = urlsplit(original_url).hostname or ""
    final_host = urlsplit(final_url).hostname or ""
    if final_host and original_host and not _same_site(original_host, final_host):
        lowered = content.lower()
        final_lower = str(final_url or "").lower()
        if (any(word in lowered for word in GENERIC_PORTAL_KEYWORDS)
                or any(word in final_lower for word in ("login", "portal", "captive", "auth"))):
            return "other_portal"
    return "online"


def _fetch_external(url, timeout, hard_timeout):
    def _request():
        return requests.get(
            url, headers={"User-Agent": "Mozilla/5.0"},
            timeout=timeout, allow_redirects=True)

    executor = ThreadPoolExecutor(max_workers=1)
    try:
        return executor.submit(_request).result(timeout=hard_timeout)
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def probe_external(timeout=4):
    results = []
    for url in EXTERNAL_TEST_URLS:
        try:
            response = _fetch_external(url, timeout, timeout + 2)
            status = getattr(response, "status_code", 0)
            text = str(getattr(response, "text", "") or "")
            final_url = str(getattr(response, "url", "") or url)
            if status >= 400:
                kind = "fail"
            else:
                kind = _classify_external_content(url, final_url, text)
            results.append({
                "url": url,
                "ok": kind == "online",
                "kind": kind,
                "status": status,
                "final_url": final_url,
            })
        except Exception as exc:
            results.append({
                "url": url,
                "ok": False,
                "kind": "fail",
                "status": 0,
                "error": str(exc)[:100],
            })
    return {
        "online": any(item["kind"] == "online" for item in results),
        "aust_portal": any(item["kind"] == "aust_portal" for item in results),
        "other_portal": any(item["kind"] == "other_portal" for item in results),
        "results": results,
    }


def probe_portal(server, timeout=4):
    """Read-only portal probes: root, loadConfig and chkstatus (no login)."""
    server = str(server or "").strip()
    if not server:
        return {
            "tested": False, "root_ok": False, "context_ok": False,
            "campus": False, "online": None, "error": "未配置认证服务器",
        }
    context = None
    status = None
    try:
        context = fetch_portal_context(server)
    except Exception:
        context = None
    root_ok = bool(context)
    if context:
        try:
            status = check_portal_online(server)
        except Exception as exc:
            status = {"online": None, "campus": True, "error": str(exc)}
    else:
        try:
            root_ok = bool(portal_reachable(server, timeout=timeout))
        except Exception:
            root_ok = False
    campus = bool(status.get("campus")) if isinstance(status, dict) else bool(context)
    online = status.get("online") if isinstance(status, dict) else None
    error = ""
    if isinstance(status, dict):
        error = str(status.get("error") or status.get("message") or "")
    return {
        "tested": True,
        "root_ok": root_ok,
        "context_ok": bool(context),
        "campus": campus,
        "online": online,
        "result": status.get("result") if isinstance(status, dict) else None,
        "error": error[:160],
    }


def _extract_portal_fields(result):
    """Extract safe portal message fields from a login result (no raw URLs)."""
    fields = {}
    for key in ("msga", "msg", "message", "ret_code", "error"):
        value = result.get(key)
        if value:
            fields[key] = str(value)
    raw = str(result.get("raw") or result.get("raw_text") or "")
    if raw:
        match = re.search(r"\{.*\}", raw, re.S)
        if match:
            try:
                data = json.loads(match.group(0))
                if isinstance(data, dict):
                    for key in ("msga", "msg", "message", "ret_code", "error"):
                        value = data.get(key)
                        if value:
                            fields.setdefault(key, str(value))
            except Exception:
                pass
    return fields


def classify_login_result(last_login, last_login_at=None):
    """Classify the last login failure using only portal-provided messages."""
    when = ""
    if last_login_at:
        try:
            when = last_login_at.strftime("%H:%M:%S")
        except Exception:
            when = str(last_login_at)
    title_prefix = "最近一次登录"
    if not isinstance(last_login, dict) or not last_login:
        return {
            "id": "account", "group": "账号/认证", "title": "账号状态",
            "status": "info",
            "detail": "尚无最近登录记录；欠费、停用、绑定等账号原因需要门户在登录时返回，无法离线预判。",
            "hint": "登录失败后可再次打开断网诊断查看归类结果。",
            "category": "none",
            "suggestions": [],
        }
    if last_login.get("success") and not last_login.get("ghost"):
        return {
            "id": "account", "group": "账号/认证", "title": "账号状态",
            "status": "ok",
            "detail": f"{title_prefix}成功" + (f"（{when}）" if when else "")
                      + "；账号认证本身正常。",
            "hint": "",
            "category": "ok",
            "suggestions": [],
        }
    if last_login.get("ghost"):
        return {
            "id": "account", "group": "账号/认证", "title": "账号状态",
            "status": "warn",
            "detail": f"{title_prefix}返回在线，但外网不可用（疑似幽灵会话）"
                      + (f"（{when}）" if when else ""),
            "hint": "建议使用「强制重连」；若反复出现，可能需要注销旧会话。",
            "category": "ghost",
            "suggestions": ["使用「强制重连」或先注销再重新登录。"],
        }

    message = str(last_login.get("message") or "").strip()
    fields = _extract_portal_fields(last_login)
    parts = []
    for value in [message] + list(fields.values()):
        text = mask_url(value).strip()
        text = re.sub(r"\s+", " ", text)
        if text and text not in parts:
            parts.append(text[:180])
    raw_text = " | ".join(parts)
    lowered = raw_text.lower()
    raw_result = last_login.get("raw_result")

    def make(category, status, title, hint, suggestions):
        detail_parts = []
        if raw_text:
            detail_parts.append(f"门户返回：{raw_text}")
        if raw_result is not None:
            detail_parts.append(f"result={raw_result}")
        if when:
            detail_parts.append(f"时间 {when}")
        return {
            "id": "account", "group": "账号/认证", "title": title,
            "status": status,
            "detail": "；".join(detail_parts) or "门户未返回可读原因",
            "hint": hint,
            "category": category,
            "suggestions": suggestions,
        }

    network_words = (
        "无法连接", "连接超时", "请求超时", "请求出错", "无法解析服务器响应",
        "连接失败", "网络不可用", "timed out", "connection",
    )
    if raw_result is None and any(word in lowered for word in network_words):
        return make(
            "network", "warn", "登录失败：无法连接认证服务器",
            "更像是网络/门户可达性问题，而不是账号问题。",
            ["先确认已连接校园网并检查「断网诊断」中的门户可达性。"])

    arrears_words = (
        "欠费", "余额不足", "欠缴", "未缴费", "缴费", "已停机", "停机",
        "账号过期", "账号已过期", "已过期", "已到期", "到期", "有效期",
        "暂停服务", "服务暂停", "账号暂停",
    )
    disabled_words = ("禁用", "停用", "锁定", "冻结", "销户", "账号失效", "已失效")
    kicked_words = ("被挤", "挤下线", "异地登录", "其他地点", "被踢下线")
    limit_words = ("在线数", "最大在线", "在线终端", "终端数", "同时在线", "达到上限", "超过上限")
    binding_words = ("绑定", "mac", "物理地址", "端口绑定", "ip绑定")
    password_words = (
        "密码错误", "账号或密码", "用户名或密码", "账号不存在",
        "用户不存在", "学号不存在", "密码不正确",
    )

    if any(word in lowered for word in arrears_words):
        return make(
            "arrears", "fail", "疑似账号欠费或状态异常（门户提示）",
            "门户返回中包含欠费/停机/到期等关键词；请以校园网自助服务或网络中心为准。",
            ["到校园网自助服务/营业厅核对余额与账号状态，缴费后重试。",
             "缴费到账后重新点击「一键登录」。"])
    if any(word in lowered for word in disabled_words) or raw_result == 3:
        return make(
            "disabled", "fail", "账号已禁用/锁定/过期（门户提示）",
            "重试通常无效；需要联系校园网管理员处理。",
            ["联系学校网络中心核实账号状态。",
             "如刚修改过密码或套餐，请稍后重试。"])
    if any(word in lowered for word in kicked_words) or raw_result == 6:
        return make(
            "kicked", "warn", "账号被挤下线或其他地点登录",
            "门户提示会话被挤下线；重新登录前先确认是否仍需使用其他设备。",
            ["点击「一键登录」重新认证；必要时先「注销」旧会话。"])
    if any(word in lowered for word in limit_words):
        return make(
            "limit", "fail", "在线终端数超限",
            "同一账号同时在线的设备达到上限。",
            ["先注销其他设备或旧会话，再重新登录。",
             "如无法注销，联系网络中心或等待旧会话超时。"])
    if any(word in lowered for word in binding_words):
        return make(
            "binding", "fail", "账号绑定/终端限制",
            "门户提示账号与终端/端口/MAC 绑定有关。",
            ["确认是否更换了电脑、网卡或网口；按学校要求解绑后重试。",
             "联系网络中心核对绑定信息。"])
    if raw_result == 0 or any(word in lowered for word in password_words):
        if any(word in lowered for word in ("密码", "账号不存在", "用户不存在", "学号不存在")):
            return make(
                "password", "fail", "账号或密码错误（门户提示）",
                "请核对学号与密码；注意运营商出口选择也会影响认证。",
                ["在「配置」页重新核对账号、密码和运营商后重试。"])
        return make(
            "rejected", "fail", "认证被拒绝（账号/密码/欠费/绑定均可能）",
            "门户只返回了认证失败，没有给出可细分的账号原因。",
            ["核对账号密码与运营商；若仍失败，查看门户原文或咨询网络中心。"])
    return make(
        "unknown", "warn", "登录失败（门户未给出可归类原因）",
        "门户返回内容无法对应到常见账号/网络原因。",
        ["查看门户返回原文；必要时到校园网自服务页面确认账号状态。"])


def _check(check_id, group, title, status, detail, hint="", suggestions=None):
    return {
        "id": check_id, "group": group, "title": title, "status": status,
        "detail": detail, "hint": hint, "suggestions": suggestions or [],
    }


def _has_fail(checks, ids):
    return any(item["id"] in ids and item["status"] == "fail" for item in checks)


def _is_apipa(address):
    return str(address or "").startswith("169.254.")


def analyze_evidence(snapshot=None, dns=None, external=None, portal=None,
                     account=None, config=None):
    """Analyze collected evidence into checks, a summary and suggestions."""
    snapshot = snapshot or {}
    dns = dns or {"ok": False, "results": []}
    external = external or {"online": False, "aust_portal": False,
                            "other_portal": False, "results": []}
    account = account or classify_login_result(None)
    config = config or {}
    checks = []

    adapters = snapshot.get("adapters") or []
    ipv4_list = snapshot.get("ipv4") or []
    routes = snapshot.get("routes") or []
    dns_entries = snapshot.get("dns") or []
    errors = snapshot.get("errors") or []
    proxy = snapshot.get("proxy") or {}
    vpn_hints = snapshot.get("vpn_hints") or []

    valid_interface_names = {
        ip.get("interface") for ip in ipv4_list
        if ip.get("address") and not str(ip.get("address")).startswith(("127.", "169.254."))
    }
    active_adapters = [
        adapter for adapter in adapters
        if str(adapter.get("status", "")).lower() in ("up", "connected")
        or adapter.get("name") in valid_interface_names
        or adapter.get("name") in {route.get("interface") for route in routes}
    ]
    if adapters:
        active_names = [
            f"{adapter['name']}({adapter.get('status')})"
            for adapter in active_adapters[:6]
        ]
        if active_names:
            names = "、".join(active_names)
            detail = f"已连接：{names}；共检测到 {len(adapters)} 个适配器"
        else:
            names = "、".join(
                f"{adapter['name']}({adapter.get('status') or '状态未知'})"
                for adapter in adapters[:6])
            detail = f"检测到 {len(adapters)} 个适配器：{names}"
        checks.append(_check(
            "adapter", "本机网络", "网卡", "ok" if active_adapters else "fail",
            detail,
            "未检测到已连接的网络适配器。" if not active_adapters
            else "存在已连接/已配置 IP 的适配器。"))
    else:
        fallback = snapshot.get("fallback_ip") or ""
        if fallback:
            checks.append(_check(
                "adapter", "本机网络", "网卡", "warn",
                f"未能读取完整网卡列表，仅检测到本机 IP {fallback}。",
                "；".join(errors[:2])))
        else:
            checks.append(_check(
                "adapter", "本机网络", "网卡", "unknown",
                "无法读取本机网络适配器信息。",
                "；".join(errors[:2]) or "当前平台/权限可能限制读取。"))

    usable_ips = []
    apipa_ips = []
    for ip in ipv4_list:
        address = str(ip.get("address") or "")
        if not address or address.startswith("127."):
            continue
        if _is_apipa(address):
            apipa_ips.append(ip)
            continue
        usable_ips.append(ip)

    def _route_metric(route):
        try:
            return float(route.get("route_metric") or 0) + float(
                route.get("interface_metric") or 0)
        except (TypeError, ValueError):
            return 999999.0

    gateways = sorted(
        [route for route in routes if route.get("next_hop")], key=_route_metric)
    primary_route = gateways[0] if gateways else None
    primary_interface = primary_route.get("interface") if primary_route else ""
    primary_ips = [
        ip for ip in usable_ips
        if primary_interface and ip.get("interface") == primary_interface
    ]

    if primary_route and primary_ips:
        detail = "主接口：" + "、".join(
            f"{ip.get('interface') or '网卡'} {ip['address']}"
            + (f"/{ip['prefix']}" if ip.get("prefix") else "")
            for ip in primary_ips[:3])
        others = [ip for ip in usable_ips if ip not in primary_ips]
        if others:
            detail += f"；另有 {len(others)} 个其他接口/虚拟网卡地址"
        checks.append(_check(
            "ipv4", "本机网络", "IP 地址", "ok", detail,
            "主网络接口已获取有效 IPv4 地址。"))
    elif primary_route and not primary_ips:
        if usable_ips:
            checks.append(_check(
                "ipv4", "本机网络", "IP 地址", "fail",
                f"主接口 {primary_interface or '默认路由接口'} 未获取到有效 IPv4 地址；"
                "仅其他接口/虚拟网卡有地址。",
                "可能是主网卡 DHCP 失败、Wi-Fi 未完成连接，或默认路由被 VPN/虚拟网卡占用。"))
        elif apipa_ips:
            checks.append(_check(
                "ipv4", "本机网络", "IP 地址", "fail",
                "只获取到 169.254.x.x（APIPA）地址，未从 DHCP 获得有效 IP。",
                "检查 Wi-Fi/网线、路由器 DHCP，或尝试重新连接网络。"))
        else:
            checks.append(_check(
                "ipv4", "本机网络", "IP 地址", "fail",
                "主网络接口未获取到有效 IPv4 地址。",
                "可能是 DHCP 失败、网线未插好或 Wi-Fi 未完成连接。"))
    elif usable_ips:
        detail = "、".join(
            f"{ip.get('interface') or '网卡'} {ip['address']}"
            + (f"/{ip['prefix']}" if ip.get("prefix") else "")
            for ip in usable_ips[:4])
        checks.append(_check(
            "ipv4", "本机网络", "IP 地址", "ok", detail,
            "已获取有效 IPv4 地址。"))
    elif snapshot.get("fallback_ip"):
        checks.append(_check(
            "ipv4", "本机网络", "IP 地址", "warn",
            f"检测到本机 IP {snapshot['fallback_ip']}（网卡信息不完整）。",
            "；".join(errors[:2])))
    elif apipa_ips:
        checks.append(_check(
            "ipv4", "本机网络", "IP 地址", "fail",
            "只获取到 169.254.x.x（APIPA）地址，未从 DHCP 获得有效 IP。",
            "检查 Wi-Fi/网线、路由器 DHCP，或尝试重新连接网络。"))
    elif adapters or ipv4_list:
        checks.append(_check(
            "ipv4", "本机网络", "IP 地址", "fail",
            "未获取到有效 IPv4 地址。",
            "可能是 DHCP 失败、网线未插好或 Wi-Fi 未完成连接。"))
    elif errors:
        checks.append(_check(
            "ipv4", "本机网络", "IP 地址", "unknown",
            "无法确认本机 IPv4 配置。", "；".join(errors[:2])))
    else:
        checks.append(_check(
            "ipv4", "本机网络", "IP 地址", "fail",
            "未检测到有效 IPv4 地址。", "请确认已连接网络。"))

    if gateways:
        gateway_detail = "主默认路由：" + (
            f"{primary_route.get('interface') or '默认路由'} → "
            f"{primary_route.get('next_hop')}")
        if len(gateways) > 1:
            gateway_detail += "；其他默认路由：" + "、".join(
                f"{route.get('interface')} → {route.get('next_hop')}"
                for route in gateways[1:4])
        gateway_status = "warn" if len(gateways) > 1 else "ok"
        gateway_hint = ("存在多条默认路由（可能有 VPN/多网卡），可能影响校园网访问。"
                        if len(gateways) > 1 else "默认网关已配置。")
        if primary_interface and VPN_PATTERN.search(str(primary_interface)):
            gateway_hint = "主默认路由经过 VPN/虚拟网卡，可能导致校园网门户不可达。"
        checks.append(_check(
            "gateway", "本机网络", "默认网关", gateway_status,
            gateway_detail, gateway_hint))
    elif snapshot.get("fallback_ip"):
        checks.append(_check(
            "gateway", "本机网络", "默认网关", "unknown",
            "未能读取默认网关。", "本机 IP 已获取，但网关信息不完整。"))
    elif adapters or routes:
        checks.append(_check(
            "gateway", "本机网络", "默认网关", "fail",
            "未找到默认网关。",
            "可能是本机网络配置不完整（DHCP/静态 IP/路由问题）。"))
    else:
        checks.append(_check(
            "gateway", "本机网络", "默认网关", "unknown",
            "无法读取默认网关信息。", "；".join(errors[:2])))

    dns_servers = []
    preferred_dns_entries = [
        entry for entry in dns_entries
        if primary_interface and entry.get("interface") == primary_interface
    ]
    for entry in (preferred_dns_entries or dns_entries):
        for server in entry.get("servers") or []:
            if server not in dns_servers:
                dns_servers.append(server)
    dns_failed_hosts = [item["host"] for item in dns.get("results", []) if not item.get("ok")]
    if dns.get("ok"):
        dns_detail = "域名解析正常" + (f"（{', '.join(dns_servers[:4])}）" if dns_servers else "")
        if dns_failed_hosts:
            dns_detail += f"；部分域名失败：{', '.join(dns_failed_hosts[:3])}"
        checks.append(_check(
            "dns", "本机网络", "DNS", "ok" if not dns_failed_hosts else "warn",
            dns_detail, "DNS 解析可用。"))
    elif dns.get("results"):
        checks.append(_check(
            "dns", "本机网络", "DNS", "fail",
            "外网域名解析失败" + (f"（配置的 DNS：{', '.join(dns_servers[:4])}）"
                              if dns_servers else "（未读取到 DNS 配置）"),
            "可能是 DNS 配置错误、DHCP 未下发 DNS，或当前无外网连接。"))
    else:
        checks.append(_check(
            "dns", "本机网络", "DNS", "unknown", "未执行 DNS 解析检测。", ""))

    proxy_enabled = bool(proxy.get("enabled"))
    if proxy_enabled or vpn_hints:
        parts = []
        if proxy_enabled:
            parts.append(
                "检测到系统代理/自动配置"
                + (f"：{proxy.get('server') or proxy.get('auto_config') or '已启用'}"
                   if (proxy.get("server") or proxy.get("auto_config")) else ""))
        if vpn_hints:
            parts.append("检测到 VPN/虚拟网卡：" + "、".join(vpn_hints[:4]))
        checks.append(_check(
            "proxy_vpn", "本机网络", "代理/VPN", "warn",
            "；".join(parts),
            "VPN、代理或网络加速器可能分流/拦截认证与外网探测；"
            "如非必要，诊断/登录时可暂时关闭后重试。"))
    else:
        checks.append(_check(
            "proxy_vpn", "本机网络", "代理/VPN", "ok",
            "未检测到系统代理、环境变量代理或常见 VPN/虚拟网卡。", ""))

    proxy_note = ""
    if proxy_enabled:
        proxy_note = "检测到代理设置；浏览器与程序的代理行为可能不同。"
    elif vpn_hints:
        proxy_note = "检测到 VPN/虚拟网卡；可能影响路由或认证。"

    ext_results = external.get("results") or []
    if external.get("online"):
        ok_urls = [item["url"] for item in ext_results if item.get("ok")]
        checks.append(_check(
            "external", "校园网/外网", "外网访问", "ok",
            "可访问：" + "、".join(ok_urls[:3]),
            proxy_note or "外网访问正常；当前可能已在线或连接的是其他可用网络。"))
    elif external.get("aust_portal"):
        urls = [item["url"] for item in ext_results if item.get("kind") == "aust_portal"]
        checks.append(_check(
            "external", "校园网/外网", "外网访问", "warn",
            "访问外网时被劫持到 AUST 校园网门户页：" + "、".join(urls[:3]),
            "这是校园网未认证时的正常现象；登录成功后即可恢复外网。"))
    elif external.get("other_portal"):
        urls = [item["url"] for item in ext_results if item.get("kind") == "other_portal"]
        checks.append(_check(
            "external", "校园网/外网", "外网访问", "warn",
            "访问外网时被跳转到其他认证/门户页面：" + "、".join(urls[:3]),
            "当前可能连接了其他需要认证的网络（如酒店/其他校园网）。"))
    elif ext_results:
        checks.append(_check(
            "external", "校园网/外网", "外网访问", "fail",
            "百度/QQ/B站 等测试地址均不可访问。",
            proxy_note or "可能是未认证、未连接校园网，或本机路由/DNS 异常。"))
    else:
        checks.append(_check(
            "external", "校园网/外网", "外网访问", "unknown",
            "未执行外网访问检测。", ""))

    portal_tested = bool(portal and portal.get("tested"))
    portal_reachable = bool(portal and portal.get("root_ok"))
    portal_campus = bool(portal and portal.get("campus"))
    portal_online = portal.get("online") if isinstance(portal, dict) else None
    server = str(config.get("server") or "10.255.0.19")
    if not portal_tested:
        checks.append(_check(
            "portal", "校园网/外网", "校园门户", "info",
            "本次未探测校园门户（外网正常时无需探测，避免打扰）。", ""))
    elif portal_reachable:
        if portal_campus:
            state = {True: "已在线", False: "未在线"}.get(portal_online, "状态未知")
            checks.append(_check(
                "portal", "校园网/外网", "校园门户", "ok",
                f"{server}:801 可访问，AUST 门户配置读取成功；chkstatus：{state}。",
                "门户服务正常。"))
        else:
            checks.append(_check(
                "portal", "校园网/外网", "校园门户", "warn",
                f"{server} 根路径可达，但无法确认 AUST 门户配置。",
                "可能连接的不是 AUST 校园网，或门户接口暂时异常。"))
    else:
        checks.append(_check(
            "portal", "校园网/外网", "校园门户", "fail",
            f"无法访问校园认证门户 {server}:801。",
            "可能未连接校园网，或门户服务器/到门户的链路异常。"))

    checks.append(account)

    local_fail = _has_fail(checks, {"adapter", "ipv4", "gateway"})
    dns_fail = any(item["id"] == "dns" and item["status"] == "fail" for item in checks)
    wifi_unknown = any(item["id"] == "adapter" and item["status"] == "unknown" for item in checks)
    account_failed = (account.get("id") == "account"
                      and account.get("status") == "fail"
                      and account.get("category") not in ("network", "none", "unknown"))
    account_suggestions = list(account.get("suggestions") or [])

    summary = {"level": "warn", "title": "无法确定断网原因",
               "detail": "", "suggestions": []}

    def set_summary(level, title, detail, suggestions=None):
        nonlocal summary
        summary = {
            "level": level, "title": title, "detail": detail,
            "suggestions": list(dict.fromkeys(suggestions or []))[:6],
        }

    if local_fail:
        titles = []
        for item in checks:
            if item["id"] in ("adapter", "ipv4", "gateway") and item["status"] == "fail":
                titles.append(item["title"])
        hints = [item["hint"] for item in checks
                 if item["id"] in ("adapter", "ipv4", "gateway")
                 and item["status"] == "fail" and item.get("hint")]
        if any(item["id"] == "adapter" and item["status"] == "fail" for item in checks):
            set_summary("fail", "未检测到可用的本机网络连接",
                        "没有发现已连接/已配置 IP 的网卡。",
                        hints + ["检查 Wi-Fi 是否连接、网线是否插好、网卡是否被禁用。"])
        elif any(item["id"] == "ipv4" and item["status"] == "fail" for item in checks):
            set_summary("fail", "本机未获取到有效 IP 地址",
                        "本机网络配置/DHCP 或连接状态异常，通常不是校园网账号问题。",
                        hints + ["重新连接 Wi-Fi 或插拔网线；必要时重启路由器/DHCP。"])
        elif any(item["id"] == "gateway" and item["status"] == "fail" for item in checks):
            set_summary("fail", "本机网络配置不完整：未找到默认网关",
                        "本机有网络接口/地址，但缺少默认网关，无法正常路由到校园门户和外网。",
                        hints + ["检查 Wi-Fi/网线连接、DHCP 或静态 IP/网关设置。"])
        else:
            set_summary("fail", "本机网络配置存在异常",
                        "请查看本机网络诊断项。",
                        hints)
    elif external.get("online"):
        level = "warn" if (proxy_enabled or vpn_hints) else "ok"
        detail = "外网访问正常。如果当前在校园网内，说明网络基本正常；如果不在校园网，则可能只是连接了其他可用网络。"
        if proxy_note:
            detail += proxy_note
        set_summary(level, "外网访问正常", detail,
                    [proxy_note] if proxy_note else [])
    elif dns_fail and portal_reachable and portal_campus:
        set_summary(
            "fail", "DNS 解析失败（本机 DNS 配置可能异常）",
            "校园门户可访问，但外网域名无法解析；可能是 DNS 配置/DHCP 未下发 DNS，"
            "而不是账号或校园网认证问题。",
            ["检查本机 DNS 是否为自动获取，或临时改为学校/公共 DNS 后重试。",
             "如果只是浏览网页异常，可尝试刷新 DNS 或重连网络。"])
    elif portal_campus and portal_online is True:
        set_summary(
            "warn", "疑似幽灵会话：门户显示在线，但外网不可用",
            "chkstatus 显示账号在线，但外网探测失败；可能是会话异常或出口受限。",
            ["点击「强制重连」：先注销旧会话，再重新登录。",
             "若反复出现，请保留日志并联系网络中心。"])
    elif portal_campus and portal_online is False:
        if account_failed:
            set_summary("fail", account["title"], account["detail"],
                        account_suggestions)
        elif account.get("category") == "network":
            set_summary(
                "warn", "校园网未认证，且上次登录无法连接认证服务器",
                "门户可达且 chkstatus 未在线；上次登录失败原因是网络/服务器连接异常。",
                ["稍等片刻再点击「一键登录」；同时检查代理/VPN 与门户状态。"])
        else:
            suggestions = ["点击「一键登录」重新认证。"]
            if account.get("category") == "none":
                suggestions.append("如仍失败，查看账号是否欠费/停用；登录失败后本页会给出归类。")
            set_summary(
                "warn", "校园网未认证（本机网络和门户正常）",
                "本机网络配置与校园门户均正常，但 chkstatus 显示未在线；"
                "通常只需重新认证。",
                suggestions + account_suggestions)
    elif portal_campus and portal_online is None:
        if account_failed:
            set_summary("fail", account["title"], account["detail"], account_suggestions)
        else:
            set_summary(
                "warn", "门户可达，但无法确认在线状态",
                "AUST 门户配置可读取，但 chkstatus 未返回可确认结果。",
                ["稍后点击「刷新」或「一键登录」重试。"])
    elif portal_tested and not portal_reachable:
        if external.get("aust_portal"):
            set_summary(
                "warn", "已连接校园网，但认证门户不可达",
                f"外网请求被劫持到校园门户，但无法访问 {server}:801；"
                "可能是门户服务器维护或到认证服务器的链路异常。",
                ["稍后重试；如持续存在，联系网络中心确认认证服务状态。"])
        elif external.get("other_portal"):
            set_summary(
                "warn", "疑似连接了其他需要认证的网络",
                "外网被跳转到其他门户页，且 AUST 校园门户不可达。",
                ["确认已连接 AUST 校园网 Wi-Fi/网线，而不是其他网络。"])
        elif external.get("online"):
            set_summary("ok", "外网访问正常", "未探测校园门户。")
        else:
            hints = ["确认已连接校园网 Wi-Fi/网线，而不是其他网络。",
                     "如使用 VPN/代理/加速器，可暂时关闭后重试。",
                     "如果同宿舍/同区域同学也连不上，可能是校园网或门户服务器异常。"]
            if proxy_note:
                hints.insert(0, proxy_note)
            set_summary(
                "fail", "未连接校园网，或校园门户服务器不可达",
                f"外网不可用，且无法访问校园认证门户 {server}:801。",
                hints)
    elif portal_tested and portal_reachable and not portal_campus:
        set_summary(
            "warn", "校园门户可达，但未确认 AUST 认证配置",
            f"{server} 有响应，但未能读取 AUST ePortal 配置；可能连接的不是 AUST 校园网，或门户接口异常。",
            ["确认所在网络为 AUST 校园网；稍后重试或联系网络中心。"])
    elif portal_tested and portal_reachable and portal_online is None:
        set_summary(
            "warn", "无法确认校园网在线状态",
            "门户有响应，但 chkstatus 未返回可确认结果。",
            ["稍后重试；如持续存在，联系网络中心。"])
    else:
        hints = []
        if dns_fail:
            hints.append("DNS 解析失败，请检查本机 DNS 配置。")
        if proxy_note:
            hints.append(proxy_note)
        hints.append("稍后重试，或确认当前是否在校园网环境。")
        set_summary(
            "warn", "断网原因暂无法确定",
            "本次采集到的证据不足以确定具体原因，请结合诊断项和门户返回查看。",
            hints)

    if not summary["suggestions"]:
        summary["suggestions"] = list(dict.fromkeys(account_suggestions))[:4]
    if proxy_note and proxy_note not in summary["detail"] and not local_fail:
        summary["detail"] = (summary["detail"] + " " + proxy_note).strip()
        if summary["level"] == "ok":
            summary["level"] = "warn"

    report = build_report(checks, summary, config)
    return {
        "ok": True,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": summary,
        "checks": checks,
        "report": report,
        "server": server,
    }


def build_report(checks, summary, config=None):
    lines = [
        "AUST 校园网自动登录 · 断网诊断报告",
        f"生成时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        f"结论：{summary.get('title', '')}",
        f"说明：{summary.get('detail', '')}",
    ]
    if summary.get("suggestions"):
        lines.append("建议：")
        for item in summary["suggestions"]:
            lines.append(f"  - {item}")
    lines.append("")
    current_group = None
    for item in checks:
        group = item.get("group") or "其他"
        if group != current_group:
            current_group = group
            lines.append(f"【{group}】")
        status = STATUS_TEXT.get(item.get("status"), str(item.get("status")))
        lines.append(f"[{status}] {item.get('title', '')}：{item.get('detail', '')}")
        if item.get("hint"):
            lines.append(f"        {item['hint']}")
    lines.append("")
    lines.append("本报告由只读检测生成：未修改网络配置、未发送登录请求；请勿把包含敏感信息的报告随意公开。")
    return "\n".join(lines)


def _error_result(message):
    summary = {
        "level": "warn", "title": "诊断执行失败",
        "detail": str(message)[:200],
        "suggestions": ["稍后重试；若持续失败，请查看程序日志或手动检查网络。"],
    }
    checks = [_check("internal", "其他", "诊断执行", "fail",
                     str(message)[:200], "")]
    return {
        "ok": False,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": summary,
        "checks": checks,
        "report": build_report(checks, summary),
    }


def diagnose_network(config=None, last_login=None, last_login_at=None):
    """Run the full read-only diagnosis (blocking; call from a worker thread)."""
    try:
        if config is None:
            from core.config import load_config
            config = load_config()
        server = str(config.get("server") or "10.255.0.19")
        snapshot = collect_network_snapshot(server)
        dns = probe_dns()
        external = probe_external()
        portal = None
        if (not external.get("online")) or external.get("aust_portal"):
            portal = probe_portal(server)
        account = classify_login_result(last_login, last_login_at)
        result = analyze_evidence(
            snapshot=snapshot, dns=dns, external=external,
            portal=portal, account=account, config=config)
        result["generated_at"] = datetime.datetime.now().strftime(
            "%Y-%m-%d %H:%M:%S")
        return result
    except Exception as exc:
        return _error_result(f"诊断异常: {exc}")

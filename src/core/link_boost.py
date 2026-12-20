"""联机增强 v1：本机联机体检 + 可恢复的轻量本机优化。

定位：减少本机原因造成的游戏卡顿/抖动（电源、游戏模式、Wi-Fi 节能）；
不改变校园网出口路由，也不承诺降低到游戏服务器的外网延迟。

优化项（仅 Windows，均可恢复）：
- Windows 游戏模式（HKCU GameBar）
- 临时关闭后台游戏录制（GameDVR；仅开启期间）
- 临时切换高性能电源计划（关闭时恢复原计划）
- 无线适配器节能设为最高性能（关闭时恢复原值）
"""

import os
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from core.diagnostics import collect_network_snapshot

PUBLIC_PING_TARGETS = ("223.5.5.5", "119.29.29.29")
TCP_FALLBACK_TARGETS = (("223.5.5.5", 443), ("119.29.29.29", 443))
PING_COUNT = 3
PING_TIMEOUT_MS = 1000
HIGH_PERF_SCHEME_GUID = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
_WIRELESS_SUBGROUP = "19cbb8fa-5279-450e-9fac-8a3d5fedd0c1"
_WIRELESS_SETTING = "12bbebe6-58d6-4636-95bb-3217ef867c1a"
_BOOST_STATE = {}
_REG_GAME_MODE = (
    (r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1),
    (r"Software\Microsoft\GameBar", "AllowAutoGameMode", 1),
)
_REG_GAME_DVR = (
    (r"System\GameConfigStore", "GameDVR_Enabled", 0),
    (r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0),
)
_SCHEME_NAMES = {
    "381b4222-f694-41f0-9685-ff5bb260df2e": "平衡",
    "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": "高性能",
    "a1841308-3541-4fab-bc81-f71556f20b4a": "节能",
}


def _run(cmd, timeout=8):
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        raw = (proc.stdout or b"") + (proc.stderr or b"")
        text = raw.decode("mbcs", errors="ignore")
        return proc.returncode, text
    except Exception as exc:
        return 1, str(exc)


def _parse_ping_output(text):
    """Parse Windows ping output (Chinese/English) into (times_ms, loss_pct)."""
    text = str(text or "")
    times = [int(value) for value in re.findall(
        r"(?:time|时间)\s*[=<]\s*(\d+)\s*ms", text, flags=re.IGNORECASE)]
    match = re.search(r"(\d+)%", text)
    if match:
        loss = int(match.group(1))
    else:
        loss = 0 if times else 100
    return times, max(0, min(100, loss))


def _jitter(times):
    if len(times) < 2:
        return 0.0
    diffs = [abs(b - a) for a, b in zip(times, times[1:])]
    return round(sum(diffs) / len(diffs), 1)


def _ping_target(target, count=PING_COUNT, timeout_ms=PING_TIMEOUT_MS):
    rc, text = _run(
        ["ping", "-n", str(count), "-w", str(timeout_ms), str(target)],
        timeout=max(5, count * 1.6 + 2))
    times, loss = _parse_ping_output(text)
    return {
        "target": str(target),
        "mode": "icmp",
        "ok": bool(times),
        "loss_pct": loss,
        "avg_ms": round(sum(times) / len(times), 1) if times else None,
        "min_ms": min(times) if times else None,
        "max_ms": max(times) if times else None,
        "jitter_ms": _jitter(times),
        "samples": times,
    }


def _tcp_target(host, port, count=3, timeout=1.0):
    times = []
    for _ in range(count):
        started = time.perf_counter()
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                times.append((time.perf_counter() - started) * 1000)
        except Exception:
            continue
    loss = int(round((count - len(times)) * 100 / count))
    return {
        "target": f"{host}:{port}",
        "mode": "tcp",
        "ok": bool(times),
        "loss_pct": loss,
        "avg_ms": round(sum(times) / len(times), 1) if times else None,
        "min_ms": round(min(times), 1) if times else None,
        "max_ms": round(max(times), 1) if times else None,
        "jitter_ms": _jitter([round(value) for value in times]),
        "samples": [round(value) for value in times],
    }


def measure_latency(gateway=""):
    """Measure public reference latency (+ gateway) with ICMP, TCP fallback."""
    public_targets = list(PUBLIC_PING_TARGETS)
    ping_targets = list(public_targets)
    gw = str(gateway or "").strip()
    if gw and re.fullmatch(r"[0-9A-Fa-f:.]+", gw):
        ping_targets.append(gw)
    results = []
    with ThreadPoolExecutor(max_workers=max(1, len(ping_targets))) as pool:
        futures = [pool.submit(_ping_target, target) for target in ping_targets]
        for future in futures:
            try:
                results.append(future.result())
            except Exception:
                pass
    public_results = [item for item in results if item["target"] in public_targets]
    gateway_result = None
    for item in results:
        if item["target"] == gw and gw not in public_targets:
            gateway_result = item
    responsive = [item for item in public_results if item["ok"]]
    mode = "icmp"
    if not responsive:
        mode = "tcp"
        tcp_results = []
        with ThreadPoolExecutor(max_workers=len(TCP_FALLBACK_TARGETS)) as pool:
            futures = [pool.submit(_tcp_target, host, port)
                       for host, port in TCP_FALLBACK_TARGETS]
            for future in futures:
                try:
                    tcp_results.append(future.result())
                except Exception:
                    pass
        results.extend(tcp_results)
        responsive = [item for item in tcp_results if item["ok"]]
    best = None
    if responsive:
        best = sorted(
            responsive,
            key=lambda item: (item.get("loss_pct") or 0, item.get("avg_ms") or 99999),
        )[0]
    return {
        "ok": bool(best),
        "mode": mode if responsive else "none",
        "latency_ms": best.get("avg_ms") if best else None,
        "jitter_ms": best.get("jitter_ms") if best else None,
        "loss_pct": best.get("loss_pct") if best else None,
        "target": best.get("target") if best else "",
        "results": results,
        "gateway": gateway_result,
        "measured_at": time.strftime("%H:%M:%S"),
    }


def _is_wifi_text(text):
    value = str(text or "").lower()
    return any(word in value for word in (
        "wlan", "wi-fi", "wifi", "wireless", "802.11", "无线"))


def _is_vpn_text(text):
    value = str(text or "").lower()
    return any(word in value for word in (
        "vpn", "wireguard", "tailscale", "zerotier", "radmin",
        "openvpn", "tap-windows", "tun", "wintun"))


def classify_link(snapshot):
    """Classify the primary adapter as wired/wifi/vpn/unknown from a snapshot."""
    routes = sorted(
        [route for route in (snapshot.get("routes") or []) if route.get("next_hop")],
        key=lambda route: (
            float(route.get("route_metric") or 0)
            + float(route.get("interface_metric") or 0)))
    primary = routes[0].get("interface") if routes else ""
    adapters = snapshot.get("adapters") or []
    adapter = next(
        (item for item in adapters
         if primary and item.get("name") == primary), None)
    if adapter is None and adapters:
        # fall back to an Up adapter with the lowest metric / first available
        adapter = next(
            (item for item in adapters
             if str(item.get("status", "")).lower() in ("up", "connected")),
            adapters[0])
    name = str(adapter.get("name") or "") if adapter else ""
    description = str(adapter.get("description") or "") if adapter else ""
    text = f"{name} {description}"
    if _is_vpn_text(text):
        kind = "vpn"
    elif _is_wifi_text(text):
        kind = "wifi"
    elif any(word in text.lower() for word in (
            "ethernet", "以太", "gbe", "802.3", "family controller", "network adapter")):
        kind = "wired"
    else:
        kind = "unknown"
    ips = [
        ip for ip in (snapshot.get("ipv4") or [])
        if primary and ip.get("interface") == primary
        and not str(ip.get("address", "")).startswith(("127.", "169.254."))
    ]
    gateway = routes[0].get("next_hop") if routes else ""
    proxy = snapshot.get("proxy") or {}
    return {
        "kind": kind,
        "adapter": name,
        "description": description,
        "link_speed": str(adapter.get("link_speed") or "") if adapter else "",
        "ip": ips[0].get("address") if ips else "",
        "gateway": gateway or "",
        "vpn_hints": list(snapshot.get("vpn_hints") or []),
        "proxy_enabled": bool(proxy.get("enabled")),
        "proxy_server": proxy.get("server") or proxy.get("auto_config") or "",
        "errors": list(snapshot.get("errors") or []),
    }


def collect_link_info(server="10.255.0.19", snapshot=None):
    """Collect adapter/link info for the 联机增强 tab (read-only)."""
    try:
        snapshot = snapshot if snapshot is not None else collect_network_snapshot(server)
    except Exception as exc:
        return {"kind": "unknown", "adapter": "", "description": "",
                "link_speed": "", "ip": "", "gateway": "", "vpn_hints": [],
                "proxy_enabled": False, "proxy_server": "", "errors": [str(exc)]}
    return classify_link(snapshot)


# --------------------------------------------------------------------------- #
# Reversible local boost (HKCU + powercfg; user-level, no admin required)
# --------------------------------------------------------------------------- #
def _get_reg(path, name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as key:
            value, value_type = winreg.QueryValueEx(key, name)
        return True, value, value_type
    except Exception:
        return False, None, None


def _set_reg(path, name, value, value_type=None):
    import winreg
    if value_type is None:
        value_type = winreg.REG_DWORD
    with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, value_type, value)


def _del_reg(path, name):
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except Exception:
        pass


def _run_powercfg(args, timeout=8):
    return _run(["powercfg"] + list(args), timeout=timeout)


def _active_scheme():
    rc, text = _run_powercfg(["getactivescheme"])
    match = re.search(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", text)
    return match.group(0).lower() if match else ""


def _query_wireless():
    rc, text = _run_powercfg(
        ["query", "SCHEME_CURRENT", _WIRELESS_SUBGROUP, _WIRELESS_SETTING])
    if rc != 0:
        return None, None
    ac_match = re.search(
        r"(?:当前交流电源设置索引|Current AC Power Setting Index)\s*:\s*0x([0-9a-fA-F]+)",
        text, flags=re.IGNORECASE)
    dc_match = re.search(
        r"(?:当前直流电源设置索引|Current DC Power Setting Index)\s*:\s*0x([0-9a-fA-F]+)",
        text, flags=re.IGNORECASE)
    ac = int(ac_match.group(1), 16) if ac_match else None
    dc = int(dc_match.group(1), 16) if dc_match else None
    return ac, dc


def _set_wireless(ac, dc):
    ok = True
    if ac is not None:
        rc, _ = _run_powercfg([
            "setacvalueindex", "SCHEME_CURRENT",
            _WIRELESS_SUBGROUP, _WIRELESS_SETTING, str(int(ac))])
        ok = ok and rc == 0
    if dc is not None:
        rc, _ = _run_powercfg([
            "setdcvalueindex", "SCHEME_CURRENT",
            _WIRELESS_SUBGROUP, _WIRELESS_SETTING, str(int(dc))])
        ok = ok and rc == 0
    return ok


def _scheme_label(guid):
    return _SCHEME_NAMES.get(str(guid or "").lower(), "原电源计划")


def is_boost_enabled():
    return bool(_BOOST_STATE.get("enabled"))


def enable_boost():
    """Apply reversible local game optimizations. Returns items + state."""
    if os.name != "nt":
        return {"ok": False, "enabled": False,
                "error": "本机优化仅支持 Windows；延迟检测仍可使用"}
    if _BOOST_STATE.get("enabled"):
        return {"ok": True, "enabled": True, "already": True, "items": []}
    items = []
    state = {"enabled": True, "registry": [], "power_plan": {},
             "wireless": {}, "started_at": time.time()}

    # 1) Windows Game Mode + disable background Game DVR recording.
    groups = (
        ("Windows 游戏模式", _REG_GAME_MODE),
        ("临时关闭后台游戏录制", _REG_GAME_DVR),
    )
    for title, entries in groups:
        applied = 0
        failed = 0
        for path, name, value in entries:
            try:
                existed, old_value, old_type = _get_reg(path, name)
                state["registry"].append({
                    "path": path, "name": name, "existed": existed,
                    "value": old_value, "type": old_type})
                _set_reg(path, name, value)
                applied += 1
            except Exception:
                failed += 1
        if applied and not failed:
            items.append({"title": title, "status": "applied",
                          "detail": "已启用" if title == "Windows 游戏模式"
                          else "已临时关闭，关闭增强时恢复"})
        elif applied:
            items.append({"title": title, "status": "warn",
                          "detail": f"部分生效（{applied} 项成功，{failed} 项失败）"})
        else:
            items.append({"title": title, "status": "failed",
                          "detail": "设置失败（可能被系统策略限制）"})

    # 2) Temporarily switch to High performance power plan.
    old_scheme = _active_scheme()
    state["power_plan"] = {"old": old_scheme, "switched": False}
    if old_scheme == HIGH_PERF_SCHEME_GUID:
        items.append({"title": "高性能电源计划", "status": "already",
                      "detail": "当前已是高性能计划"})
    else:
        rc, _ = _run_powercfg(["setactive", "SCHEME_MIN"])
        current = _active_scheme()
        if rc == 0 and current == HIGH_PERF_SCHEME_GUID:
            state["power_plan"]["switched"] = True
            items.append({"title": "高性能电源计划", "status": "applied",
                          "detail": f"原计划：{_scheme_label(old_scheme)}，关闭增强时恢复"})
        else:
            items.append({"title": "高性能电源计划", "status": "failed",
                          "detail": "切换失败，继续使用当前电源计划"})

    # 3) Wi-Fi adapter power saving -> maximum performance (AC and DC).
    current_scheme = _active_scheme()
    ac, dc = _query_wireless()
    if ac is None and dc is None:
        items.append({"title": "Wi-Fi 节能", "status": "skipped",
                      "detail": "未读取到无线适配器电源设置（可能无 Wi-Fi 适配器）"})
    else:
        state["wireless"] = {
            "scheme": current_scheme, "ac": ac, "dc": dc, "changed": False}
        if ac == 0 and dc == 0:
            items.append({"title": "Wi-Fi 节能", "status": "already",
                          "detail": "无线适配器已是最高性能"})
        else:
            if _set_wireless(0, 0):
                after_ac, after_dc = _query_wireless()
                if after_ac == 0 and after_dc == 0:
                    state["wireless"]["changed"] = True
                    items.append({"title": "Wi-Fi 节能", "status": "applied",
                                  "detail": "无线适配器节能已设为最高性能（关闭时恢复）"})
                else:
                    items.append({"title": "Wi-Fi 节能", "status": "failed",
                                  "detail": "无线适配器节能设置未生效"})
            else:
                items.append({"title": "Wi-Fi 节能", "status": "failed",
                              "detail": "无线适配器节能设置失败"})

    _BOOST_STATE.clear()
    _BOOST_STATE.update(state)
    return {"ok": True, "enabled": True, "items": items}


def disable_boost():
    """Restore everything enable_boost changed. Safe to call multiple times."""
    if not _BOOST_STATE.get("enabled"):
        return {"ok": True, "enabled": False, "items": []}
    state = dict(_BOOST_STATE)
    items = []

    # Restore wireless power values before switching the plan back.
    wireless = state.get("wireless") or {}
    current_scheme = _active_scheme()
    if wireless.get("changed") and current_scheme == wireless.get("scheme"):
        ok = _set_wireless(wireless.get("ac"), wireless.get("dc"))
        items.append({"title": "Wi-Fi 节能", "status": "restored" if ok else "failed",
                      "detail": "已恢复原无线适配器节能设置" if ok else "恢复失败，请手动检查电源选项"})
    elif wireless.get("changed"):
        items.append({"title": "Wi-Fi 节能", "status": "skipped",
                      "detail": "当前电源计划已变化，未覆盖你手动修改的设置"})

    power = state.get("power_plan") or {}
    if power.get("switched") and current_scheme == HIGH_PERF_SCHEME_GUID:
        old = power.get("old")
        if old:
            rc, _ = _run_powercfg(["setactive", old])
            items.append({"title": "高性能电源计划",
                          "status": "restored" if rc == 0 else "failed",
                          "detail": f"已恢复：{_scheme_label(old)}" if rc == 0
                          else "恢复失败，请手动检查电源计划"})
    elif power.get("switched"):
        items.append({"title": "高性能电源计划", "status": "skipped",
                      "detail": "当前电源计划已变化，未覆盖你手动修改的设置"})

    for record in reversed(state.get("registry") or []):
        try:
            if record.get("existed"):
                _set_reg(record["path"], record["name"],
                         record.get("value"), record.get("type"))
            else:
                _del_reg(record["path"], record["name"])
        except Exception:
            pass

    _BOOST_STATE.clear()
    return {"ok": True, "enabled": False, "items": items}

"""离线测试：断网诊断的证据归类、账号失败分类与报告生成。

不发起真实网络请求，不读取真实配置；网络快照/探测结果均为构造数据。
"""

import datetime
import os
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "src"))

import core.diagnostics as diag  # noqa: E402


def make_snapshot(ip="10.0.61.141", gateway="10.0.0.1", adapter_status="Up",
                  routes=None, dns_servers=None, proxy=None, vpn=None,
                  adapters=None, ipv4=None):
    if adapters is None:
        adapters = [{"name": "以太网 2", "description": "Realtek Ethernet",
                     "status": adapter_status, "link_speed": "1 Gbps"}]
    if ipv4 is None:
        ipv4 = ([{"interface": "以太网 2", "address": ip, "prefix": 15,
                  "state": "Preferred"}] if ip else [])
    if routes is None:
        routes = ([{"interface": "以太网 2", "next_hop": gateway,
                    "route_metric": 0, "interface_metric": 25}] if gateway else [])
    if dns_servers is None:
        dns_servers = ["114.114.114.114"]
    return {
        "platform": "Windows",
        "adapters": adapters,
        "ipv4": ipv4,
        "routes": routes,
        "dns": [{"interface": "以太网 2", "servers": dns_servers}] if dns_servers else [],
        "proxy": proxy or {"enabled": False, "server": "", "auto_config": ""},
        "vpn_hints": vpn or [],
        "errors": [],
        "available": True,
        "fallback_ip": "",
    }


def make_dns(ok=True):
    return {
        "ok": ok,
        "results": [
            {"host": "www.baidu.com", "ok": ok, "addresses": ["1.2.3.4"] if ok else [],
             "error": "" if ok else "timeout"},
            {"host": "www.qq.com", "ok": ok, "addresses": ["5.6.7.8"] if ok else [],
             "error": "" if ok else "timeout"},
        ],
    }


def make_external(online=False, aust=False, other=False):
    results = []
    if online:
        results.append({"url": "http://www.baidu.com", "ok": True, "kind": "online",
                        "status": 200, "final_url": "http://www.baidu.com"})
    elif aust:
        results.append({"url": "http://www.baidu.com", "ok": False, "kind": "aust_portal",
                        "status": 200, "final_url": "http://10.255.0.19/"})
    elif other:
        results.append({"url": "http://www.baidu.com", "ok": False, "kind": "other_portal",
                        "status": 200, "final_url": "http://hotel.example/login"})
    else:
        results.append({"url": "http://www.baidu.com", "ok": False, "kind": "fail",
                        "status": 0, "error": "timeout"})
    return {"online": online, "aust_portal": aust, "other_portal": other,
            "results": results}


def make_portal(root_ok=True, context_ok=True, campus=True, online=False):
    return {
        "tested": True,
        "root_ok": root_ok,
        "context_ok": context_ok,
        "campus": campus,
        "online": online,
        "result": 1 if online else 0,
        "error": "" if root_ok else "timeout",
    }


class DiagnosticsClassificationTests(unittest.TestCase):
    def test_arrears_from_message_and_raw_jsonp(self):
        result = diag.classify_login_result({
            "success": False,
            "message": "认证失败",
            "raw": 'dr1002({"result":0,"msga":"用户欠费，请及时缴费","ret_code":"1"})',
            "raw_result": 0,
            "retryable": False,
        })
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["category"], "arrears")
        self.assertIn("欠费", result["title"])
        self.assertIn("门户返回", result["detail"])
        self.assertIn("缴费", " ".join(result["suggestions"]))

    def test_password_disabled_kicked_and_limit(self):
        password = diag.classify_login_result({
            "success": False, "message": "账号或密码错误", "raw_result": 0})
        self.assertEqual(password["category"], "password")
        self.assertIn("密码", password["title"])

        disabled = diag.classify_login_result({
            "success": False, "message": "账号已禁用", "raw_result": 3})
        self.assertEqual(disabled["category"], "disabled")

        kicked = diag.classify_login_result({
            "success": False, "message": "账号在其他地点登录", "raw_result": 6})
        self.assertEqual(kicked["category"], "kicked")

        limit = diag.classify_login_result({
            "success": False, "message": "在线终端数达到上限", "raw_result": 0})
        self.assertEqual(limit["category"], "limit")

    def test_generic_result_zero_not_mislabeled_as_password(self):
        result = diag.classify_login_result({
            "success": False, "message": "认证拒绝", "raw_result": 0})
        self.assertEqual(result["category"], "rejected")
        self.assertIn("认证被拒绝", result["title"])

    def test_network_error_is_not_account_failure(self):
        result = diag.classify_login_result({
            "success": False, "message": "无法连接到认证服务器，请确认已连接校园网",
            "raw_result": None, "retryable": True})
        self.assertEqual(result["category"], "network")
        self.assertIn("无法连接认证服务器", result["title"])
        self.assertFalse(result.get("suggestions") == [])

    def test_no_login_success_and_ghost(self):
        none = diag.classify_login_result(None)
        self.assertEqual(none["status"], "info")
        ok = diag.classify_login_result({"success": True, "message": "登录成功"})
        self.assertEqual(ok["status"], "ok")
        ghost = diag.classify_login_result({"success": True, "ghost": True})
        self.assertEqual(ghost["category"], "ghost")

    def test_sensitive_url_is_masked_in_report(self):
        result = diag.analyze_evidence(
            snapshot=make_snapshot(),
            dns=make_dns(True),
            external=make_external(online=False, aust=True),
            portal=make_portal(online=False),
            account=diag.classify_login_result({
                "success": False,
                "message": "登录失败 ?DDDDD=20250001&upass=supersecret",
                "raw_result": 0,
            }),
            config={"server": "10.255.0.19"},
        )
        self.assertNotIn("supersecret", result["report"])
        self.assertNotIn("supersecret", str(result["checks"]))


class DiagnosticsAnalyzeTests(unittest.TestCase):
    def test_apipa_dhcp_failure(self):
        snapshot = make_snapshot(
            ip="", gateway="",
            ipv4=[{"interface": "以太网 2", "address": "169.254.10.20",
                   "prefix": 16, "state": "Preferred"}],
            routes=[])
        result = diag.analyze_evidence(
            snapshot=snapshot, dns=make_dns(False),
            external=make_external(False), portal=None,
            account=diag.classify_login_result(None),
            config={"server": "10.255.0.19"})
        self.assertEqual(result["summary"]["level"], "fail")
        self.assertIn("IP", result["summary"]["title"])
        self.assertIn("DHCP", " ".join(result["summary"]["suggestions"]))

    def test_missing_gateway(self):
        snapshot = make_snapshot(gateway="")
        result = diag.analyze_evidence(
            snapshot=snapshot, dns=make_dns(True),
            external=make_external(False), portal=None,
            account=diag.classify_login_result(None),
            config={"server": "10.255.0.19"})
        self.assertEqual(result["summary"]["level"], "fail")
        self.assertIn("网关", result["summary"]["title"])

    def test_external_online_is_ok_without_portal_probe(self):
        result = diag.analyze_evidence(
            snapshot=make_snapshot(), dns=make_dns(True),
            external=make_external(online=True), portal=None,
            account=diag.classify_login_result(None),
            config={"server": "10.255.0.19"})
        self.assertEqual(result["summary"]["level"], "ok")
        self.assertEqual(result["summary"]["title"], "外网访问正常")

    def test_portal_account_arrears_is_summary(self):
        account = diag.classify_login_result({
            "success": False, "message": "用户欠费，请缴费", "raw_result": 0})
        result = diag.analyze_evidence(
            snapshot=make_snapshot(), dns=make_dns(True),
            external=make_external(False, aust=True),
            portal=make_portal(online=False), account=account,
            config={"server": "10.255.0.19"})
        self.assertEqual(result["summary"]["level"], "fail")
        self.assertIn("欠费", result["summary"]["title"])
        self.assertIn("缴费", " ".join(result["summary"]["suggestions"]))

    def test_portal_online_but_internet_down_is_ghost(self):
        result = diag.analyze_evidence(
            snapshot=make_snapshot(), dns=make_dns(True),
            external=make_external(False, aust=True),
            portal=make_portal(online=True),
            account=diag.classify_login_result(None),
            config={"server": "10.255.0.19"})
        self.assertEqual(result["summary"]["level"], "warn")
        self.assertIn("幽灵会话", result["summary"]["title"])

    def test_portal_unreachable_not_on_campus(self):
        result = diag.analyze_evidence(
            snapshot=make_snapshot(), dns=make_dns(True),
            external=make_external(False),
            portal=make_portal(root_ok=False, context_ok=False, campus=False, online=None),
            account=diag.classify_login_result(None),
            config={"server": "10.255.0.19"})
        self.assertEqual(result["summary"]["level"], "fail")
        self.assertIn("未连接校园网", result["summary"]["title"])

    def test_vpn_warning_when_external_online(self):
        snapshot = make_snapshot(
            routes=[
                {"interface": "以太网 2", "next_hop": "10.0.0.1",
                 "route_metric": 0, "interface_metric": 25},
                {"interface": "Radmin VPN", "next_hop": "26.0.0.1",
                 "route_metric": 9000, "interface_metric": 1},
            ],
            vpn=["Radmin VPN"],
        )
        result = diag.analyze_evidence(
            snapshot=snapshot, dns=make_dns(True),
            external=make_external(online=True), portal=None,
            account=diag.classify_login_result(None),
            config={"server": "10.255.0.19"})
        self.assertEqual(result["summary"]["level"], "warn")
        self.assertTrue(any(c["id"] == "proxy_vpn" and c["status"] == "warn"
                            for c in result["checks"]))

    def test_primary_interface_ignores_vpn_apipa(self):
        snapshot = make_snapshot(
            ipv4=[
                {"interface": "Radmin VPN", "address": "26.119.48.209",
                 "prefix": 8, "state": "Preferred"},
                {"interface": "以太网 2", "address": "10.0.61.141",
                 "prefix": 15, "state": "Preferred"},
                {"interface": "以太网 3", "address": "169.254.17.154",
                 "prefix": 16, "state": "Preferred"},
            ],
            routes=[
                {"interface": "Radmin VPN", "next_hop": "26.0.0.1",
                 "route_metric": 9256, "interface_metric": 1},
                {"interface": "以太网 2", "next_hop": "10.0.0.1",
                 "route_metric": 0, "interface_metric": 25},
            ],
        )
        result = diag.analyze_evidence(
            snapshot=snapshot, dns=make_dns(True),
            external=make_external(online=True), portal=None,
            account=diag.classify_login_result(None),
            config={"server": "10.255.0.19"})
        ipv4_check = next(c for c in result["checks"] if c["id"] == "ipv4")
        self.assertEqual(ipv4_check["status"], "ok")
        self.assertIn("10.0.61.141", ipv4_check["detail"])
        self.assertIn("主接口", ipv4_check["detail"])


class DiagnosticsProbeTests(unittest.TestCase):
    def test_snapshot_payload_parsing(self):
        payload = {
            "adapters": {"Name": "以太网 2", "InterfaceDescription": "Realtek",
                         "Status": "Up", "LinkSpeed": "1 Gbps"},
            "ipv4": {"InterfaceAlias": "以太网 2", "IPAddress": "10.0.61.141",
                     "PrefixLength": 15, "AddressState": "Preferred"},
            "routes": {"InterfaceAlias": "以太网 2", "NextHop": "10.0.0.1",
                       "RouteMetric": 0, "InterfaceMetric": 25},
            "dns": {"InterfaceAlias": "以太网 2",
                    "ServerAddresses": ["114.114.114.114", "8.8.8.8"]},
        }
        parsed = diag._parse_snapshot_payload(payload)
        self.assertEqual(parsed["adapters"][0]["name"], "以太网 2")
        self.assertEqual(parsed["ipv4"][0]["address"], "10.0.61.141")
        self.assertEqual(parsed["routes"][0]["next_hop"], "10.0.0.1")
        self.assertEqual(parsed["dns"][0]["servers"], ["114.114.114.114", "8.8.8.8"])

    def test_external_probe_classifies_aust_portal_and_online(self):
        class FakeResp:
            def __init__(self, text, url, status_code=200):
                self.text = text
                self.url = url
                self.status_code = status_code

        old = diag._fetch_external

        def fake_aust(url, timeout, hard_timeout):
            return FakeResp("Dr.COM 校园网登录 请输入账号", "http://10.255.0.19/", 200)

        diag._fetch_external = fake_aust
        self.addCleanup(lambda: setattr(diag, "_fetch_external", old))
        result = diag.probe_external()
        self.assertTrue(result["aust_portal"])
        self.assertFalse(result["online"])

        diag._fetch_external = lambda url, timeout, hard_timeout: FakeResp(
            "ok", "https://www.baidu.com/", 200)
        result = diag.probe_external()
        self.assertTrue(result["online"])
        self.assertFalse(result["aust_portal"])

    def test_external_probe_classifies_other_captive_portal(self):
        class FakeResp:
            text = "请登录认证后上网 portal login"
            url = "http://hotel.example/login"
            status_code = 200

        old = diag._fetch_external
        diag._fetch_external = lambda url, timeout, hard_timeout: FakeResp()
        self.addCleanup(lambda: setattr(diag, "_fetch_external", old))
        result = diag.probe_external()
        self.assertTrue(result["other_portal"])
        self.assertFalse(result["online"])

    def test_orchestrator_skips_portal_probe_when_online(self):
        old_collect = diag.collect_network_snapshot
        old_dns = diag.probe_dns
        old_ext = diag.probe_external
        old_portal = diag.probe_portal
        calls = []
        diag.collect_network_snapshot = lambda server="10.255.0.19": make_snapshot()
        diag.probe_dns = lambda: make_dns(True)
        diag.probe_external = lambda: make_external(online=True)
        diag.probe_portal = lambda server, timeout=4: calls.append("portal") or make_portal()
        self.addCleanup(lambda: setattr(diag, "collect_network_snapshot", old_collect))
        self.addCleanup(lambda: setattr(diag, "probe_dns", old_dns))
        self.addCleanup(lambda: setattr(diag, "probe_external", old_ext))
        self.addCleanup(lambda: setattr(diag, "probe_portal", old_portal))
        result = diag.diagnose_network({"server": "10.255.0.19"})
        self.assertTrue(result["ok"])
        self.assertEqual(calls, [])
        self.assertEqual(result["summary"]["title"], "外网访问正常")

    def test_orchestrator_probes_portal_when_offline(self):
        old_collect = diag.collect_network_snapshot
        old_dns = diag.probe_dns
        old_ext = diag.probe_external
        old_portal = diag.probe_portal
        calls = []
        diag.collect_network_snapshot = lambda server="10.255.0.19": make_snapshot()
        diag.probe_dns = lambda: make_dns(True)
        diag.probe_external = lambda: make_external(False)
        diag.probe_portal = lambda server, timeout=4: calls.append(server) or make_portal(online=False)
        self.addCleanup(lambda: setattr(diag, "collect_network_snapshot", old_collect))
        self.addCleanup(lambda: setattr(diag, "probe_dns", old_dns))
        self.addCleanup(lambda: setattr(diag, "probe_external", old_ext))
        self.addCleanup(lambda: setattr(diag, "probe_portal", old_portal))
        result = diag.diagnose_network({"server": "10.255.0.19"})
        self.assertTrue(result["ok"])
        self.assertEqual(calls, ["10.255.0.19"])
        self.assertIn("未认证", result["summary"]["title"])


if __name__ == "__main__":
    unittest.main()

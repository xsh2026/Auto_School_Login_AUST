"""离线测试：全部网络请求、配置写入、注册表操作和系统时钟都被 mock，
不会触发真实的校园网登录/注销，也不会改动用户配置。"""

import json
import hashlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "src"))

import requests  # noqa: E402

import core.config as config  # noqa: E402
import core.login as login  # noqa: E402
import core.self_update as self_update  # noqa: E402
import core.updater as updater  # noqa: E402
import main as app_main  # noqa: E402
import version  # noqa: E402


class FakeResponse:
    def __init__(self, text="", exc=None):
        self.text = text
        self.exc = exc


class FakeSession:
    def __init__(self, text="", exc=None):
        self.text = text
        self.exc = exc
        self.calls = 0
        self.urls = []

    def get(self, *args, **kwargs):
        self.calls += 1
        self.urls.append(args[0] if args else kwargs.get("url", ""))
        if self.exc:
            raise self.exc
        return FakeResponse(self.text)


class LoginProtocolTests(unittest.TestCase):
    def setUp(self):
        self.old_preflight = login._preflight
        self.old_verify = login._verify_login
        self.old_session = login._session
        login._preflight = lambda server: True
        login._verify_login = lambda server, data: {
            "success": True, "message": "登录成功 ✓（已登录）", "raw": str(data),
        }

    def tearDown(self):
        login._preflight = self.old_preflight
        login._verify_login = self.old_verify
        login._session = self.old_session

    def request(self, payload=None, exc=None):
        login._session = FakeSession(text=payload or "", exc=exc)
        return login.send_login_request("http://10.255.0.19/drcom/login", "10.255.0.19")

    def test_result_1_is_success(self):
        result = self.request('dr1003({"result":1,"msga":"ok"});')
        self.assertTrue(result["success"])
        self.assertFalse(result["already_online"])

    def test_result_2_is_already_online_not_failure(self):
        result = self.request('dr1003({"result":2,"msga":"already online"});')
        self.assertTrue(result["success"])
        self.assertTrue(result["already_online"])
        self.assertTrue(result["message"].startswith("账号已在线"))

    def test_result_2_with_failed_verification_is_not_retried(self):
        login._verify_login = lambda server, data: {
            "success": False, "message": "未检测到登录状态", "retryable": True,
        }
        result = self.request('dr1003({"result":2,"msga":"already online"});')
        self.assertFalse(result["success"])
        self.assertFalse(result["retryable"])
        self.assertIn("强制重连", result["message"])

    def test_bad_password_is_not_retryable(self):
        result = self.request('dr1003({"result":0,"msga":"密码错误"});')
        self.assertFalse(result["success"])
        self.assertEqual(result["raw_result"], 0)
        self.assertFalse(result["retryable"])

    def test_kicked_session_is_retryable(self):
        result = self.request('dr1003({"result":6,"msga":"被挤下线"});')
        self.assertFalse(result["success"])
        self.assertTrue(result["retryable"])

    def test_connection_error_is_retryable(self):
        result = self.request(exc=requests.exceptions.ConnectionError("boom"))
        self.assertFalse(result["success"])
        self.assertTrue(result["retryable"])

    def test_parse_jsonp(self):
        self.assertEqual(login._parse_jsonp('dr1003({"result":1});')["result"], 1)
        self.assertEqual(login._parse_jsonp("not json"), {})

    def test_mask_url_hides_credentials(self):
        masked = login.mask_url(
            "http://10.255.0.19/drcom/login?callback=dr1004"
            "&DDDDD=2025000000%40aust&upass=s3cret"
            "&user_account=2025000000%40aust&user_password=s3cret"
            "&wlan_user_ip=10.0.32.7&wlan_user_mac=000000000000&v=8953"
        )
        self.assertNotIn("s3cret", masked)
        self.assertNotIn("2025000000", masked)
        self.assertNotIn("10.0.32.7", masked)
        self.assertNotIn("000000000000", masked)
        self.assertIn("upass=***", masked)
        self.assertIn("user_password=***", masked)

    def test_portal_reachable_accepts_any_http_response(self):
        old_get = login.requests.get
        calls = []
        login.requests.get = lambda *a, **k: calls.append(k) or FakeResponse("ok")
        try:
            self.assertTrue(login.portal_reachable("10.255.0.19", timeout=2))
            self.assertEqual(calls[0]["allow_redirects"], False)
            login.requests.get = lambda *a, **k: (_ for _ in ()).throw(
                requests.exceptions.ConnectionError("down"))
            self.assertFalse(login.portal_reachable("10.255.0.19", timeout=2))
            self.assertFalse(login.portal_reachable("", timeout=2))
        finally:
            login.requests.get = old_get

    def test_internet_reachable_rejects_portal_pages(self):
        old_get = login.requests.get
        responses = [
            FakeResponse("<html><title>Dr.COM 校园网登录</title></html>"),
            FakeResponse("<html><title>百度一下，你就知道</title></html>"),
        ]
        login.requests.get = lambda *a, **k: responses.pop(0)
        try:
            self.assertTrue(login.internet_reachable(timeout=1))
        finally:
            login.requests.get = old_get

        login.requests.get = lambda *a, **k: FakeResponse("<html>Dr.COM 登录页</html>")
        try:
            self.assertFalse(login.internet_reachable(timeout=1))
        finally:
            login.requests.get = old_get

    def test_build_login_url_matches_official_flow(self):
        context = {
            "program_index": "TESTPROG",
            "page_index": "TESTPAGE",
            "enable_r3": 0,
            "local_ip": "10.0.32.7",
        }
        old_fetch = login.fetch_portal_context
        old_random = login._random_v
        login.fetch_portal_context = lambda server, timeout=5: dict(context)
        login._random_v = lambda: "1234"
        try:
            url = login.build_login_url("u", "p", "student_telecom", "10.255.0.19")
        finally:
            login.fetch_portal_context = old_fetch
            login._random_v = old_random

        parsed = urlparse(url)
        self.assertEqual(parsed.path, "/drcom/login")
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        data = dict(pairs)
        self.assertEqual(data["callback"], "dr1004")
        self.assertEqual(data["DDDDD"], "u@aust")
        self.assertEqual(data["upass"], "p")
        self.assertEqual(data["user_account"], "u@aust")
        self.assertEqual(data["user_password"], "p")
        self.assertEqual(data["0MKKey"], "123456")
        self.assertEqual(data["R1"], "0")
        self.assertEqual(data["R2"], "")
        self.assertEqual(data["R3"], "0")
        self.assertEqual(data["R6"], "1")
        self.assertEqual(data["R7"], "0")
        self.assertEqual(data["para"], "00")
        self.assertEqual(data["v6ip"], "")
        self.assertEqual(data["wlan_user_ip"], "10.0.32.7")
        self.assertEqual(data["wlan_user_ipv6"], "")
        self.assertEqual(data["wlan_user_mac"], "000000000000")
        self.assertEqual(data["wlan_ac_name"], "")
        self.assertEqual(data["jsVersion"], "4.5.1")
        self.assertEqual(data["terminal_type"], "2")
        self.assertEqual(data["mac_type"], "1")
        self.assertEqual(data["operate"], "portal_login")
        self.assertEqual(data["business_type"], "1")
        self.assertEqual(data["enable_r3"], "0")
        self.assertEqual(data["program_index"], "TESTPROG")
        self.assertEqual(data["page_index"], "TESTPAGE")
        self.assertEqual(data["v"], "1234")
        self.assertEqual(data["user_agent"], login._PORTAL_UA)
        self.assertEqual([v for k, v in pairs if k == "lang"], ["zh-cn", "zh"])

    def test_build_login_url_legacy_fallback(self):
        old_fetch = login.fetch_portal_context
        login.fetch_portal_context = lambda server, timeout=5: None
        try:
            url = login.build_login_url("u", "p", "student_telecom", "10.255.0.19")
        finally:
            login.fetch_portal_context = old_fetch
        pairs = parse_qsl(urlparse(url).query, keep_blank_values=True)
        data = dict(pairs)
        self.assertEqual(data["callback"], "dr1003")
        self.assertEqual(data["DDDDD"], "u@aust")
        self.assertEqual(data["R6"], "0")
        self.assertEqual(data["v"], "8953")
        self.assertNotIn("program_index", data)

    def test_isp_account_suffixes_match_official_options(self):
        expected = {
            "teacher": "@jzg",
            "student_telecom": "@aust",
            "student_unicom": "@unicom",
            "student_mobile": "@cmcc",
            "student_free": "",
            "telecom": "@aust",
            "unicom": "@unicom",
            "mobile": "@cmcc",
            "free": "",
            "school": "@aust",
        }
        for isp, suffix in expected.items():
            with self.subTest(isp=isp):
                self.assertEqual(login._account_with_suffix("demo", isp), "demo" + suffix)

    def test_unicom_uses_pc_terminal_mode(self):
        self.assertEqual(login.terminal_mode_for_isp("student_unicom"), "pc")
        self.assertEqual(login.terminal_mode_for_isp("unicom"), "pc")
        for isp in ("student_telecom", "student_mobile", "student_free",
                    "teacher", "telecom", "mobile"):
            self.assertEqual(login.terminal_mode_for_isp(isp), "mobile")

    def test_mac_normalization_and_fast_lookup(self):
        self.assertEqual(login._normalize_mac("C8-53-09-D8-A7-8C"), "c85309d8a78c")
        self.assertEqual(login._normalize_mac("c8:53:09:d8:a7:8c"), "c85309d8a78c")
        self.assertEqual(login._normalize_mac("00-00-00-00-00-00"), "")
        self.assertEqual(login._normalize_mac("not-a-mac"), "")
        old_helper = login._windows_mac_for_ip
        old_cache = dict(login._LOCAL_MAC_CACHE)
        login._LOCAL_MAC_CACHE.clear()
        login._windows_mac_for_ip = lambda ip: "001122334455"
        try:
            if os.name == "nt":
                self.assertEqual(
                    login.get_local_mac("10.255.0.19", "10.0.0.2"), "001122334455")
                # 第二次应命中缓存，不再调用底层查询
                login._windows_mac_for_ip = lambda ip: "ffffffffffff"
                self.assertEqual(
                    login.get_local_mac("10.255.0.19", "10.0.0.2"), "001122334455")
        finally:
            login._windows_mac_for_ip = old_helper
            login._LOCAL_MAC_CACHE.clear()
            login._LOCAL_MAC_CACHE.update(old_cache)

    def test_unicom_pc_url_matches_captured_contract(self):
        """契约来自 2026-12-16 联通 PC 抓包；此处只保留非敏感字段。"""
        context = {
            "program_index": "TESTPROG",
            "page_index": "TESTPAGE",
            "enable_r3": 0,
            "local_ip": "10.0.92.214",
        }
        old_fetch = login.fetch_portal_context
        old_random = login._random_v
        old_mac = login.get_local_mac
        login.fetch_portal_context = lambda server, timeout=5: dict(context)
        login._random_v = lambda: "1117"
        login.get_local_mac = lambda server="", local_ip="": "001122334455"
        try:
            url = login.build_login_url(
                "u", "p", "student_unicom", "10.255.0.19")
        finally:
            login.fetch_portal_context = old_fetch
            login._random_v = old_random
            login.get_local_mac = old_mac

        parsed = urlparse(url)
        self.assertEqual(parsed.path, "/drcom/login")
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        data = dict(pairs)
        self.assertEqual(data["callback"], "dr1003")
        self.assertEqual(data["DDDDD"], "u@unicom")
        self.assertEqual(data["user_account"], "u@unicom")
        self.assertEqual(data["R1"], "0")
        self.assertEqual(data["R2"], "")
        self.assertEqual(data["R3"], "0")
        self.assertEqual(data["R6"], "0")
        self.assertEqual(data["R7"], "0")
        self.assertEqual(data["para"], "00")
        self.assertEqual(data["v6ip"], "")
        self.assertEqual(data["wlan_user_ip"], "10.0.92.214")
        self.assertEqual(data["wlan_user_mac"], "001122334455")
        self.assertEqual(data["jsVersion"], "4.5.1")
        self.assertEqual(data["terminal_type"], "1")
        self.assertEqual(data["user_agent"], login._PC_UA)
        self.assertEqual(data["enable_r3"], "0")
        self.assertEqual(data["mac_type"], "0")
        self.assertEqual(data["operate"], "portal_login")
        self.assertEqual(data["business_type"], "1")
        self.assertEqual(data["program_index"], "TESTPROG")
        self.assertEqual(data["page_index"], "TESTPAGE")
        self.assertEqual(data["v"], "1117")
        self.assertEqual([k for k, _ in pairs], [
            "callback", "DDDDD", "upass", "0MKKey", "R1", "R2", "R3",
            "R6", "para", "v6ip", "R7", "user_account", "user_password",
            "wlan_user_ip", "wlan_user_ipv6", "authex_enable",
            "wlan_user_mac", "wlan_ac_name", "jsVersion", "terminal_type",
            "lang", "user_agent", "enable_r3", "mac_type", "rcn", "operate",
            "business_type", "program_index", "page_index", "v", "lang",
        ])
        self.assertEqual([v for k, v in pairs if k == "lang"], ["zh-cn", "zh"])

    def test_unicom_pc_login_uses_desktop_ua_headers(self):
        seen_headers = []

        class RecordingSession:
            def get(self, url, **kwargs):
                seen_headers.append(kwargs.get("headers"))
                return FakeResponse('dr1003({"result":1,"msga":"ok"});')

        old_session = login._session
        old_preflight = login._preflight
        old_verify = login._verify_login
        login._session = RecordingSession()
        login._preflight = lambda server, headers=None: True
        login._verify_login = lambda server, data: {
            "success": True, "message": "登录成功 ✓", "raw": str(data)}
        try:
            result = login.send_login_request(
                "http://10.255.0.19/drcom/login?callback=dr1003"
                "&DDDDD=u%40unicom&terminal_type=1&mac_type=0",
                "10.255.0.19")
        finally:
            login._session = old_session
            login._preflight = old_preflight
            login._verify_login = old_verify
        self.assertTrue(result["success"])
        self.assertTrue(seen_headers)
        self.assertEqual(seen_headers[-1], {"User-Agent": login._PC_UA})
        self.assertNotIn("Mobile", seen_headers[-1]["User-Agent"])

    def test_check_portal_online_uses_readonly_chkstatus(self):
        old_session = login._session
        old_fetch = login.fetch_portal_context
        fake = FakeSession('dr1002({"result":1,"uid":"demo"})')
        login._session = fake
        login.fetch_portal_context = lambda server, timeout=5: {
            "program_index": "P", "page_index": "I"}
        try:
            result = login.check_portal_online("10.255.0.19")
        finally:
            login._session = old_session
            login.fetch_portal_context = old_fetch

        self.assertTrue(result["online"])
        self.assertTrue(result["campus"])
        self.assertEqual(result["uid"], "demo")
        self.assertEqual(fake.calls, 1)
        self.assertIn("/drcom/chkstatus", fake.urls[0])
        self.assertIn("program_index=P", fake.urls[0])
        self.assertIn("page_index=I", fake.urls[0])
        self.assertNotIn("DDDDD", fake.urls[0])

    def test_detect_campus_portal_uses_config_then_root_fallback(self):
        old_fetch = login.fetch_portal_context
        old_root = login.portal_reachable
        calls = []
        try:
            login.fetch_portal_context = lambda server, timeout=5: {"program_index": "P"}
            login.portal_reachable = lambda server, timeout=4: calls.append("root") or True
            self.assertTrue(login.detect_campus_portal("10.255.0.19"))
            self.assertEqual(calls, [])

            login.fetch_portal_context = lambda server, timeout=5: None
            login.portal_reachable = lambda server, timeout=4: calls.append("root") or True
            self.assertTrue(login.detect_campus_portal("10.255.0.19"))
            self.assertEqual(calls, ["root"])

            login.portal_reachable = lambda server, timeout=4: False
            self.assertFalse(login.detect_campus_portal("10.255.0.19"))
            self.assertFalse(login.detect_campus_portal(""))
        finally:
            login.fetch_portal_context = old_fetch
            login.portal_reachable = old_root

    def test_check_portal_online_requires_campus_portal_context(self):
        old_session = login._session
        old_fetch = login.fetch_portal_context
        fake = FakeSession('dr1002({"result":1,"uid":"demo"})')
        login._session = fake
        login.fetch_portal_context = lambda server, timeout=5: None
        try:
            result = login.check_portal_online("10.255.0.19")
        finally:
            login._session = old_session
            login.fetch_portal_context = old_fetch

        self.assertIsNone(result["online"])
        self.assertFalse(result["campus"])
        self.assertEqual(fake.calls, 0)

    def test_build_logout_url_uses_page_indices(self):
        context = {"program_index": "TESTPROG", "page_index": "TESTPAGE"}
        old_fetch = login.fetch_portal_context
        old_random = login._random_v
        login.fetch_portal_context = lambda server, timeout=5: dict(context)
        login._random_v = lambda: "4321"
        try:
            url = login.build_logout_url("10.255.0.19")
        finally:
            login.fetch_portal_context = old_fetch
            login._random_v = old_random
        parsed = urlparse(url)
        self.assertEqual(parsed.path, "/drcom/logout")
        data = dict(parse_qsl(parsed.query, keep_blank_values=True))
        self.assertEqual(data["callback"], "dr1003")
        self.assertEqual(data["program_index"], "TESTPROG")
        self.assertEqual(data["page_index"], "TESTPAGE")
        self.assertEqual(data["jsVersion"], "4.5.1")
        self.assertEqual(data["v"], "4321")
        self.assertEqual(data["lang"], "zh")

    def test_fetch_portal_context_parses_loadconfig(self):
        old_session = login._session
        old_get_ip = login.get_local_ip
        payload = (
            'dr1001({"code":1,"msg":"ok","data":{'
            '"program_index":"OStramTEST","page_index":"pageTEST",'
            '"login_method":0,"enable_r3":0,"en_md5":0,'
            '"un_bind_mac":1,"register_mode":1,"page_name":"测试页"}});'
        )
        session = FakeSession(text=payload)
        login._session = session
        login.get_local_ip = lambda server: "10.0.32.7"
        try:
            context = login.fetch_portal_context("10.255.0.19")
        finally:
            login._session = old_session
            login.get_local_ip = old_get_ip
        self.assertEqual(context["program_index"], "OStramTEST")
        self.assertEqual(context["page_index"], "pageTEST")
        self.assertEqual(context["local_ip"], "10.0.32.7")
        self.assertEqual(context["un_bind_mac"], 1)
        self.assertEqual(len(session.urls), 1)
        self.assertIn(":801/eportal/portal/page/loadConfig?", session.urls[0])
        self.assertIn("wlan_user_ip=MTAuMC4zMi43", session.urls[0])

    def test_logout_is_verified_by_real_internet(self):
        old_session = login._session
        old_preflight = login._preflight
        old_internet = login.internet_reachable
        old_sleep = login.time.sleep
        context = {"program_index": "P", "page_index": "Q"}
        login._session = FakeSession(text='dr1003({"result":1,"msg":"ok"});')
        login._preflight = lambda server: True
        login.time.sleep = lambda seconds: None
        try:
            login.internet_reachable = lambda timeout=4: True
            result = login.send_logout_request("10.255.0.19", context=context)
            self.assertFalse(result["success"])
            self.assertIn("仍可访问", result["message"])

            login.internet_reachable = lambda timeout=4: False
            result = login.send_logout_request("10.255.0.19", context=context)
            self.assertTrue(result["success"])
        finally:
            login._session = old_session
            login._preflight = old_preflight
            login.internet_reachable = old_internet
            login.time.sleep = old_sleep


class LoginVerifyTests(unittest.TestCase):
    def test_verify_login_does_not_send_second_login(self):
        old_sleep = login.time.sleep
        old_status = login.check_login_status
        login.time.sleep = lambda seconds: None
        login.check_login_status = lambda server: (_ for _ in ()).throw(
            AssertionError("status check must not send another login"))
        try:
            result = login._verify_login("10.255.0.19", {"result": 1, "uid": "x"})
        finally:
            login.time.sleep = old_sleep
            login.check_login_status = old_status
        self.assertTrue(result["success"])


class SilentRetryTests(unittest.TestCase):
    def setUp(self):
        self.old_attrs = {
            "portal": login.portal_reachable,
            "internet": login.internet_reachable,
            "status": login.check_login_status,
            "login": login.send_login_request,
            "url": login.build_login_url,
            "load_config": config.load_config,
            "log": app_main._log_silent,
            "sleep": time.sleep,
            "monotonic": time.monotonic,
        }
        self.logs = []
        self.clock = {"now": 0.0}
        self.calls = {"portal": 0, "internet": 0, "status": 0, "login": 0}
        self.reachable_seq = [True]
        self.internet_seq = [False]
        self.status = {"logged_in": False, "message": "未登录"}
        self.login_seq = [{"success": True, "message": "登录成功 ✓"}]
        self.retry_minutes = 1

        def fake_sleep(seconds):
            self.clock["now"] += max(0.0, seconds)

        def fake_monotonic():
            return self.clock["now"]

        def portal_reachable(server, timeout=4):
            i = self.calls["portal"]
            self.calls["portal"] += 1
            return self.reachable_seq[min(i, len(self.reachable_seq) - 1)]

        def internet_reachable(timeout=4):
            i = self.calls["internet"]
            self.calls["internet"] += 1
            return self.internet_seq[min(i, len(self.internet_seq) - 1)]

        def check_status(server):
            self.calls["status"] += 1
            return dict(self.status)

        def send_login(url, server, timeout=10):
            i = self.calls["login"]
            self.calls["login"] += 1
            return dict(self.login_seq[min(i, len(self.login_seq) - 1)])

        login.portal_reachable = portal_reachable
        login.internet_reachable = internet_reachable
        login.check_login_status = check_status
        login.send_login_request = send_login
        login.build_login_url = lambda u, p, i, s: "http://mock/mock-login"
        config.load_config = lambda: {
            "username": "testuser",
            "password": "testpass",
            "isp": "student_telecom",
            "server": "10.255.0.19",
            "silent_retry_minutes": self.retry_minutes,
        }
        app_main._log_silent = lambda msg: self.logs.append(msg)
        time.sleep = fake_sleep
        time.monotonic = fake_monotonic

    def tearDown(self):
        login.portal_reachable = self.old_attrs["portal"]
        login.internet_reachable = self.old_attrs["internet"]
        login.check_login_status = self.old_attrs["status"]
        login.send_login_request = self.old_attrs["login"]
        login.build_login_url = self.old_attrs["url"]
        config.load_config = self.old_attrs["load_config"]
        app_main._log_silent = self.old_attrs["log"]
        time.sleep = self.old_attrs["sleep"]
        time.monotonic = self.old_attrs["monotonic"]

    def test_already_online_is_idempotent(self):
        self.internet_seq = [True]
        app_main._run_silent()
        self.assertEqual(self.calls, {"portal": 1, "internet": 1, "status": 0, "login": 0})
        self.assertTrue(any("当前已在线且外网可用" in line for line in self.logs))

    def test_network_delay_then_login(self):
        self.reachable_seq = [False, False, True]
        self.internet_seq = [False, True]
        self.login_seq = [{"success": True, "message": "登录成功 ✓"}]
        app_main._run_silent()
        self.assertEqual(self.calls["portal"], 3)
        self.assertEqual(self.calls["internet"], 2)
        self.assertEqual(self.calls["status"], 1)
        self.assertEqual(self.calls["login"], 1)
        self.assertTrue(any(line.startswith("登录成功且外网可用") for line in self.logs))

    def test_status_check_that_authenticates_is_recognized(self):
        # 第一次外网不可用；状态查询发送的请求本身触发了认证，第二次外网探测恢复
        self.internet_seq = [False, True]
        self.status = {"logged_in": True, "message": "已登录"}
        self.login_seq = []
        app_main._run_silent()
        self.assertEqual(self.calls["internet"], 2)
        self.assertEqual(self.calls["status"], 1)
        self.assertEqual(self.calls["login"], 0)
        self.assertTrue(any("认证检查通过" in line for line in self.logs))

    def test_retryable_failure_then_success(self):
        self.internet_seq = [False, False, True]
        self.login_seq = [
            {"success": False, "message": "连接超时", "retryable": True},
            {"success": True, "message": "登录成功 ✓"},
        ]
        app_main._run_silent()
        self.assertEqual(self.calls["login"], 2)
        self.assertEqual(self.calls["internet"], 3)
        self.assertEqual(self.calls["status"], 2)
        self.assertTrue(any("第 1 次登录失败" in line for line in self.logs))

    def test_bad_password_stops_immediately(self):
        self.internet_seq = [False]
        self.login_seq = [
            {"success": False, "message": "账号或密码错误", "retryable": False, "raw_result": 0}
        ]
        app_main._run_silent()
        self.assertEqual(self.calls["login"], 1)
        self.assertEqual(self.calls["internet"], 1)
        self.assertTrue(any("停止自动重试" in line for line in self.logs))

    def test_gives_up_after_retry_window(self):
        self.reachable_seq = [False]
        app_main._run_silent()
        self.assertGreaterEqual(self.calls["portal"], 2)
        self.assertEqual(self.calls["internet"], 0)
        self.assertTrue(any("放弃" in line for line in self.logs))
        self.assertGreaterEqual(self.clock["now"], 60)

    def test_ghost_session_is_detected_and_hinted(self):
        self.internet_seq = [False]
        self.status = {"logged_in": True, "message": "已登录"}
        self.login_seq = [{"success": True, "message": "登录成功 ✓"}]
        app_main._run_silent()
        self.assertGreaterEqual(self.calls["internet"], 2)
        self.assertGreaterEqual(self.calls["login"], 1)
        self.assertTrue(any("疑似幽灵会话" in line for line in self.logs))
        self.assertTrue(any("强制重连" in line for line in self.logs))


class UpdateCheckTests(unittest.TestCase):
    class FakeJsonResponse:
        def __init__(self, status_code=200, payload=None):
            self.status_code = status_code
            self.payload = payload

        def json(self):
            return self.payload

    def _patch_get(self, response=None, exc=None):
        old_get = updater.requests.get
        calls = []

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            if exc is not None:
                raise exc
            return response

        updater.requests.get = fake_get
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        return calls

    def test_version_compare_is_numeric_not_string(self):
        self.assertEqual(updater.parse_version("v2.10.1"), (2, 10, 1))
        self.assertTrue(updater.is_newer_version("2.10.0", "2.9.9"))
        self.assertTrue(updater.is_newer_version("v2.2.1", "2.2.0"))
        self.assertFalse(updater.is_newer_version("v2.2.0", "2.2.0"))
        self.assertFalse(updater.is_newer_version("2.1.9", "2.2.0"))
        self.assertFalse(updater.is_newer_version("bad", "2.2.0"))

    def test_newer_release_detected_with_asset(self):
        payload = {
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/xsh2026/Auto_School_Login_AUST/releases/tag/v9.9.9",
            "body": "changelog",
            "published_at": "2026-12-16T00:00:00Z",
            "assets": [{
                "name": "AUST.exe",
                "browser_download_url": "https://github.com/xsh2026/Auto_School_Login_AUST/releases/download/v9.9.9/AUST.exe",
                "digest": "sha256:" + "a" * 64,
                "size": 123456,
            }],
        }
        calls = self._patch_get(self.FakeJsonResponse(200, payload))
        result = updater.check_latest_release("2.2.0")
        self.assertTrue(result["ok"])
        self.assertTrue(result["update_available"])
        self.assertEqual(result["tag"], "v9.9.9")
        self.assertEqual(result["latest"], "9.9.9")
        self.assertEqual(
            result["asset_url"],
            "https://github.com/xsh2026/Auto_School_Login_AUST/releases/download/v9.9.9/AUST.exe")
        self.assertFalse(result["tls_fallback"])
        self.assertEqual(result["asset_sha256"], "a" * 64)
        self.assertEqual(result["asset_size"], 123456)
        self.assertIn("releases/latest", calls[0][0])
        self.assertIn("AUST-School-Login-Updater/2.2.0",
                      calls[0][1]["headers"]["User-Agent"])
        self.assertGreater(calls[0][1]["timeout"], 0)

    def test_up_to_date_release(self):
        payload = {"tag_name": "v2.2.0", "assets": []}
        self._patch_get(self.FakeJsonResponse(200, payload))
        result = updater.check_latest_release("2.2.0")
        self.assertTrue(result["ok"])
        self.assertFalse(result["update_available"])
        self.assertEqual(result["asset_url"], "")

    def test_http_error_is_reported(self):
        self._patch_get(self.FakeJsonResponse(403, {"message": "rate limited"}))
        result = updater.check_latest_release("2.2.0")
        self.assertFalse(result["ok"])
        self.assertIn("403", result["error"])

    def test_network_error_is_reported(self):
        self._patch_get(exc=requests.ConnectionError("offline"))
        result = updater.check_latest_release("2.2.0", retry_delay=0)
        self.assertFalse(result["ok"])
        self.assertIn("网络请求失败", result["error"])

    def test_github_retries_502_then_succeeds(self):
        old_get = updater.requests.get
        calls = []
        payload = {"tag_name": "v9.9.9", "assets": []}

        def fake_get(url, **kwargs):
            calls.append(url)
            if len(calls) == 1:
                return self.FakeJsonResponse(502, {"message": "bad gateway"})
            return self.FakeJsonResponse(200, payload)

        updater.requests.get = fake_get
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        result = updater.check_latest_release("2.2.0", retry_delay=0)
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(calls), 2)

    def test_untrusted_release_urls_are_replaced(self):
        payload = {
            "tag_name": "v9.9.9",
            "html_url": "https://evil.example/release",
            "assets": [{
                "name": "AUST.exe",
                "browser_download_url": "https://evil.example/AUST.exe",
            }],
        }
        self._patch_get(self.FakeJsonResponse(200, payload))
        result = updater.check_latest_release("2.2.0")
        self.assertTrue(result["ok"])
        self.assertEqual(result["release_url"], updater.RELEASES_PAGE)
        self.assertEqual(result["asset_url"], "")

    def test_ssl_certificate_fallback(self):
        old_get = updater.requests.get
        calls = []
        payload = {"tag_name": "v9.9.9", "assets": []}

        def fake_get(url, **kwargs):
            calls.append(kwargs.get("verify"))
            if kwargs.get("verify") is True:
                raise requests.exceptions.SSLError("unable to verify leaf")
            return self.FakeJsonResponse(200, payload)

        updater.requests.get = fake_get
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        result = updater.check_latest_release("2.2.0")
        self.assertTrue(result["ok"])
        self.assertTrue(result["tls_fallback"])
        self.assertEqual(calls, [True, False])


class UpdateDownloadTests(unittest.TestCase):
    class FakeStreamResponse:
        def __init__(self, chunks, status_code=200):
            self.chunks = list(chunks)
            self.status_code = status_code
            self.headers = {"Content-Length": str(sum(len(c) for c in self.chunks))}
            self.closed = False

        def iter_content(self, chunk_size=65536):
            for chunk in self.chunks:
                yield chunk

        def close(self):
            self.closed = True

    def _patch_stream_get(self, response=None, exc_on_verify=None):
        old_get = updater.requests.get
        calls = []

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            if exc_on_verify is not None and kwargs.get("verify") is True:
                raise exc_on_verify
            return response

        updater.requests.get = fake_get
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        return calls

    def test_download_verifies_sha256_and_writes_file(self):
        content = b"new-exe-payload-" * 1000
        sha = hashlib.sha256(content).hexdigest()
        url = ("https://github.com/xsh2026/Auto_School_Login_AUST/"
               "releases/download/v9.9.9/AUST.exe")
        response = self.FakeStreamResponse([content[:5000], content[5000:]])
        calls = self._patch_stream_get(response)
        progress = []
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "AUST.exe.update.payload")
            result = updater.download_update_asset(
                url, dest, "sha256:" + sha,
                progress_cb=lambda done, total: progress.append((done, total)))
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["sha256"], sha)
            self.assertFalse(result["tls_fallback"])
            self.assertEqual(Path(dest).read_bytes(), content)
            self.assertFalse(os.path.exists(dest + ".part"))
        self.assertEqual(progress, [(5000, len(content)), (len(content), len(content))])
        self.assertTrue(response.closed)
        self.assertEqual(calls[0][1]["stream"], True)
        self.assertEqual(calls[0][1]["verify"], True)

    def test_download_checksum_mismatch_leaves_no_file(self):
        content = b"tampered"
        url = ("https://github.com/xsh2026/Auto_School_Login_AUST/"
               "releases/download/v9.9.9/AUST.exe")
        self._patch_stream_get(self.FakeStreamResponse([content]))
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "AUST.exe.update.payload")
            result = updater.download_update_asset(url, dest, "0" * 64)
            self.assertFalse(result["ok"])
            self.assertIn("SHA256", result["error"])
            self.assertFalse(os.path.exists(dest))
            self.assertFalse(os.path.exists(dest + ".part"))

    def test_download_rejects_untrusted_url_and_missing_digest(self):
        old_get = updater.requests.get
        calls = []
        updater.requests.get = lambda *a, **k: calls.append((a, k))
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        result = updater.download_update_asset(
            "https://evil.example/AUST.exe", "x.exe", "a" * 64)
        self.assertFalse(result["ok"])
        self.assertEqual(calls, [])
        result = updater.download_update_asset(
            "https://github.com/xsh2026/Auto_School_Login_AUST/releases/download/v1/AUST.exe",
            "x.exe", "")
        self.assertFalse(result["ok"])
        self.assertIn("SHA256", result["error"])
        self.assertEqual(calls, [])

    def test_download_ssl_fallback_still_checks_hash(self):
        content = b"payload-through-proxy"
        sha = hashlib.sha256(content).hexdigest()
        url = ("https://github.com/xsh2026/Auto_School_Login_AUST/"
               "releases/download/v9.9.9/AUST.exe")
        calls = self._patch_stream_get(
            self.FakeStreamResponse([content]),
            exc_on_verify=requests.exceptions.SSLError("unable to verify"))
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "AUST.exe.update.payload")
            result = updater.download_update_asset(url, dest, sha)
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["tls_fallback"])
        self.assertEqual([c[1].get("verify") for c in calls], [True, False])

    def test_download_allows_configured_mirror_prefix(self):
        content = b"mirror-payload"
        sha = hashlib.sha256(content).hexdigest()
        url = "https://www.xushuhe.com/aust/releases/v9.9.9/AUST.exe"
        self._patch_stream_get(self.FakeStreamResponse([content]))
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "AUST.exe.update.payload")
            result = updater.download_update_asset(
                url, dest, sha, allowed_prefixes=["https://www.xushuhe.com/aust/"])
            self.assertTrue(result["ok"], result)
            self.assertEqual(Path(dest).read_bytes(), content)

    def test_download_rejects_mirror_when_prefix_not_allowed(self):
        old_get = updater.requests.get
        calls = []
        updater.requests.get = lambda *a, **k: calls.append((a, k))
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        result = updater.download_update_asset(
            "https://www.xushuhe.com/aust/releases/v9.9.9/AUST.exe",
            "x.exe", "a" * 64,
            allowed_prefixes=["https://github.com/xsh2026/Auto_School_Login_AUST/releases/download/"])
        self.assertFalse(result["ok"])
        self.assertIn("允许范围", result["error"])
        self.assertEqual(calls, [])

    def test_download_resumes_after_incomplete_read(self):
        content = b"resume-payload-" * 2000
        sha = hashlib.sha256(content).hexdigest()
        url = ("https://github.com/xsh2026/Auto_School_Login_AUST/"
               "releases/download/v9.9.9/AUST.exe")
        cut = len(content) // 2
        calls = []

        class FirstResponse:
            status_code = 200
            headers = {"Content-Length": str(len(content))}

            def iter_content(self, chunk_size=65536):
                yield content[:cut]
                raise requests.exceptions.ChunkedEncodingError(
                    "('Connection broken: IncompleteRead(%d bytes read, "
                    "%d more expected)', IncompleteRead(...))" % (
                        cut, len(content) - cut))

            def close(self):
                pass

        class ResumeResponse:
            status_code = 206
            headers = {
                "Content-Length": str(len(content) - cut),
                "Content-Range": f"bytes {cut}-{len(content) - 1}/{len(content)}",
            }

            def iter_content(self, chunk_size=65536):
                yield content[cut:]

            def close(self):
                pass

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            return FirstResponse() if len(calls) == 1 else ResumeResponse()

        old_get = updater.requests.get
        updater.requests.get = fake_get
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "AUST.exe.update.payload")
            result = updater.download_update_asset(
                url, dest, sha, max_attempts=3, retry_delay=0)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["attempts"], 2)
            self.assertEqual(Path(dest).read_bytes(), content)
            self.assertFalse(os.path.exists(dest + ".part"))
        self.assertEqual(calls[0][1]["headers"].get("Range"), None)
        self.assertEqual(
            calls[1][1]["headers"].get("Range"), f"bytes={cut}-")

    def test_download_retries_with_full_restart_when_range_ignored(self):
        content = b"restart-payload-" * 1500
        sha = hashlib.sha256(content).hexdigest()
        url = ("https://github.com/xsh2026/Auto_School_Login_AUST/"
               "releases/download/v9.9.9/AUST.exe")
        calls = []

        class BrokenResponse:
            status_code = 200
            headers = {"Content-Length": str(len(content))}

            def iter_content(self, chunk_size=65536):
                yield content[:3000]
                raise requests.exceptions.ConnectionError(
                    "Connection aborted: IncompleteRead(3000 bytes read)")

            def close(self):
                pass

        def fake_get(url, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return BrokenResponse()
            return self.FakeStreamResponse([content])

        old_get = updater.requests.get
        updater.requests.get = fake_get
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "AUST.exe.update.payload")
            result = updater.download_update_asset(
                url, dest, sha, max_attempts=2, retry_delay=0)
            self.assertTrue(result["ok"], result)
            self.assertEqual(Path(dest).read_bytes(), content)
            self.assertFalse(os.path.exists(dest + ".part"))
        self.assertEqual(calls[1]["headers"].get("Range"), "bytes=3000-")

    def test_download_incomplete_after_retries_is_friendly(self):
        content = b"broken-payload" * 1000
        sha = hashlib.sha256(content).hexdigest()
        url = ("https://github.com/xsh2026/Auto_School_Login_AUST/"
               "releases/download/v9.9.9/AUST.exe")
        calls = []

        class BrokenResponse:
            status_code = 200
            headers = {"Content-Length": str(len(content))}

            def iter_content(self, chunk_size=65536):
                yield content[:100]
                raise requests.exceptions.ChunkedEncodingError(
                    "('Connection broken: IncompleteRead(100 bytes read, "
                    "1000 more expected)', IncompleteRead(...))")

            def close(self):
                pass

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            return BrokenResponse()

        old_get = updater.requests.get
        updater.requests.get = fake_get
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "AUST.exe.update.payload")
            result = updater.download_update_asset(
                url, dest, sha, max_attempts=3, retry_delay=0)
            self.assertFalse(result["ok"])
            self.assertIn("下载中断", result["error"])
            self.assertNotIn("IncompleteRead", result["error"])
            self.assertFalse(os.path.exists(dest))
            self.assertFalse(os.path.exists(dest + ".part"))
        self.assertEqual(len(calls), 3)
        self.assertEqual(
            calls[1][1]["headers"].get("Range"), "bytes=100-")

    def test_download_aborts_on_very_slow_speed(self):
        url = ("https://github.com/xsh2026/Auto_School_Login_AUST/"
               "releases/download/v9.9.9/AUST.exe")
        self._patch_stream_get(self.FakeStreamResponse([b"x" * 1000]))
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "AUST.exe.update.payload")
            result = updater.download_update_asset(
                url, dest, "0" * 64,
                min_speed_bps=10 ** 9, speed_grace_seconds=0)
            self.assertFalse(result["ok"])
            self.assertIn("速度过慢", result["error"])
            self.assertFalse(os.path.exists(dest + ".part"))


class UpdateFeedTests(unittest.TestCase):
    class FakeJsonResponse:
        def __init__(self, status_code=200, payload=None):
            self.status_code = status_code
            self.payload = payload

        def json(self):
            return self.payload

    def _feed_payload(self):
        return {
            "schema": 1,
            "version": "9.9.9",
            "tag": "v9.9.9",
            "notes": "mirror notes",
            "asset_url": "https://www.xushuhe.com/aust/releases/v9.9.9/AUST.exe",
            "asset_sha256": "b" * 64,
            "asset_size": 123456,
            "release_url": "https://www.xushuhe.com/aust/releases/v9.9.9/",
            "published_at": "2026-12-16T00:00:00Z",
        }

    def test_feed_detects_new_version_with_same_origin_asset(self):
        old_get = updater.requests.get
        calls = []

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            return self.FakeJsonResponse(200, self._feed_payload())

        updater.requests.get = fake_get
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        result = updater.check_update_feed(
            "https://www.xushuhe.com/aust/latest.json", "2.4.0")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["source"], "mirror")
        self.assertTrue(result["update_available"])
        self.assertEqual(result["latest"], "9.9.9")
        self.assertEqual(result["asset_sha256"], "b" * 64)
        self.assertEqual(
            result["allowed_asset_prefix"],
            "https://www.xushuhe.com/aust/")
        self.assertEqual(calls[0][0],
                         "https://www.xushuhe.com/aust/latest.json")
        self.assertEqual(calls[0][1]["headers"]["Cache-Control"], "no-cache")

    def test_feed_rejects_cross_origin_asset_and_plain_http(self):
        payload = self._feed_payload()
        payload["asset_url"] = "https://evil.example/aust/releases/AUST.exe"
        old_get = updater.requests.get
        updater.requests.get = lambda *a, **k: self.FakeJsonResponse(200, payload)
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        result = updater.check_update_feed(
            "https://www.xushuhe.com/aust/latest.json", "2.4.0")
        self.assertFalse(result["ok"])
        self.assertIn("同源", result["error"])

        calls = []
        updater.requests.get = lambda *a, **k: calls.append((a, k))
        result = updater.check_update_feed(
            "http://www.xushuhe.com/aust/latest.json", "2.4.0")
        self.assertFalse(result["ok"])
        self.assertIn("HTTPS", result["error"])
        self.assertEqual(calls, [])

    def test_feed_failure_falls_back_to_github(self):
        old_feed = updater.check_update_feed
        old_github = updater.check_latest_release
        calls = []
        updater.check_update_feed = lambda *a, **k: (
            calls.append("feed") or {"ok": False, "error": "feed down"})
        updater.check_latest_release = lambda *a, **k: (
            calls.append("github") or {
                "ok": True, "tag": "v9.9.9", "latest": "9.9.9",
                "update_available": True, "source": "github",
                "feed_error": "",
            })
        self.addCleanup(
            lambda: setattr(updater, "check_update_feed", old_feed))
        self.addCleanup(
            lambda: setattr(updater, "check_latest_release", old_github))
        result = updater.check_for_update(
            "2.4.0", "https://www.xushuhe.com/aust/latest.json")
        self.assertTrue(result["ok"])
        self.assertEqual(result["source"], "github-fallback")
        self.assertIn("feed down", result["feed_error"])
        self.assertEqual(calls, ["feed", "github"])

    def test_both_sources_failure_reports_both(self):
        old_feed = updater.check_update_feed
        old_github = updater.check_latest_release
        updater.check_update_feed = lambda *a, **k: {
            "ok": False, "error": "mirror timeout"}
        updater.check_latest_release = lambda *a, **k: {
            "ok": False, "error": "GitHub 返回 HTTP 502"}
        self.addCleanup(
            lambda: setattr(updater, "check_update_feed", old_feed))
        self.addCleanup(
            lambda: setattr(updater, "check_latest_release", old_github))
        result = updater.check_for_update(
            "2.4.0", "https://www.xushuhe.com/aust/latest.json")
        self.assertFalse(result["ok"])
        self.assertIn("阿里云更新源不可用", result["error"])
        self.assertIn("mirror timeout", result["error"])
        self.assertIn("GitHub 兜底也失败", result["error"])
        self.assertIn("502", result["error"])

    def test_feed_retries_transient_tls_error_then_succeeds(self):
        old_get = updater.requests.get
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            if len(calls) == 1:
                raise requests.exceptions.SSLError(
                    "certificate verify failed: EE certificate key too weak")
            return self.FakeJsonResponse(200, self._feed_payload())

        updater.requests.get = fake_get
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        result = updater.check_update_feed(
            "https://www.xushuhe.com/aust/latest.json", "2.4.0",
            retry_delay=0)
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(calls), 2)

    def test_feed_tls_error_message_is_concise(self):
        old_get = updater.requests.get
        updater.requests.get = lambda *a, **k: (_ for _ in ()).throw(
            requests.exceptions.SSLError(
                "certificate verify failed: EE certificate key too weak "
                "(SSL: CERTIFICATE_VERIFY_FAILED)"))
        self.addCleanup(lambda: setattr(updater.requests, "get", old_get))
        result = updater.check_update_feed(
            "https://www.xushuhe.com/aust/latest.json", "2.4.0",
            retries=0, retry_delay=0)
        self.assertFalse(result["ok"])
        self.assertIn("证书校验失败", result["error"])
        self.assertIn("证书密钥强度不足", result["error"])
        self.assertLess(len(result["error"]), 180)

    def test_feed_success_does_not_call_github(self):
        old_feed = updater.check_update_feed
        old_github = updater.check_latest_release
        calls = []
        updater.check_update_feed = lambda *a, **k: (
            calls.append("feed") or {"ok": True, "source": "mirror"})
        updater.check_latest_release = lambda *a, **k: (
            calls.append("github") or {"ok": False})
        self.addCleanup(
            lambda: setattr(updater, "check_update_feed", old_feed))
        self.addCleanup(
            lambda: setattr(updater, "check_latest_release", old_github))
        result = updater.check_for_update(
            "2.4.0", "https://www.xushuhe.com/aust/latest.json")
        self.assertTrue(result["ok"])
        self.assertEqual(calls, ["feed"])


class SelfUpdateTests(unittest.TestCase):
    class FakeProc:
        def __init__(self, exit_code=None):
            self.exit_code = exit_code

        def poll(self):
            return self.exit_code

    def _prepare(self, tmp):
        target = os.path.join(tmp, "AUST.exe")
        payload = os.path.join(tmp, "AUST.exe.update.payload")
        helper = os.path.join(tmp, "AUST.exe.update.helper.exe")
        Path(target).write_bytes(b"OLD-VERSION")
        Path(payload).write_bytes(b"NEW-VERSION")
        Path(helper).write_bytes(b"HELPER")
        sha = hashlib.sha256(b"NEW-VERSION").hexdigest()
        return target, payload, helper, sha

    def test_replace_success_backs_up_and_cleans_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, payload, helper, sha = self._prepare(tmp)
            calls = []

            def launcher(path, cwd):
                calls.append((path, cwd))
                return self.FakeProc(None)

            result = self_update.apply_update_files(
                target, payload, sha, launcher=launcher, settle_seconds=0.05)
            self.assertTrue(result["ok"], result)
            self.assertEqual(Path(target).read_bytes(), b"NEW-VERSION")
            self.assertEqual(Path(result["backup"]).read_bytes(), b"OLD-VERSION")
            self.assertFalse(os.path.exists(payload))
            self.assertEqual(calls, [(target, tmp)])
            self.assertTrue(os.path.exists(target + ".update.log"))

    def test_checksum_mismatch_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, payload, helper, sha = self._prepare(tmp)
            calls = []
            result = self_update.apply_update_files(
                target, payload, "0" * 64,
                launcher=lambda path, cwd: calls.append(path),
                settle_seconds=0)
            self.assertFalse(result["ok"])
            self.assertIn("校验失败", result["error"])
            self.assertEqual(Path(target).read_bytes(), b"OLD-VERSION")
            self.assertFalse(os.path.exists(target + ".bak"))
            self.assertEqual(calls, [])

    def test_launch_failure_rolls_back_and_relaunches_old(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, payload, helper, sha = self._prepare(tmp)
            calls = []

            def launcher(path, cwd):
                calls.append(path)
                if len(calls) == 1:
                    raise OSError("cannot start new version")
                return self.FakeProc(None)

            result = self_update.apply_update_files(
                target, payload, sha, launcher=launcher, settle_seconds=0.05)
            self.assertFalse(result["ok"])
            self.assertTrue(result["rolled_back"])
            self.assertEqual(Path(target).read_bytes(), b"OLD-VERSION")
            self.assertFalse(os.path.exists(target + ".bak"))
            self.assertEqual(calls, [target, target])

    def test_quick_exit_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, payload, helper, sha = self._prepare(tmp)
            calls = []

            def launcher(path, cwd):
                calls.append(path)
                return self.FakeProc(1 if len(calls) == 1 else None)

            result = self_update.apply_update_files(
                target, payload, sha, launcher=launcher, settle_seconds=0.1)
            self.assertFalse(result["ok"])
            self.assertTrue(result["rolled_back"])
            self.assertIn("立即退出", result["error"])
            self.assertEqual(Path(target).read_bytes(), b"OLD-VERSION")
            self.assertEqual(len(calls), 2)

    def test_backup_permission_denied_falls_back_and_updates(self):
        """桌面等目录禁止写 .bak 时改存 LocalAppData，不阻塞更新。"""
        with tempfile.TemporaryDirectory() as tmp:
            target, payload, helper, sha = self._prepare(tmp)
            blocker = Path(tmp) / "blocked"
            blocker.write_bytes(b"not-a-directory")
            blocked_backup = os.path.join(str(blocker), "AUST.exe.bak")
            fallback = os.path.join(tmp, "fallback", "AUST.exe.bak")
            calls = []
            result = self_update.apply_update_files(
                target, payload, sha,
                backup_path=blocked_backup,
                fallback_backup_path=fallback,
                launcher=lambda path, cwd: (
                    calls.append(path) or self.FakeProc(None)),
                settle_seconds=0.05)
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["backup_ok"])
            self.assertEqual(os.path.abspath(result["backup"]),
                             os.path.abspath(fallback))
            self.assertEqual(Path(fallback).read_bytes(), b"OLD-VERSION")
            self.assertEqual(Path(target).read_bytes(), b"NEW-VERSION")
            self.assertFalse(os.path.exists(payload))
            self.assertEqual(calls, [target])

    def test_backup_failure_does_not_block_update(self):
        """同目录和备用位置都写不了时继续更新（无自动回滚），绝不卡在备份。"""
        with tempfile.TemporaryDirectory() as tmp:
            target, payload, helper, sha = self._prepare(tmp)
            blocker = Path(tmp) / "blocked"
            blocker.write_bytes(b"not-a-directory")
            blocked_backup = os.path.join(str(blocker), "AUST.exe.bak")
            blocked_fallback = os.path.join(
                str(blocker), "fallback", "AUST.exe.bak")
            calls = []
            result = self_update.apply_update_files(
                target, payload, sha,
                backup_path=blocked_backup,
                fallback_backup_path=blocked_fallback,
                launcher=lambda path, cwd: (
                    calls.append(path) or self.FakeProc(None)),
                settle_seconds=0.05)
            self.assertTrue(result["ok"], result)
            self.assertFalse(result["backup_ok"])
            self.assertTrue(result["backup_error"])
            self.assertEqual(Path(target).read_bytes(), b"NEW-VERSION")
            self.assertFalse(os.path.exists(payload))
            self.assertEqual(calls, [target])

    def test_helper_validates_paths_and_waits_for_old_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, payload, helper, sha = self._prepare(tmp)
            other_dir = os.path.join(tmp, "other")
            os.makedirs(other_dir)
            other_helper = os.path.join(other_dir, "helper.exe")
            Path(other_helper).write_bytes(b"HELPER")
            error = self_update.validate_helper_request(
                other_helper, 123, target, payload, sha)
            self.assertIn("同一目录", error)
            error = self_update.validate_helper_request(
                helper, 123, target, payload, "bad")
            self.assertIn("SHA256", error)

            old_wait = self_update.wait_for_process_exit
            self_update.wait_for_process_exit = lambda pid, timeout=90: True
            self.addCleanup(
                lambda: setattr(self_update, "wait_for_process_exit", old_wait))
            result = self_update.run_update_helper(
                helper, 123, target, payload, sha, settle_seconds=0.05,
                launcher=lambda path, cwd: self.FakeProc(None))
            self.assertTrue(result["ok"], result)
            self.assertEqual(Path(target).read_bytes(), b"NEW-VERSION")
            self.assertEqual(Path(target + ".bak").read_bytes(), b"OLD-VERSION")

    def test_helper_timeout_does_not_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, payload, helper, sha = self._prepare(tmp)
            old_wait = self_update.wait_for_process_exit
            self_update.wait_for_process_exit = lambda pid, timeout=90: False
            self.addCleanup(
                lambda: setattr(self_update, "wait_for_process_exit", old_wait))
            result = self_update.run_update_helper(
                helper, 123, target, payload, sha, settle_seconds=0,
                launcher=lambda path, cwd: self.FakeProc(None))
            self.assertFalse(result["ok"])
            self.assertIn("超时", result["error"])
            self.assertEqual(Path(target).read_bytes(), b"OLD-VERSION")

    def test_cleanup_removes_leftovers_but_keeps_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "AUST.exe")
            paths = self_update.update_paths(target)
            for path in [target, paths["helper"], paths["payload"],
                         paths["log"], paths["backup"]]:
                Path(path).write_bytes(b"x")
            self.assertTrue(self_update.cleanup_update_leftovers(
                target, attempts=1, interval=0.05))
            self.assertTrue(os.path.exists(target))
            self.assertTrue(os.path.exists(paths["backup"]))
            self.assertFalse(os.path.exists(paths["helper"]))
            self.assertFalse(os.path.exists(paths["payload"]))
            self.assertFalse(os.path.exists(paths["log"]))


class InstanceMarkerTests(unittest.TestCase):
    def test_instance_marker_roundtrip_and_cleanup(self):
        old_dir = app_main._INSTANCE_MARKER_DIR
        old_file = app_main._INSTANCE_MARKER_FILE
        with tempfile.TemporaryDirectory() as tmp:
            app_main._INSTANCE_MARKER_DIR = tmp
            app_main._INSTANCE_MARKER_FILE = os.path.join(tmp, "instance.json")
            self.addCleanup(
                lambda: setattr(app_main, "_INSTANCE_MARKER_DIR", old_dir))
            self.addCleanup(
                lambda: setattr(app_main, "_INSTANCE_MARKER_FILE", old_file))
            app_main._write_instance_marker()
            marker = app_main._read_instance_marker()
            self.assertIsInstance(marker, dict)
            self.assertEqual(marker["version"], version.APP_VERSION)
            self.assertEqual(marker["pid"], os.getpid())
            app_main._remove_instance_marker()
            self.assertIsNone(app_main._read_instance_marker())


class ConfigTests(unittest.TestCase):
    def test_defaults_clamp_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            old_get_path = config.get_config_path
            config.get_config_path = lambda: path
            try:
                cfg = config.load_config()
                self.assertEqual(cfg["silent_retry_minutes"], 60)
                self.assertFalse(cfg["auto_start_silent"])
                self.assertFalse(cfg["background_monitor"])
                self.assertFalse(cfg["monitor_schedule_enabled"])
                self.assertEqual(cfg["monitor_start_time"], "08:00")
                self.assertEqual(cfg["monitor_end_time"], "22:00")
                self.assertTrue(cfg["monitor_manual_logout_guard"])
                self.assertFalse(cfg["minimize_on_close"])
                self.assertEqual(cfg["monitor_interval_seconds"], 30)
                self.assertTrue(cfg["auto_check_updates"])
                self.assertEqual(cfg["last_update_check"], 0)
                self.assertEqual(cfg["skipped_update_version"], "")
                self.assertEqual(
                    cfg["update_feed_url"],
                    "https://www.xushuhe.com/aust/latest.json")

                with open(path, "w", encoding="utf-8") as handle:
                    json.dump({
                        "username": "u",
                        "password": "p",
                        "silent_retry_minutes": 999,
                        "auto_start_silent": True,
                        "background_monitor": True,
                        "monitor_schedule_enabled": True,
                        "monitor_start_time": "7:05",
                        "monitor_end_time": "25:99",
                        "monitor_manual_logout_guard": False,
                        "minimize_on_close": True,
                        "monitor_interval_seconds": 9999,
                        "auto_check_updates": False,
                        "last_update_check": 1700000000,
                        "skipped_update_version": "v2.9.0",
                        "update_feed_url": "https://example.com/aust/latest.json",
                    }, handle)
                cfg = config.load_config()
                self.assertEqual(cfg["silent_retry_minutes"], 180)
                self.assertTrue(cfg["auto_start_silent"])
                self.assertTrue(cfg["background_monitor"])
                self.assertTrue(cfg["monitor_schedule_enabled"])
                self.assertEqual(cfg["monitor_start_time"], "07:05")
                self.assertEqual(cfg["monitor_end_time"], "22:00")
                self.assertFalse(cfg["monitor_manual_logout_guard"])
                self.assertTrue(cfg["minimize_on_close"])
                self.assertEqual(cfg["monitor_interval_seconds"], 3600)
                self.assertFalse(cfg["auto_check_updates"])
                self.assertEqual(cfg["last_update_check"], 1700000000)
                self.assertEqual(cfg["skipped_update_version"], "v2.9.0")
                self.assertEqual(
                    cfg["update_feed_url"],
                    "https://example.com/aust/latest.json")
                self.assertEqual(cfg["server"], "10.255.0.19")

                self.assertTrue(config.save_config(cfg))
                with open(path, "r", encoding="utf-8") as handle:
                    saved = json.load(handle)
                self.assertEqual(saved["silent_retry_minutes"], 180)
            finally:
                config.get_config_path = old_get_path

    def test_silent_log_rotation_uses_backup(self):
        old_base = app_main.BASE_DIR
        old_max = app_main._LOG_MAX_BYTES
        with tempfile.TemporaryDirectory() as tmp:
            app_main.BASE_DIR = tmp
            app_main._LOG_MAX_BYTES = 120
            try:
                for i in range(5):
                    app_main._log_silent("x" * 80 + f" #{i}")
            finally:
                app_main.BASE_DIR = old_base
                app_main._LOG_MAX_BYTES = old_max
            files = sorted(os.listdir(tmp))
            self.assertIn("silent_error.log", files)
            self.assertIn("silent_error.log.1", files)


class MainEntryTests(unittest.TestCase):
    def _run_main_with_config(self, argv, monitor):
        old_argv = sys.argv
        old_run_gui = app_main._run_gui
        old_run_silent = app_main._run_silent
        old_load = config.load_config
        calls = []
        config.load_config = lambda: {"background_monitor": monitor}
        app_main._run_gui = lambda start_minimized=False: calls.append(
            ("gui", start_minimized))
        app_main._run_silent = lambda: calls.append(("silent", None))
        sys.argv = argv
        try:
            app_main.main()
        finally:
            sys.argv = old_argv
            app_main._run_gui = old_run_gui
            app_main._run_silent = old_run_silent
            config.load_config = old_load
        return calls

    def test_silent_entry_keeps_headless_when_monitor_off(self):
        self.assertEqual(
            self._run_main_with_config(["main.py", "--silent"], False),
            [("silent", None)])

    def test_silent_entry_starts_minimized_gui_when_monitor_on(self):
        self.assertEqual(
            self._run_main_with_config(["main.py", "--silent"], True),
            [("gui", True)])

    def test_normal_entry_starts_gui(self):
        self.assertEqual(
            self._run_main_with_config(["main.py"], False),
            [("gui", False)])


class UpdateScheduleGuardTests(unittest.TestCase):
    def test_future_last_update_check_is_reset(self):
        now = 1_800_000_000
        self.assertEqual(
            updater.sanitize_last_update_check(9_999_999_999, now=now), 0)
        self.assertEqual(
            updater.sanitize_last_update_check(now - 100, now=now), now - 100)
        self.assertEqual(
            updater.sanitize_last_update_check(now + 30, now=now), now + 30)
        self.assertEqual(updater.sanitize_last_update_check("bad"), 0)

    def test_update_delay_is_clamped_and_never_overflows(self):
        now = 1_800_000_000
        interval = updater.UPDATE_CHECK_INTERVAL_SECONDS
        self.assertEqual(
            updater.update_check_delay_ms(0, now=now), 5000)
        self.assertEqual(
            updater.update_check_delay_ms(now, now=now), interval * 1000)
        self.assertEqual(
            updater.update_check_delay_ms(9_999_999_999, now=now), 5000)
        self.assertEqual(
            updater.update_check_delay_ms(
                now - interval + 10, now=now), 10000)
        self.assertEqual(
            updater.update_check_delay_ms(now + 100, now=now),
            interval * 1000)


if __name__ == "__main__":
    unittest.main(verbosity=2)

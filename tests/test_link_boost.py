"""离线测试：联机增强的延迟解析、连接分类与可恢复优化状态机。"""

import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "src"))

from core import link_boost as lb  # noqa: E402


def make_snapshot(interface, description, status="Up", gateway="10.0.0.1",
                  vpn=None, proxy=None):
    return {
        "adapters": [{
            "name": interface, "description": description,
            "status": status, "link_speed": "1 Gbps",
        }],
        "ipv4": [{
            "interface": interface, "address": "10.0.61.141",
            "prefix": 15, "state": "4",
        }],
        "routes": [{
            "interface": interface, "next_hop": gateway,
            "route_metric": 0, "interface_metric": 25,
        }],
        "dns": [],
        "proxy": proxy or {"enabled": False, "server": "", "auto_config": ""},
        "vpn_hints": vpn or [],
        "errors": [],
    }


class LinkBoostParsingTests(unittest.TestCase):
    def test_parse_ping_output_chinese_and_english(self):
        zh = ("来自 223.5.5.5 的回复: 字节=32 时间=14ms TTL=115\n"
              "来自 223.5.5.5 的回复: 字节=32 时间=13ms TTL=115\n"
              "来自 223.5.5.5 的回复: 字节=32 时间<1ms TTL=115\n"
              "数据包: 已发送 = 3，已接收 = 3，丢失 = 0 (0% 丢失)")
        times, loss = lb._parse_ping_output(zh)
        self.assertEqual(times, [14, 13, 1])
        self.assertEqual(loss, 0)
        en = ("Reply from 223.5.5.5: bytes=32 time=12ms TTL=115\n"
              "Reply from 223.5.5.5: bytes=32 time=11ms TTL=115\n"
              "Reply from 223.5.5.5: bytes=32 time=11ms TTL=115\n"
              "Packets: Sent = 3, Received = 3, Lost = 0 (0% loss)")
        self.assertEqual(lb._parse_ping_output(en), ([12, 11, 11], 0))
        self.assertEqual(lb._parse_ping_output("Request timed out."), ([], 100))
        self.assertEqual(lb._jitter([10, 12, 11]), 1.5)
        self.assertEqual(lb._jitter([20]), 0.0)

    def test_classify_link_types(self):
        wired = lb.classify_link(make_snapshot(
            "以太网 2", "Realtek USB GbE Family Controller"))
        self.assertEqual(wired["kind"], "wired")
        self.assertEqual(wired["gateway"], "10.0.0.1")
        wifi = lb.classify_link(make_snapshot(
            "WLAN", "Qualcomm FastConnect 7800 Wi-Fi 7", vpn=[]))
        self.assertEqual(wifi["kind"], "wifi")
        vpn = lb.classify_link(make_snapshot(
            "Radmin VPN", "Famatech Radmin VPN Ethernet Adapter",
            vpn=["Radmin VPN"]))
        self.assertEqual(vpn["kind"], "vpn")
        self.assertEqual(vpn["vpn_hints"], ["Radmin VPN"])

    def test_measure_latency_uses_best_public_and_gateway(self):
        def fake_ping(target, count=3, timeout_ms=1000):
            table = {
                "223.5.5.5": (30.0, 2.0, 0),
                "119.29.29.29": (12.0, 1.0, 0),
                "10.0.0.1": (2.0, 0.5, 0),
            }
            avg, jitter, loss = table[target]
            return {"target": target, "mode": "icmp", "ok": True,
                    "loss_pct": loss, "avg_ms": avg, "min_ms": avg,
                    "max_ms": avg, "jitter_ms": jitter, "samples": [int(avg)]}

        with mock.patch.object(lb, "_ping_target", side_effect=fake_ping):
            result = lb.measure_latency("10.0.0.1")
        self.assertTrue(result["ok"])
        self.assertEqual(result["mode"], "icmp")
        self.assertEqual(result["latency_ms"], 12.0)
        self.assertEqual(result["target"], "119.29.29.29")
        self.assertEqual(result["gateway"]["avg_ms"], 2.0)

    def test_measure_latency_falls_back_to_tcp(self):
        def fail_ping(target, count=3, timeout_ms=1000):
            return {"target": target, "mode": "icmp", "ok": False,
                    "loss_pct": 100, "avg_ms": None, "min_ms": None,
                    "max_ms": None, "jitter_ms": 0.0, "samples": []}

        def fake_tcp(host, port, count=3, timeout=1.0):
            return {"target": f"{host}:{port}", "mode": "tcp", "ok": True,
                    "loss_pct": 0, "avg_ms": 25.0, "min_ms": 24.0,
                    "max_ms": 26.0, "jitter_ms": 1.0, "samples": [25]}

        with mock.patch.object(lb, "_ping_target", side_effect=fail_ping), \
                mock.patch.object(lb, "_tcp_target", side_effect=fake_tcp):
            result = lb.measure_latency("")
        self.assertTrue(result["ok"])
        self.assertEqual(result["mode"], "tcp")
        self.assertEqual(result["latency_ms"], 25.0)


class LinkBoostStateTests(unittest.TestCase):
    def setUp(self):
        lb._BOOST_STATE.clear()

    def tearDown(self):
        lb._BOOST_STATE.clear()

    def test_enable_and_disable_restore_everything(self):
        scheme = {"value": "381b4222-f694-41f0-9685-ff5bb260df2e"}
        wireless = {"value": (0, 2)}
        registry = {
            (r"System\GameConfigStore", "GameDVR_Enabled"): (True, 0, 4),
        }

        def fake_get_reg(path, name):
            return registry.get((path, name), (False, None, None))

        def fake_set_reg(path, name, value, value_type=None):
            registry[(path, name)] = (True, value, value_type or 4)

        def fake_del_reg(path, name):
            registry.pop((path, name), None)

        def fake_powercfg(args, timeout=8):
            if args and args[0] == "setactive":
                scheme["value"] = (
                    lb.HIGH_PERF_SCHEME_GUID if args[1] == "SCHEME_MIN" else args[1])
            return 0, ""

        def fake_active_scheme():
            return scheme["value"]

        def fake_query_wireless():
            return wireless["value"]

        def fake_set_wireless(ac, dc):
            wireless["value"] = (ac, dc)
            return True

        with mock.patch.object(lb, "_get_reg", side_effect=fake_get_reg), \
                mock.patch.object(lb, "_set_reg", side_effect=fake_set_reg), \
                mock.patch.object(lb, "_del_reg", side_effect=fake_del_reg), \
                mock.patch.object(lb, "_run_powercfg", side_effect=fake_powercfg), \
                mock.patch.object(lb, "_active_scheme", side_effect=fake_active_scheme), \
                mock.patch.object(lb, "_query_wireless", side_effect=fake_query_wireless), \
                mock.patch.object(lb, "_set_wireless", side_effect=fake_set_wireless):
            enabled = lb.enable_boost()
            self.assertTrue(enabled["ok"])
            self.assertTrue(enabled["enabled"])
            self.assertEqual(scheme["value"], lb.HIGH_PERF_SCHEME_GUID)
            self.assertEqual(wireless["value"], (0, 0))
            self.assertEqual(registry[(r"Software\Microsoft\GameBar", "AutoGameModeEnabled")][1], 1)
            self.assertEqual(registry[(r"System\GameConfigStore", "GameDVR_Enabled")][1], 0)
            self.assertTrue(lb.is_boost_enabled())
            self.assertTrue(lb.enable_boost().get("already"))

            disabled = lb.disable_boost()
            self.assertTrue(disabled["ok"])
            self.assertFalse(disabled["enabled"])
            self.assertFalse(lb.is_boost_enabled())
            self.assertEqual(scheme["value"], "381b4222-f694-41f0-9685-ff5bb260df2e")
            self.assertEqual(wireless["value"], (0, 2))
            self.assertEqual(registry[(r"System\GameConfigStore", "GameDVR_Enabled")][1], 0)
            self.assertNotIn(
                (r"Software\Microsoft\GameBar", "AutoGameModeEnabled"), registry)
            self.assertNotIn(
                (r"Software\Microsoft\GameBar", "AllowAutoGameMode"), registry)
            self.assertFalse(lb.disable_boost()["enabled"])


if __name__ == "__main__":
    unittest.main()

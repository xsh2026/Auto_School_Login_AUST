"""
配置读写模块
使用 JSON 持久化用户配置
"""

import json
import os
import sys

DEFAULT_CONFIG = {
    "username": "",
    "password": "",
    "isp": "student_telecom",       # student_telecom / student_unicom / student_mobile / student_free / teacher
    "server": "10.255.0.19",
    "auto_start": False,
    "auto_start_silent": False,     # 开机自启时不显示窗口，静默登录后退出
    "background_monitor": False,    # 后台持续监测：断线自动登录，手动注销后暂停自动重连
    "monitor_schedule_enabled": False,  # 是否只在指定时段内自动监测
    "monitor_start_time": "08:00",      # 监测时段开始（HH:MM）
    "monitor_end_time": "22:00",        # 监测时段结束（HH:MM）
    "monitor_manual_logout_guard": True,  # 最近有键鼠操作时视为可能手动断开，暂停自动重连
    "minimize_on_close": False,     # 点击关闭窗口时最小化到系统托盘，而不是退出
    "monitor_interval_seconds": 30,  # 后台监测间隔（秒），5~3600
    "auto_check_updates": True,      # 自动检查 GitHub 新版本（第一阶段只提示/打开下载页）
    "last_update_check": 0,          # 上次检查更新的 Unix 时间戳（秒）
    "skipped_update_version": "",    # 用户选择“跳过此版本”的 tag
    "update_feed_url": "https://www.xushuhe.com/aust/latest.json",  # 阿里云更新源（失败回退 GitHub）；留空则只用 GitHub
    "silent_retry_minutes": 60,     # 静默模式最长重试时间（分钟），1~180
    "ui_theme": "dark",             # 界面主题：dark（战术 HUD）/ light（暖白 HUD）
}

ISP_LABELS = {
    "teacher": "教职工出口",
    "student_telecom": "学生电信出口",
    "student_unicom": "学生联通出口",
    "student_mobile": "学生移动出口",
    "student_free": "访问校内资源（免费）",
}

# 旧版 ISP 值兼容映射
_ISP_MIGRATION = {
    "telecom": "student_telecom",
    "unicom": "student_unicom",
    "mobile": "student_mobile",
    "free": "student_free",
    "school": "student_telecom",
    "other": "student_telecom",
}


def _normalize_hhmm(value, fallback: str) -> str:
    """Return a clean HH:MM string, or fallback when the value is invalid."""
    try:
        parts = str(value).strip().split(":")
        if len(parts) != 2:
            return fallback
        hour, minute = int(parts[0]), int(parts[1])
        if 0 <= hour < 24 and 0 <= minute < 60:
            return f"{hour:02d}:{minute:02d}"
    except (TypeError, ValueError):
        pass
    return fallback


def get_config_path() -> str:
    """获取配置文件路径（与 exe / main.py 同级）"""
    if getattr(sys, 'frozen', False):
        # PyInstaller 打包后，config.json 在 exe 旁边
        base = os.path.dirname(sys.executable)
    else:
        # 开发环境，config.json 在项目根目录
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "config.json")


def load_config() -> dict:
    """加载配置，如果文件不存在则返回默认值"""
    path = get_config_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                config = json.load(f)
            # 旧版 ISP 值迁移
            if config.get("isp") in _ISP_MIGRATION:
                config["isp"] = _ISP_MIGRATION[config["isp"]]
            # 合并默认值（防止新字段缺失）
            merged = {**DEFAULT_CONFIG, **config}
            try:
                merged["silent_retry_minutes"] = max(
                    1, min(180, int(merged.get("silent_retry_minutes", 60))))
            except (TypeError, ValueError):
                merged["silent_retry_minutes"] = 60
            if merged.get("ui_theme") not in ("light", "dark"):
                merged["ui_theme"] = "dark"
            merged["background_monitor"] = bool(merged.get("background_monitor", False))
            merged["monitor_schedule_enabled"] = bool(
                merged.get("monitor_schedule_enabled", False))
            merged["monitor_manual_logout_guard"] = bool(
                merged.get("monitor_manual_logout_guard", True))
            merged["minimize_on_close"] = bool(merged.get("minimize_on_close", False))
            try:
                merged["monitor_interval_seconds"] = max(
                    5, min(3600, int(merged.get("monitor_interval_seconds", 30))))
            except (TypeError, ValueError):
                merged["monitor_interval_seconds"] = 30
            merged["auto_check_updates"] = bool(
                merged.get("auto_check_updates", True))
            try:
                merged["last_update_check"] = max(
                    0, int(merged.get("last_update_check", 0) or 0))
            except (TypeError, ValueError):
                merged["last_update_check"] = 0
            merged["skipped_update_version"] = str(
                merged.get("skipped_update_version", "") or "").strip()
            merged["update_feed_url"] = str(
                merged.get("update_feed_url", "") or "").strip()
            merged["monitor_start_time"] = _normalize_hhmm(
                merged.get("monitor_start_time"), "08:00")
            merged["monitor_end_time"] = _normalize_hhmm(
                merged.get("monitor_end_time"), "22:00")
            return merged
        except (json.JSONDecodeError, IOError):
            pass
    return DEFAULT_CONFIG.copy()


def save_config(config: dict) -> bool:
    """保存配置到文件"""
    path = get_config_path()
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
        return True
    except IOError as e:
        print(f"保存配置失败: {e}")
        return False

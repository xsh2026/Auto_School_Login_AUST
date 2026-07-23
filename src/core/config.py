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
    "isp": "student_telecom",       # telecom / unicom / mobile / school / other
    "server": "10.255.0.19",
    "auto_start": False,
    "auto_start_silent": False,     # 开机自启时不显示窗口，静默登录后退出
}

ISP_LABELS = {
    "teacher": "教职工出口",
    "student_telecom": "学生电信出口",
    "student_unicom": "学生联通出口",
    "student_mobile": "学生移动出口",
}

# 旧版 ISP 值兼容映射
_ISP_MIGRATION = {
    "telecom": "student_telecom",
    "unicom": "student_unicom",
    "mobile": "student_mobile",
    "school": "student_telecom",
    "other": "student_telecom",
}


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
            return {**DEFAULT_CONFIG, **config}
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

"""
创建隐藏窗口的快捷方式启动器
运行一次即可，之后双击"校园网登录"快捷方式启动
"""

import os
import sys

try:
    import win32com.client
except ImportError:
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "pywin32"])
    import win32com.client

base_dir = os.path.dirname(os.path.abspath(__file__))
main_py = os.path.join(base_dir, "main.py")
python_exe = r"C:\Users\a6675\miniconda3\python.exe"

# 快捷方式放在项目目录下
shortcut_path = os.path.join(base_dir, "校园网登录.lnk")

shell = win32com.client.Dispatch("WScript.Shell")
shortcut = shell.CreateShortcut(shortcut_path)
shortcut.TargetPath = python_exe
shortcut.Arguments = f'"{main_py}"'
shortcut.WorkingDirectory = base_dir
shortcut.WindowStyle = 7  # 7 = 最小化
shortcut.Description = "AUST 校园网自动登录"
shortcut.Save()

print(f"快捷方式已创建: {shortcut_path}")
print("双击「校园网登录」即可运行，不会显示命令行窗口")

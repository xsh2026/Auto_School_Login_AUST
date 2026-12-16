"""
PyInstaller 打包脚本 — 跨平台打包成单个可执行文件

使用方法:
    python build.py              # 打包当前平台
    python build.py --clean      # 清理后重新打包
    python build.py --all        # 打包 Windows + Mac + Linux（仅当前平台）

输出:
    Windows:  dist/AUST校园网自动登录.exe（单文件 GUI）
    macOS:    dist/AUST校园网自动登录（单文件 .app 或二进制）
    Linux:    dist/AUST校园网自动登录（单文件二进制）
"""

import os
import sys
import platform
import subprocess
import shutil


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
APP_NAME = "AUST校园网自动登录"


def clean():
    """清理打包产物"""
    for d in ["dist", "build"]:
        path = os.path.join(SCRIPT_DIR, d)
        if os.path.exists(path):
            shutil.rmtree(path)
            print(f"已清理: {d}")
    for f in os.listdir(SCRIPT_DIR):
        if f.endswith(".spec"):
            os.remove(os.path.join(SCRIPT_DIR, f))
            print(f"已清理: {f}")


def build():
    """打包当前平台"""
    # 确保 PyInstaller 已安装
    try:
        import PyInstaller
    except ImportError:
        print("正在安装 PyInstaller...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    system = platform.system()
    sep = ";" if system == "Windows" else ":"

    cmd = [
        sys.executable, "-m", "PyInstaller",
        f"--name={APP_NAME}",
        "--onefile",
        "--windowed",                          # 不显示控制台（三平台通用）
        f"--add-data=src{sep}src",             # 将 src 目录打包进 exe
        "--hidden-import=customtkinter",
        "--hidden-import=requests",
        "--hidden-import=PIL",
        "--hidden-import=pystray",
        "--collect-submodules", "pystray",
        "--collect-data", "customtkinter",     # 收集 customtkinter 主题资源
    ]

    # 图标
    icon_path = os.path.join(SCRIPT_DIR, "src", "assets", "icon.ico")
    if os.path.exists(icon_path):
        if system == "Windows":
            cmd.append(f"--icon={icon_path}")
        elif system == "Darwin":
            # macOS 下如果有 icns 文件优先使用
            icns_path = os.path.join(SCRIPT_DIR, "src", "assets", "icon.icns")
            if os.path.exists(icns_path):
                cmd.append(f"--icon={icns_path}")
            else:
                print("提示: macOS 打包建议使用 .icns 图标文件（当前 .ico 仅用于 Windows）")
        elif system == "Linux":
            # Linux 图标在 spec 文件中处理
            pass

    cmd.append(os.path.join(SCRIPT_DIR, "main.py"))

    print(f"平台: {system}")
    print(f"打包中...")
    print(" ".join(cmd))
    print("-" * 50)

    subprocess.check_call(cmd)

    print("-" * 50)
    dist_dir = os.path.join(SCRIPT_DIR, "dist")
    print(f"打包完成！")
    print(f"输出目录: {dist_dir}")

    # 列出产物
    if os.path.exists(dist_dir):
        for f in os.listdir(dist_dir):
            path = os.path.join(dist_dir, f)
            size_mb = os.path.getsize(path) / (1024 * 1024)
            print(f"  {f}  ({size_mb:.1f} MB)")


def main():
    if "--clean" in sys.argv:
        clean()
        return

    if "--all" in sys.argv:
        print("--all 模式：在当前平台打包（跨平台打包需要在对应系统上运行）")
        print(f"当前平台: {platform.system()}")

    build()


if __name__ == "__main__":
    main()

"""首次安装目录选择、迁移与已安装副本识别。

设计目标：
- 单文件便携版第一次运行时，先让用户选一个可写、非桌面/下载/Program Files
  的目录，把 exe 与 config.json 等迁移过去，再启动已安装副本。
- 安装标记保存在 ``%LOCALAPPDATA%\\AUST_School_Login\\install.json``；之后
  启动、自动更新都使用该目录，不再询问。
- 自动更新由下载到的新 exe（helper）完成，仍替换安装目录中的 AUST.exe。
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

APP_EXE_NAME = "AUST.exe"
SHORTCUT_NAME = "AUST 校园网自动登录.lnk"
_INSTALL_ROOT = os.path.join(
    os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(),
    "AUST_School_Login")
INSTALL_MARKER_FILE = os.path.join(_INSTALL_ROOT, "install.json")


def _abs(path):
    return os.path.abspath(os.path.expanduser(
        os.path.expandvars(str(path or "").strip().strip('"'))))


def _norm(path):
    return os.path.normcase(_abs(path))


def read_install_marker():
    try:
        with open(INSTALL_MARKER_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return None
        executable = str(data.get("executable") or "")
        if not executable:
            return None
        data["executable"] = os.path.abspath(executable)
        data["install_dir"] = os.path.abspath(
            str(data.get("install_dir") or os.path.dirname(executable)))
        return data
    except Exception:
        return None


def write_install_marker(install_dir, executable, version, source=""):
    try:
        os.makedirs(os.path.dirname(INSTALL_MARKER_FILE), exist_ok=True)
        data = {
            "schema": 1,
            "version": str(version or ""),
            "install_dir": os.path.abspath(str(install_dir)),
            "executable": os.path.abspath(str(executable)),
            "source": os.path.abspath(str(source)) if source else "",
            "installed_at": int(time.time()),
        }
        temp = INSTALL_MARKER_FILE + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(temp, INSTALL_MARKER_FILE)
        return data
    except Exception:
        return None


def clear_install_marker():
    try:
        if os.path.exists(INSTALL_MARKER_FILE):
            os.remove(INSTALL_MARKER_FILE)
        return True
    except OSError:
        return False


def _dir_writable_probe(path):
    """Probe normal writes and .bak writes; returns '' or a reason."""
    path = _abs(path)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        return "无法创建该目录"
    for suffix in ("_write_test.tmp", "_write_test.bak"):
        probe = os.path.join(path, ".aust" + suffix)
        try:
            with open(probe, "wb") as handle:
                handle.write(b"probe")
            os.remove(probe)
        except OSError:
            try:
                if os.path.exists(probe):
                    os.remove(probe)
            except OSError:
                pass
            if suffix.endswith(".bak"):
                return ("该目录不能写入 .bak 备份文件，可能受桌面/受控文件夹"
                        "访问限制；请换一个目录（如 D:\\AUST校园网自动登录）")
            return "该目录不可写，请选择其他目录"
    return ""


def default_install_dir():
    """默认装在系统盘当前用户目录：不依赖 D 盘/移动硬盘，开机自启最稳。"""
    override = str(os.environ.get("AUST_INSTALL_DIR") or "").strip()
    if override:
        return _abs(override)
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Programs", "AUST校园网自动登录")


def _install_drive_type(path):
    """Windows 驱动器类型：3=固定硬盘，2=可移动，4=网络，5=光驱。"""
    if os.name != "nt":
        return 3
    try:
        import ctypes
        absolute = _abs(path)
        drive = os.path.splitdrive(absolute)[0]
        if not drive:
            return 4 if absolute.startswith("\\\\") else 3
        return int(ctypes.windll.kernel32.GetDriveTypeW(drive + "\\"))
    except Exception:
        return 3


def restricted_dir_reason(path):
    """识别桌面/下载/Program Files/Windows/磁盘根目录等易受限位置。"""
    norm = _norm(path)
    if not norm:
        return "请选择安装目录"
    drive, rest = os.path.splitdrive(norm)
    root = os.path.normcase(drive + os.sep)
    if norm == root or not rest.strip("\\/"):
        return "请选择具体文件夹，不要直接使用磁盘根目录"
    parts = [part.casefold() for part in rest.replace("/", "\\").split("\\")
             if part]
    if "desktop" in parts or "桌面" in parts:
        return "请勿选择桌面目录（可能受 Windows 受控文件夹访问限制）"
    if "downloads" in parts or "下载" in parts:
        return "请勿选择“下载”目录（可能受浏览器/安全软件限制）"
    if ("program files" in parts or "program files (x86)" in parts
            or "windows" in parts):
        return "请勿选择 Program Files / Windows 等系统目录"
    drive_type = _install_drive_type(norm)
    if drive_type != 3:
        if drive_type == 4:
            return ("请选择本机固定硬盘上的目录；网络盘在开机时通常不可用，"
                    "会导致开机自启失败")
        return ("请选择本机固定硬盘上的目录；U 盘/移动硬盘/光驱在开机时"
                "可能尚未就绪，会导致开机自启失败")
    return ""


def validate_install_dir(path, source_exe=""):
    raw = str(path or "").strip().strip('"')
    if not raw:
        return "请选择安装目录"
    path_abs = _abs(raw)
    norm = _norm(path_abs)
    reason = restricted_dir_reason(norm)
    if reason:
        return reason
    reason = _dir_writable_probe(path_abs)
    if reason:
        return reason
    target = os.path.join(path_abs, APP_EXE_NAME)
    source = _norm(source_exe) if source_exe else ""
    if os.path.exists(target) and _norm(target) != source:
        return ("该目录已存在 AUST.exe，请选择其他目录"
                "（或先移走旧的 AUST.exe）")
    return ""


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_file(src, dst):
    """Copy via temp file then replace; return '' or error message."""
    try:
        parent = os.path.dirname(dst)
        if parent:
            os.makedirs(parent, exist_ok=True)
        temp = dst + ".installing"
        try:
            if os.path.exists(temp):
                os.remove(temp)
            shutil.copy2(src, temp)
            if _sha256_file(src) != _sha256_file(temp):
                raise OSError("复制后 SHA256 不一致")
            os.replace(temp, dst)
            return ""
        except Exception:
            try:
                if os.path.exists(temp):
                    os.remove(temp)
            except OSError:
                pass
            raise
    except Exception as exc:
        return str(exc)


def _read_source_config(source_exe):
    path = os.path.join(os.path.dirname(_abs(source_exe)), "config.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _create_shortcut(target_exe, name=SHORTCUT_NAME):
    target = os.path.abspath(str(target_exe))
    workdir = os.path.dirname(target)
    safe_target = target.replace("'", "''")
    safe_workdir = workdir.replace("'", "''")
    safe_name = name.replace("'", "''")
    script = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$ErrorActionPreference='Stop';"
        "$ws=New-Object -ComObject WScript.Shell;"
        "$desktop=[Environment]::GetFolderPath('Desktop');"
        "if(-not $desktop){$desktop=Join-Path $env:USERPROFILE 'Desktop'};"
        f"$lnk=Join-Path $desktop '{safe_name}';"
        "$s=$ws.CreateShortcut($lnk);"
        f"$s.TargetPath='{safe_target}';"
        f"$s.WorkingDirectory='{safe_workdir}';"
        "$s.Description='AUST 校园网自动登录';"
        f"$s.IconLocation='{safe_target},0';"
        "$s.Save();"
        "Write-Output $lnk"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, timeout=20, text=True,
            encoding="utf-8", errors="ignore",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        output = (proc.stdout or "").strip().splitlines()
        if proc.returncode == 0 and output:
            return output[-1].strip(), ""
        return "", (proc.stderr or proc.stdout or "创建快捷方式失败").strip()[:200]
    except Exception as exc:
        return "", str(exc)[:200]


def _migrate_auto_start(installed_exe, source_exe):
    """把旧路径的开机自启改到新目录；返回结果描述。"""
    try:
        from core.login import (
            set_auto_start, is_auto_start_enabled, is_auto_start_silent,
            is_auto_start_disabled)
        old_enabled = bool(is_auto_start_enabled())
        old_silent = bool(is_auto_start_silent())
        if is_auto_start_disabled():
            # 尊重 Windows 启动应用/系统优化工具的禁用状态，不擅自恢复；
            # 用户可在新版配置页重新开启（会清掉禁用标记）。
            return {"enabled": False, "ok": True, "silent": old_silent,
                    "windows_disabled": True}
        cfg = _read_source_config(source_exe)
        want = bool(cfg.get("auto_start", False)) or old_enabled
        silent = bool(cfg.get("auto_start_silent", False)) or old_silent
        if not want:
            return {"enabled": False, "ok": True, "silent": False}
        ok = bool(set_auto_start(True, silent=silent,
                                 exe_path=os.path.abspath(installed_exe)))
        return {"enabled": True, "ok": ok, "silent": silent}
    except Exception as exc:
        return {"enabled": False, "ok": False, "error": str(exc)}


def install_application(source_exe, dest_dir, version,
                        create_shortcut=True, migrate_auto_start=True,
                        marker_file=None):
    """首次安装：复制 exe/config/备份到目标目录，写标记、快捷方式、自启。

    不负责启动新程序；调用方在成功后 launch_installed()。
    """
    source = _abs(source_exe)
    dest = _abs(dest_dir)
    if not os.path.isfile(source):
        return {"ok": False, "error": "当前程序文件不存在，无法安装"}
    error = validate_install_dir(dest, source_exe=source)
    if error:
        return {"ok": False, "error": error}
    target = os.path.join(dest, APP_EXE_NAME)
    same_target = _norm(target) == _norm(source)
    warnings = []

    old_marker = INSTALL_MARKER_FILE
    if marker_file:
        globals()["INSTALL_MARKER_FILE"] = marker_file
    try:
        if not same_target:
            error = _copy_file(source, target)
            if error:
                return {"ok": False, "error": f"复制程序失败：{error}"}

        migrated = []
        source_dir = os.path.dirname(source)
        for name, required in (("config.json", False),
                               ("USAGE.txt", False),
                               ("AUST.exe.bak", False)):
            src = os.path.join(source_dir, name)
            dst = os.path.join(dest, name)
            if not os.path.isfile(src) or _norm(src) == _norm(dst):
                continue
            if name == "config.json" or not os.path.exists(dst):
                if _copy_file(src, dst):
                    warnings.append(f"{name} 迁移失败")
                else:
                    migrated.append(name)

        auto = {"enabled": False, "ok": True, "silent": False}
        if migrate_auto_start:
            auto = _migrate_auto_start(target, source)
            if auto.get("enabled") and not auto.get("ok"):
                warnings.append("开机自启路径迁移失败，请在配置页重新开关一次")
            if auto.get("windows_disabled"):
                warnings.append(
                    "检测到 Windows 已禁用开机启动项；安装后请在配置页重新开启")

        shortcut = ""
        shortcut_error = ""
        if create_shortcut:
            shortcut, shortcut_error = _create_shortcut(target)
            if shortcut_error:
                warnings.append("桌面快捷方式创建失败")

        marker = write_install_marker(dest, target, version, source=source)
        if marker is None:
            warnings.append("安装标记写入失败，下次启动可能再次询问目录")

        return {
            "ok": True,
            "error": "",
            "install_dir": dest,
            "executable": target,
            "config_migrated": "config.json" in migrated,
            "migrated": migrated,
            "shortcut": shortcut,
            "shortcut_error": shortcut_error,
            "auto_start": auto,
            "marker": marker,
            "warnings": warnings,
        }
    finally:
        globals()["INSTALL_MARKER_FILE"] = old_marker


def refresh_existing_install(source_exe, installed_exe, version,
                             create_shortcut=True):
    """手动运行较新安装包时，原地更新已安装目录（不改变安装位置）。"""
    source = _abs(source_exe)
    target = _abs(installed_exe)
    if not os.path.isfile(source):
        return {"ok": False, "error": "当前安装包不存在"}
    if not os.path.isfile(target):
        return {"ok": False, "error": "已安装程序不存在，请重新选择安装目录"}
    if _norm(source) == _norm(target):
        return {"ok": True, "error": "", "executable": target,
                "install_dir": os.path.dirname(target), "updated": False}
    dest = os.path.dirname(target)
    backup = target + ".bak"
    try:
        if os.path.exists(backup):
            os.remove(backup)
        shutil.copy2(target, backup)
    except OSError:
        pass
    error = _copy_file(source, target)
    if error:
        return {"ok": False,
                "error": ("无法更新已安装版本（可能程序正在运行或目录受限）："
                          f"{error}\n请先退出已安装的 AUST 后重试，或在程序内检查更新。")}
    # 保留已安装目录的 config.json；仅当缺失时从安装包目录补一份
    installed_cfg = os.path.join(dest, "config.json")
    if not os.path.isfile(installed_cfg):
        src_cfg = os.path.join(os.path.dirname(source), "config.json")
        if os.path.isfile(src_cfg):
            _copy_file(src_cfg, installed_cfg)
    marker = write_install_marker(dest, target, version, source=source)
    if marker is None:
        pass
    # 保留已安装目录的配置；自启迁移以已安装目录的 config 为准
    auto = _migrate_auto_start(target, target)
    if auto.get("windows_disabled"):
        pass
    shortcut, shortcut_error = ("", "")
    if create_shortcut:
        shortcut, shortcut_error = _create_shortcut(target)
    return {
        "ok": True, "error": "", "executable": target,
        "install_dir": dest, "updated": True,
        "shortcut": shortcut, "shortcut_error": shortcut_error,
        "auto_start": auto,
    }


def installed_copy_for_current(current_exe):
    """若当前 exe 不是安装目录中的副本，返回 (已安装 exe, 标记)。"""
    marker = read_install_marker()
    if not marker:
        return None, None
    installed = str(marker.get("executable") or "")
    if not installed or not os.path.isfile(installed):
        return None, marker
    if _norm(installed) == _norm(current_exe):
        return None, marker
    return installed, marker


def install_location_warning(current_exe=""):
    """已安装副本位于移动/网络盘时，开机自启可能因盘符未就绪而失败。"""
    marker = read_install_marker()
    if not marker:
        return ""
    installed = str(marker.get("executable") or "")
    if not installed or not os.path.isfile(installed):
        return ""
    if current_exe and _norm(installed) != _norm(current_exe):
        return ""
    if _install_drive_type(installed) == 3:
        return ""
    return ("当前程序安装在移动磁盘/网络盘上，开机时该盘可能尚未就绪，"
            "会导致开机自启失败。建议先退出程序，删除 "
            "%LOCALAPPDATA%\\AUST_School_Login\\install.json，"
            "再运行当前目录的 AUST.exe 重新选择系统盘目录（如默认的 "
            "%LOCALAPPDATA%\\Programs\\AUST校园网自动登录）。")


def launch_installed(executable, silent=False):
    path = os.path.abspath(str(executable))
    args = [path]
    if silent:
        args.append("--silent")
    return subprocess.Popen(
        args, cwd=os.path.dirname(path), close_fds=True)

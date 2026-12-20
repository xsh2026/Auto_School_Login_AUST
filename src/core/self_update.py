"""
Windows 便携版原地自动更新辅助逻辑。

更新流程：
1. 旧程序下载并校验新版本 AUST.exe（校验值来自 GitHub Release 资产元数据）。
2. 旧程序把新版本复制为同目录的 ``*.update.payload`` 与 ``*.update.helper.exe``，
   启动 helper（``--apply-update``）后退出。
3. helper 等待旧进程退出，把旧程序备份为 ``*.exe.bak``，用 payload 覆盖原路径，
   校验覆盖后的文件，然后启动新程序。
4. 新程序启动后会清理 helper/payload/log 遗留文件；``.bak`` 保留用于手动回滚。

这里只做文件与进程操作，不依赖 Tk；便于离线单元测试。
"""

import hashlib
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime

from core.updater import normalize_sha256

UPDATE_HELPER_SUFFIX = ".update.helper.exe"
UPDATE_PAYLOAD_SUFFIX = ".update.payload"
UPDATE_LOG_SUFFIX = ".update.log"
UPDATE_BACKUP_SUFFIX = ".bak"
MAX_WAIT_SECONDS = 90
UPDATE_REPLACE_TIMEOUT = 10.0


def update_paths(target_exe):
    """Return the standard helper-related paths for a target executable."""
    target = os.path.abspath(target_exe)
    return {
        "target": target,
        "helper": target + UPDATE_HELPER_SUFFIX,
        "payload": target + UPDATE_PAYLOAD_SUFFIX,
        "log": target + UPDATE_LOG_SUFFIX,
        "backup": target + UPDATE_BACKUP_SUFFIX,
    }


def default_fallback_backup_path(target_exe):
    """备份无法写到程序目录（如桌面权限受限）时的备用位置。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    name = os.path.basename(os.path.abspath(str(target_exe or "AUST.exe")))
    return os.path.join(
        os.path.abspath(base), "AUST_School_Login", "update_backups",
        name + UPDATE_BACKUP_SUFFIX)


def _hash_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_log(log_path, message):
    if not log_path:
        return
    try:
        with open(log_path, "a", encoding="utf-8") as handle:
            handle.write(
                f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except Exception:
        pass


def wait_for_process_exit(pid, timeout=MAX_WAIT_SECONDS):
    """Wait until pid exits; return True if it is gone (or already exited)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name != "nt":
        deadline = time.monotonic() + max(0.0, float(timeout))
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                pass
            time.sleep(0.2)
        return False

    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [
            wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [
            wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        synchronize = 0x00100000
        process_query_limited = 0x1000
        handle = kernel32.OpenProcess(
            synchronize | process_query_limited, False, pid)
        if not handle:
            # Process no longer exists (or cannot be opened); treat as exited.
            return True
        try:
            result = kernel32.WaitForSingleObject(
                handle, max(0, int(float(timeout) * 1000)))
            return result == 0  # WAIT_OBJECT_0
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def validate_helper_request(helper_exe, old_pid, target_exe, payload_path,
                            expected_sha256):
    """Validate helper arguments and return an error message ('' if valid)."""
    helper = os.path.abspath(str(helper_exe or ""))
    target = os.path.abspath(str(target_exe or ""))
    payload = os.path.abspath(str(payload_path or ""))
    if not helper or not os.path.isfile(helper):
        return "更新辅助程序不存在"
    if not target.lower().endswith(".exe"):
        return "更新目标不是合法的 exe 文件"
    if not payload or not os.path.isfile(payload):
        return "更新包不存在"
    if os.path.dirname(helper) != os.path.dirname(target):
        return "更新辅助程序与目标程序不在同一目录"
    if os.path.dirname(payload) != os.path.dirname(target):
        return "更新包与目标程序不在同一目录"
    if helper == target or payload == target:
        return "更新文件路径冲突"
    try:
        pid = int(old_pid)
    except (TypeError, ValueError):
        return "旧进程号无效"
    if pid <= 0:
        return "旧进程号无效"
    if not normalize_sha256(expected_sha256):
        return "缺少有效的 SHA256 校验值"
    if not os.path.isfile(target):
        return "目标程序不存在"
    return ""


def _launch_executable(path, cwd):
    return subprocess.Popen([path], cwd=cwd, close_fds=True)


def _replace_with_retry(src, dst, timeout=20.0, interval=0.25):
    """os.replace with retries; PyInstaller's bootloader parent may still exit."""
    deadline = time.monotonic() + max(0.0, float(timeout))
    last_error = None
    while True:
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            last_error = exc
            if time.monotonic() >= deadline:
                break
            time.sleep(max(0.05, float(interval)))
    raise last_error


def _copy_backup(src, dst):
    parent = os.path.dirname(dst)
    if parent:
        os.makedirs(parent, exist_ok=True)
    try:
        if os.path.exists(dst):
            os.remove(dst)
    except OSError:
        pass
    shutil.copy2(src, dst)
    if os.path.getsize(dst) != os.path.getsize(src):
        raise OSError("备份文件大小不一致")


def _restore_backup(backup, target):
    """优先移动备份回原路径；跨盘/移动失败时退回复制。"""
    try:
        _replace_with_retry(backup, target, timeout=UPDATE_REPLACE_TIMEOUT)
    except OSError:
        shutil.copy2(backup, target)
        try:
            os.remove(backup)
        except OSError:
            pass


def apply_update_files(target_exe, payload_path, expected_sha256,
                       helper_exe=None, backup_path=None, log_path=None,
                       launcher=None, settle_seconds=1.5,
                       fallback_backup_path=None,
                       replace_timeout=UPDATE_REPLACE_TIMEOUT):
    """Back up target, replace it with payload, verify and launch it.

    On copy/verify/launch failure the old executable is restored from backup.
    Returns a result dict with ok/error/rolled_back/backup/target.
    """
    expected = normalize_sha256(expected_sha256)
    target = os.path.abspath(str(target_exe or ""))
    payload = os.path.abspath(str(payload_path or ""))
    backup = os.path.abspath(str(backup_path or (target + UPDATE_BACKUP_SUFFIX)))
    log = log_path or (target + UPDATE_LOG_SUFFIX)
    launcher = launcher or _launch_executable

    def fail(message, rolled_back=False):
        _write_log(log, f"失败：{message}")
        return {
            "ok": False,
            "error": message,
            "rolled_back": rolled_back,
            "target": target,
            "backup": backup,
        }

    if not expected:
        return fail("缺少有效的 SHA256 校验值")
    if not os.path.isfile(target):
        return fail("旧版程序不存在")
    if not os.path.isfile(payload):
        return fail("更新包不存在")

    try:
        payload_sha = _hash_file(payload)
    except OSError as exc:
        return fail(f"读取更新包失败：{exc}")
    if payload_sha != expected:
        return fail(
            f"更新包校验失败（期望 {expected[:12]}…，实际 {payload_sha[:12]}…）")
    _write_log(log, f"更新包校验通过：{payload} ({expected[:12]}…)")

    # 备份是“尽力而为”：桌面/受控文件夹权限可能禁止写 .bak，
    # 此时改存 LocalAppData；仍失败则继续更新（不能卡在备份这一步）。
    backup_ok = False
    backup_error = ""
    try:
        _copy_backup(target, backup)
        backup_ok = True
        _write_log(log, f"旧版已备份到 {backup}")
    except OSError as exc:
        backup_error = str(exc)
        _write_log(log, f"同目录备份失败：{exc}；尝试备用位置")
        fallback = (fallback_backup_path
                    or default_fallback_backup_path(target))
        if fallback and os.path.abspath(fallback) != backup:
            try:
                _copy_backup(target, fallback)
                backup = os.path.abspath(fallback)
                backup_ok = True
                backup_error = ""
                _write_log(log, f"旧版已备份到备用位置 {backup}")
            except OSError as fallback_exc:
                backup_error = f"{backup_error}; {fallback_exc}"
        if not backup_ok:
            _write_log(
                log,
                f"旧版备份失败（{backup_error}）；将继续更新，无法自动回滚")

    replace_error = None
    try:
        _replace_with_retry(payload, target, timeout=replace_timeout)
    except OSError as exc:
        replace_error = exc
        if backup_ok:
            try:
                shutil.copy2(payload, target)
                replace_error = None
                _write_log(log, "重命名替换失败，已改用复制覆盖")
            except OSError as copy_exc:
                replace_error = copy_exc
    if replace_error is not None:
        restored = False
        if backup_ok:
            try:
                _restore_backup(backup, target)
                restored = True
            except Exception:
                pass
        return fail(f"替换程序失败：{replace_error}", rolled_back=restored)

    try:
        copied_sha = _hash_file(target)
        if copied_sha != expected:
            raise ValueError("复制后校验失败")
        _write_log(log, f"新版本已写入 {target}")
    except Exception as exc:
        restored = False
        if backup_ok:
            try:
                _restore_backup(backup, target)
                restored = True
            except Exception:
                pass
        return fail(f"替换程序失败：{exc}", rolled_back=restored)

    process = None
    try:
        process = launcher(target, cwd=os.path.dirname(target))
        if (process is not None and settle_seconds > 0
                and hasattr(process, "poll")):
            deadline = time.monotonic() + float(settle_seconds)
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    break
                time.sleep(0.1)
            code = process.poll()
            if code is not None:
                raise RuntimeError(f"新版本启动后立即退出（代码 {code}）")
    except Exception as exc:
        restored = False
        if backup_ok:
            try:
                _restore_backup(backup, target)
                restored = True
            except Exception:
                pass
            if restored:
                # Best-effort relaunch of the old version.
                try:
                    launcher(target, cwd=os.path.dirname(target))
                except Exception:
                    pass
        else:
            _write_log(
                log,
                "未备份旧版，无法自动回滚；新版本文件已写入，可稍后手动启动")
        return fail(f"启动新版本失败：{exc}", rolled_back=restored)

    _write_log(log, "新版本已启动")
    try:
        if os.path.exists(payload):
            os.remove(payload)
    except OSError:
        pass
    return {
        "ok": True,
        "error": "",
        "rolled_back": False,
        "target": target,
        "backup": backup,
        "backup_ok": backup_ok,
        "backup_error": backup_error,
        "process": process,
    }


def run_update_helper(helper_exe, old_pid, target_exe, payload_path,
                      expected_sha256, wait_timeout=MAX_WAIT_SECONDS,
                      settle_seconds=1.5, launcher=None):
    """Entry point for ``AUST.exe --apply-update`` (runs without GUI/mutex)."""
    error = validate_helper_request(
        helper_exe, old_pid, target_exe, payload_path, expected_sha256)
    paths = update_paths(target_exe or "")
    log = paths["log"]
    if error:
        _write_log(log, f"参数校验失败：{error}")
        return {"ok": False, "error": error, "rolled_back": False}

    _write_log(log, f"更新 helper 启动（旧进程 PID={old_pid}）")
    if not wait_for_process_exit(old_pid, timeout=wait_timeout):
        message = "等待旧版本退出超时，未替换程序"
        _write_log(log, message)
        return {"ok": False, "error": message, "rolled_back": False}
    _write_log(log, "旧版本已退出，开始替换文件")
    return apply_update_files(
        target_exe, payload_path, expected_sha256,
        helper_exe=helper_exe, log_path=log, launcher=launcher,
        settle_seconds=settle_seconds)


def cleanup_update_leftovers(target_exe, attempts=8, interval=0.75):
    """Remove helper/payload/log files left by a completed update.

    The backup (``*.exe.bak``) is intentionally kept for rollback.
    """
    paths = update_paths(target_exe)
    leftovers = [paths["helper"], paths["payload"], paths["log"]]
    for _ in range(max(1, int(attempts))):
        remaining = []
        for path in leftovers:
            if not os.path.exists(path):
                continue
            try:
                os.remove(path)
            except OSError:
                remaining.append(path)
        if not remaining:
            return True
        leftovers = remaining
        time.sleep(max(0.05, float(interval)))
    return False


def schedule_update_cleanup(target_exe, delay=3.0):
    """Run leftover cleanup in a daemon thread after the new app starts."""
    def _work():
        time.sleep(max(0.0, float(delay)))
        cleanup_update_leftovers(target_exe)

    thread = threading.Thread(
        target=_work, daemon=True, name="AUST-update-cleanup")
    thread.start()
    return thread

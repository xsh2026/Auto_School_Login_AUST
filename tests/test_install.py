"""离线测试：首次安装目录校验、迁移、已安装副本识别。"""

import json
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "src"))

from core import install  # noqa: E402
from core import login  # noqa: E402
import main as app_main  # noqa: E402
from version import APP_VERSION  # noqa: E402


class InstallDirValidationTests(unittest.TestCase):
    def test_rejects_empty_and_restricted_locations(self):
        self.assertTrue(install.validate_install_dir(""))
        desktop = os.path.join(os.path.expanduser("~"), "Desktop", "AUST测试")
        self.assertIn("桌面", install.validate_install_dir(desktop))
        self.assertIn("Program Files", install.validate_install_dir(
            r"C:\Program Files\AUST"))
        self.assertIn("系统目录", install.validate_install_dir(r"C:\Windows\AUST"))
        self.assertIn("磁盘根目录", install.validate_install_dir("D:\\"))

    def test_accepts_writable_temp_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "AUST安装")
            self.assertEqual(install.validate_install_dir(dest), "")
            self.assertTrue(os.path.isdir(dest))

    def test_rejects_existing_exe_unless_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "AUST.exe")
            Path(target).write_bytes(b"OLD")
            self.assertIn("已存在 AUST.exe",
                          install.validate_install_dir(tmp))
            self.assertEqual(
                install.validate_install_dir(tmp, source_exe=target), "")

    def test_default_uses_localappdata_not_external_drive(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {
                    "LOCALAPPDATA": tmp, "AUST_INSTALL_DIR": ""}):
                default = install.default_install_dir()
            self.assertEqual(
                os.path.normcase(default),
                os.path.normcase(os.path.join(
                    tmp, "Programs", "AUST校园网自动登录")))

    def test_rejects_removable_and_network_drives(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(install, "_install_drive_type", return_value=2):
                self.assertIn("移动", install.validate_install_dir(tmp))
            with mock.patch.object(install, "_install_drive_type", return_value=4):
                self.assertIn("网络盘", install.validate_install_dir(tmp))


class InstallApplicationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.marker = Path(self.tmp) / "marker" / "install.json"
        self._old_marker = install.INSTALL_MARKER_FILE
        self._old_shortcut = install._create_shortcut
        self._old_auto = install._migrate_auto_start
        install.INSTALL_MARKER_FILE = str(self.marker)
        self.shortcuts = []
        self.autos = []

        def fake_shortcut(target, name=install.SHORTCUT_NAME):
            self.shortcuts.append(target)
            return os.path.join(self.tmp, "AUST 校园网自动登录.lnk"), ""

        def fake_auto(installed_exe, source_exe):
            self.autos.append((installed_exe, source_exe))
            return {"enabled": True, "ok": True, "silent": True}

        install._create_shortcut = fake_shortcut
        install._migrate_auto_start = fake_auto

    def tearDown(self):
        install.INSTALL_MARKER_FILE = self._old_marker
        install._create_shortcut = self._old_shortcut
        install._migrate_auto_start = self._old_auto
        self._tmp.cleanup()

    def _make_source(self, name="source"):
        src = Path(self.tmp) / name
        src.mkdir()
        exe = src / "AUST.exe"
        exe.write_bytes(b"NEW-VERSION")
        (src / "config.json").write_text(json.dumps({
            "username": "demo", "password": "pw", "auto_start": True,
            "auto_start_silent": True, "ui_theme": "light",
        }), encoding="utf-8")
        (src / "USAGE.txt").write_text("usage", encoding="utf-8")
        (src / "AUST.exe.bak").write_bytes(b"OLD-BACKUP")
        return src, exe

    def test_first_install_copies_exe_config_backup_and_marker(self):
        src, exe = self._make_source()
        dest = Path(self.tmp) / "installed"
        result = install.install_application(
            str(exe), str(dest), "9.9.9", create_shortcut=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual((dest / "AUST.exe").read_bytes(), b"NEW-VERSION")
        self.assertEqual((dest / "config.json").read_text(encoding="utf-8"),
                         (src / "config.json").read_text(encoding="utf-8"))
        self.assertTrue((dest / "USAGE.txt").is_file())
        self.assertEqual((dest / "AUST.exe.bak").read_bytes(), b"OLD-BACKUP")
        self.assertTrue(result["config_migrated"])
        self.assertEqual(result["shortcut"],
                         os.path.join(self.tmp, "AUST 校园网自动登录.lnk"))
        self.assertEqual(self.shortcuts, [str(dest / "AUST.exe")])
        self.assertEqual(self.autos, [(str(dest / "AUST.exe"), str(exe))])
        marker = install.read_install_marker()
        self.assertEqual(marker["version"], "9.9.9")
        self.assertEqual(os.path.normcase(marker["executable"]),
                         os.path.normcase(str(dest / "AUST.exe")))
        self.assertEqual(os.path.normcase(marker["install_dir"]),
                         os.path.normcase(str(dest)))

    def test_install_in_place_does_not_copy_exe_again(self):
        src, exe = self._make_source()
        result = install.install_application(
            str(exe), str(src), "9.9.9", create_shortcut=False)
        self.assertTrue(result["ok"], result)
        self.assertEqual((src / "AUST.exe").read_bytes(), b"NEW-VERSION")
        self.assertTrue(install.read_install_marker())
        self.assertEqual(self.shortcuts, [])

    def test_refresh_existing_preserves_config_and_backs_up_old(self):
        installed_dir = Path(self.tmp) / "old-install"
        installed_dir.mkdir()
        installed_exe = installed_dir / "AUST.exe"
        installed_exe.write_bytes(b"OLD-INSTALLED")
        (installed_dir / "config.json").write_text(json.dumps({
            "username": "keepme", "auto_start": True,
            "auto_start_silent": False,
        }), encoding="utf-8")
        src, src_exe = self._make_source("downloaded-newer")
        result = install.refresh_existing_install(
            str(src_exe), str(installed_exe), "9.9.9", create_shortcut=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(installed_exe.read_bytes(), b"NEW-VERSION")
        self.assertEqual((installed_dir / "AUST.exe.bak").read_bytes(),
                         b"OLD-INSTALLED")
        preserved = json.loads((installed_dir / "config.json").read_text(
            encoding="utf-8"))
        self.assertEqual(preserved["username"], "keepme")
        marker = install.read_install_marker()
        self.assertEqual(marker["version"], "9.9.9")
        self.assertEqual(self.autos, [(str(installed_exe), str(installed_exe))])
        self.assertEqual(self.shortcuts, [str(installed_exe)])

    def test_installed_copy_resolution_and_launch_command(self):
        installed_dir = Path(self.tmp) / "install"
        installed_dir.mkdir()
        installed_exe = installed_dir / "AUST.exe"
        installed_exe.write_bytes(b"NEW")
        other = Path(self.tmp) / "download" / "AUST校园网自动登录-v9.exe"
        other.parent.mkdir()
        other.write_bytes(b"NEW")
        install.write_install_marker(
            str(installed_dir), str(installed_exe), "9.9.9")
        found, marker = install.installed_copy_for_current(str(other))
        self.assertEqual(os.path.normcase(found),
                         os.path.normcase(str(installed_exe)))
        self.assertEqual(marker["version"], "9.9.9")
        found_same, _ = install.installed_copy_for_current(str(installed_exe))
        self.assertIsNone(found_same)
        self.assertEqual(
            login._get_launch_command(silent=True, exe_path=str(installed_exe)),
            f'"{installed_exe}" --silent')
        self.assertEqual(
            login._get_launch_command(silent=False, exe_path=str(installed_exe)),
            f'"{installed_exe}"')

    def test_warns_when_existing_install_is_on_removable_drive(self):
        installed_dir = Path(self.tmp) / "install"
        installed_dir.mkdir()
        installed_exe = installed_dir / "AUST.exe"
        installed_exe.write_bytes(b"NEW")
        install.write_install_marker(
            str(installed_dir), str(installed_exe), "2.8.0")
        with mock.patch.object(install, "_install_drive_type", return_value=2):
            warn = install.install_location_warning(str(installed_exe))
        self.assertIn("移动磁盘", warn)
        with mock.patch.object(install, "_install_drive_type", return_value=3):
            self.assertEqual(
                install.install_location_warning(str(installed_exe)), "")


class AutoStartRepairTests(unittest.TestCase):
    def test_startup_approval_binary(self):
        self.assertTrue(login._startup_approval_disabled(b"\x03" + b"\x00" * 11))
        self.assertFalse(login._startup_approval_disabled(b"\x02" + b"\x00" * 11))
        self.assertFalse(login._startup_approval_disabled(None))

    def test_ensure_repairs_missing_run_entry(self):
        exe = r"C:\Users\demo\AppData\Local\Programs\AUST校园网自动登录\AUST.exe"
        calls = []
        with mock.patch.object(login, "_SYSTEM", "Windows"), \
                mock.patch.object(login, "_read_run_command_windows", return_value=""), \
                mock.patch.object(login, "_startup_approved_value_windows", return_value=None), \
                mock.patch.object(login, "set_auto_start",
                                  side_effect=lambda *a, **k: calls.append((a, k)) or True), \
                mock.patch.object(login, "is_auto_start_enabled", return_value=True), \
                mock.patch.object(login, "is_auto_start_silent", return_value=True):
            result = login.ensure_auto_start(exe, True, True)
        self.assertTrue(result["repaired"])
        self.assertTrue(result["enabled"])
        self.assertEqual(calls[0][0][0], True)
        self.assertEqual(calls[0][1]["exe_path"], exe)
        self.assertEqual(calls[0][1]["silent"], True)

    def test_ensure_does_not_override_windows_disabled(self):
        exe = r"C:\AUST\AUST.exe"
        calls = []
        with mock.patch.object(login, "_SYSTEM", "Windows"), \
                mock.patch.object(
                    login, "_read_run_command_windows",
                    return_value=f'"{exe}" --silent'), \
                mock.patch.object(
                    login, "_startup_approved_value_windows",
                    return_value=b"\x03" + b"\x00" * 11), \
                mock.patch.object(login, "set_auto_start",
                                  side_effect=lambda *a, **k: calls.append((a, k))):
            result = login.ensure_auto_start(exe, True, True)
        self.assertTrue(result["windows_disabled"])
        self.assertFalse(result["repaired"])
        self.assertFalse(result["enabled"])
        self.assertEqual(calls, [])

    def test_ensure_repairs_stale_path(self):
        exe = r"C:\New\AUST.exe"
        calls = []
        with mock.patch.object(login, "_SYSTEM", "Windows"), \
                mock.patch.object(
                    login, "_read_run_command_windows",
                    return_value='"C:\\Old\\AUST.exe"'), \
                mock.patch.object(login, "_startup_approved_value_windows", return_value=None), \
                mock.patch.object(login, "set_auto_start",
                                  side_effect=lambda *a, **k: calls.append((a, k)) or True), \
                mock.patch.object(login, "is_auto_start_enabled", return_value=True), \
                mock.patch.object(login, "is_auto_start_silent", return_value=False):
            result = login.ensure_auto_start(exe, False, False)
        self.assertTrue(result["repaired"])
        self.assertEqual(calls[0][1]["exe_path"], exe)
        self.assertFalse(calls[0][1]["silent"])

    def test_migration_respects_windows_disabled(self):
        with mock.patch.object(login, "is_auto_start_enabled", return_value=False), \
                mock.patch.object(login, "is_auto_start_silent", return_value=True), \
                mock.patch.object(login, "is_auto_start_disabled", return_value=True), \
                mock.patch.object(login, "set_auto_start") as setter:
            result = install._migrate_auto_start(r"D:\AUST\AUST.exe", r"C:\old\AUST.exe")
        self.assertTrue(result["windows_disabled"])
        self.assertFalse(result["enabled"])
        setter.assert_not_called()


class FirstRunDispatchTests(unittest.TestCase):
    def test_current_installed_copy_runs_normally(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "AUST.exe"
            exe.write_bytes(b"INSTALLED")
            marker = Path(tmp) / "install.json"
            old_marker = install.INSTALL_MARKER_FILE
            install.INSTALL_MARKER_FILE = str(marker)
            self.addCleanup(
                lambda: setattr(install, "INSTALL_MARKER_FILE", old_marker))
            install.write_install_marker(tmp, str(exe), "2.8.0")
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(exe)):
                decision = app_main._prepare_install(Namespace(silent=False))
            self.assertEqual(decision, "run")
            self.assertEqual(
                install.read_install_marker()["version"], APP_VERSION)

    def test_newer_installer_updates_existing_then_launches(self):
        with tempfile.TemporaryDirectory() as tmp:
            installed = Path(tmp) / "install" / "AUST.exe"
            current = Path(tmp) / "download" / "AUST.exe"
            installed.parent.mkdir()
            current.parent.mkdir()
            installed.write_bytes(b"OLD")
            current.write_bytes(b"NEW")
            marker = Path(tmp) / "install.json"
            old_marker = install.INSTALL_MARKER_FILE
            install.INSTALL_MARKER_FILE = str(marker)
            self.addCleanup(
                lambda: setattr(install, "INSTALL_MARKER_FILE", old_marker))
            install.write_install_marker(
                str(installed.parent), str(installed), "2.7.7")
            calls = []
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(current)), \
                    mock.patch.object(
                        install, "refresh_existing_install",
                        side_effect=lambda src, dst, ver, **kw: (
                            calls.append(("refresh", src, dst, ver))
                            or {"ok": True})), \
                    mock.patch.object(
                        install, "launch_installed",
                        side_effect=lambda exe, silent=False: calls.append(
                            ("launch", exe, silent))):
                decision = app_main._prepare_install(Namespace(silent=False))
            self.assertEqual(decision, "exit")
            self.assertEqual(calls[0][0], "refresh")
            self.assertEqual(os.path.normcase(calls[0][2]),
                             os.path.normcase(str(installed)))
            self.assertEqual(os.path.normcase(calls[1][1]),
                             os.path.normcase(str(installed)))

    def test_fresh_install_uses_dialog_and_launches(self):
        with tempfile.TemporaryDirectory() as tmp:
            current = Path(tmp) / "download" / "AUST.exe"
            current.parent.mkdir()
            current.write_bytes(b"INSTALLER")
            target = Path(tmp) / "D" / "AUST.exe"
            target.parent.mkdir()
            target.write_bytes(b"INSTALLED")
            marker = Path(tmp) / "install.json"
            old_marker = install.INSTALL_MARKER_FILE
            install.INSTALL_MARKER_FILE = str(marker)
            self.addCleanup(
                lambda: setattr(install, "INSTALL_MARKER_FILE", old_marker))
            calls = []
            import ui.install_dialog as install_dialog
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(current)), \
                    mock.patch.object(
                        install_dialog, "run_install_dialog",
                        side_effect=lambda src, ver: (
                            calls.append(("dialog", src, ver))
                            or {"ok": True, "executable": str(target)})), \
                    mock.patch.object(
                        install, "launch_installed",
                        side_effect=lambda exe, silent=False: calls.append(
                            ("launch", exe, silent))):
                decision = app_main._prepare_install(Namespace(silent=False))
            self.assertEqual(decision, "exit")
            self.assertEqual(calls[0][0], "dialog")
            self.assertEqual(calls[1][0], "launch")
            self.assertTrue(calls[1][2] is False)


if __name__ == "__main__":
    unittest.main()

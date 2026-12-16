"""动画节拍辅助测试：目标帧率与刷新率边界；不依赖真实显示器。"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "src"))

from ui import fx_pacing  # noqa: E402


class FxPacingTests(unittest.TestCase):
    def test_target_matches_display_refresh(self):
        for hz, expected in ((60, 60), (120, 120), (144, 144), (240, 240)):
            with mock.patch.object(fx_pacing, "display_refresh_rate", return_value=hz):
                self.assertEqual(fx_pacing.target_fps_for_display(), expected)

    def test_target_clamped_to_floor_and_cap(self):
        with mock.patch.object(fx_pacing, "display_refresh_rate", return_value=30):
            self.assertEqual(fx_pacing.target_fps_for_display(), 60)
        with mock.patch.object(fx_pacing, "display_refresh_rate", return_value=480):
            self.assertEqual(fx_pacing.target_fps_for_display(), 240)
        with mock.patch.object(fx_pacing, "display_refresh_rate", return_value=144):
            self.assertEqual(fx_pacing.target_fps_for_display(cap=120), 120)

    def test_refresh_rate_defaults_on_non_windows(self):
        with mock.patch.object(fx_pacing.os, "name", "posix"):
            self.assertEqual(fx_pacing.display_refresh_rate(default=75), 75)

    def test_timer_resolution_release_without_acquire_is_safe(self):
        timer = fx_pacing.TimerResolution()
        timer.release()
        self.assertFalse(timer.active)

    @unittest.skipUnless(os.name == "nt", "Windows timer resolution only")
    def test_timer_resolution_acquire_and_release(self):
        timer = fx_pacing.TimerResolution()
        self.assertTrue(timer.acquire())
        self.assertTrue(timer.active)
        timer.release()
        self.assertFalse(timer.active)
        timer.release()
        self.assertFalse(timer.active)


if __name__ == "__main__":
    unittest.main()

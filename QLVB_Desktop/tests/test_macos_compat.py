import os
import py_compile
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

import core.browser as browser_mod
import core.platform_utils as platform_utils
import gui


class TestMacOSCompatDesktop(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="qlvb_mac_test_")

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_platform_utils_darwin_and_windows(self):
        with patch.object(platform_utils.sys, "platform", "darwin"):
            self.assertTrue(platform_utils.is_macos())
            self.assertFalse(platform_utils.is_windows())
            self.assertEqual(platform_utils.get_ui_font_family(), "Helvetica Neue")

            with patch.object(platform_utils.sys, "frozen", True, create=True), \
                 patch("core.platform_utils.os.path.expanduser", return_value=self.test_dir):
                app_dir = platform_utils.get_app_data_dir("QLVB_SCE_Desktop", "/fallback")
                dl_dir = platform_utils.get_default_downloads_dir("/fallback_dl")
                self.assertEqual(app_dir, os.path.join(self.test_dir, "Library", "Application Support", "QLVB_SCE_Desktop"))
                self.assertTrue(os.path.isdir(app_dir))
                self.assertEqual(dl_dir, os.path.join(self.test_dir, "Downloads", "QLVB_Downloads"))

            sample_file = os.path.join(self.test_dir, "doc.txt")
            with open(sample_file, "w", encoding="utf-8") as f:
                f.write("ok")
            with patch("core.platform_utils.subprocess.Popen") as mock_popen:
                self.assertTrue(platform_utils.open_path_in_os(sample_file))
                mock_popen.assert_called_once()
                self.assertEqual(mock_popen.call_args[0][0], ["open", sample_file])

        with patch.object(platform_utils.sys, "platform", "win32"):
            self.assertFalse(platform_utils.is_macos())
            self.assertTrue(platform_utils.is_windows())
            self.assertEqual(platform_utils.get_ui_font_family(), "Segoe UI")
            with patch("core.platform_utils.os.startfile", create=True) as mock_startfile:
                self.assertTrue(platform_utils.open_path_in_os(sample_file))
                mock_startfile.assert_called_once_with(sample_file)

    def test_browser_controller_cdp_hide_and_show_on_macos(self):
        ctrl = browser_mod.BrowserController()
        try:
            mock_page = MagicMock()
            mock_page.is_closed.return_value = False
            mock_page.url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"

            mock_cdp = MagicMock()
            mock_cdp.send.side_effect = [
                {"windowId": 42, "bounds": {"windowState": "normal"}},
                {},
                {"windowId": 42, "bounds": {"windowState": "minimized"}},
                {},
            ]
            mock_ctx = MagicMock()
            mock_ctx.pages = [mock_page]
            mock_ctx.new_cdp_session.return_value = mock_cdp

            ctrl.context = mock_ctx
            ctrl.page = mock_page
            ctrl._context_closed = False

            with patch.object(browser_mod, "WINDOWS_API_AVAILABLE", False), \
                 patch.object(browser_mod.sys, "platform", "darwin"), \
                 patch.object(ctrl, "fit_login_popup", return_value=True), \
                 patch.object(ctrl, "_macos_activate_browser"):
                ctrl.hide_browser()
                ctrl.show_browser(as_popup=True)

            bounds_calls = [
                call_args[0][1]["bounds"]["windowState"]
                for call_args in mock_cdp.send.call_args_list
                if call_args[0][0] == "Browser.setWindowBounds"
            ]
            self.assertEqual(bounds_calls, ["minimized", "normal"])
        finally:
            ctrl.close()

    def test_gui_apply_window_icon_skips_iconbitmap_on_macos(self):
        fake_win = MagicMock()
        fake_photo = MagicMock()
        ico_file = os.path.join(self.test_dir, "app_icon.ico")
        with open(ico_file, "wb") as f:
            f.write(b"ICO")

        with patch.object(gui.sys, "platform", "darwin"):
            gui.apply_window_icon(fake_win, ico_path=ico_file, photo_icon=fake_photo)

        fake_win.iconbitmap.assert_not_called()
        fake_win.iconphoto.assert_called_once_with(True, fake_photo)

    def test_build_macos_script_compiles(self):
        build_script = os.path.join(CURRENT_DIR, "build_macos.py")
        self.assertTrue(os.path.exists(build_script))
        compiled = py_compile.compile(build_script, doraise=True)
        self.assertTrue(bool(compiled))


if __name__ == "__main__":
    unittest.main()

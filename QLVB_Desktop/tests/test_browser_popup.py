import os
import sys
import json
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

import core.browser as browser_mod
from core.browser import (
    BrowserController,
    get_browser_pids,
    find_browser_hwnds,
    find_auxiliary_browser_hwnds,
    ensure_silent_download_preferences,
    center_and_popup_hwnds,
    hide_browser_hwnds,
    _is_main_browser_window,
    WINDOWS_API_AVAILABLE
)


class TestBrowserPopupAndHide(unittest.TestCase):

    def test_pids_and_hwnds_graceful(self):
        """Kiểm tra các hàm tìm PID và HWND không gây lỗi runtime."""
        pids = get_browser_pids("~/.qlvb_project_profile")
        self.assertIsInstance(pids, set)

        hwnds = find_browser_hwnds("~/.qlvb_project_profile")
        self.assertIsInstance(hwnds, list)

    def test_popup_and_hide_hwnds_empty(self):
        """Kiểm tra gọi hide và popup với danh sách rỗng không gây ngoại lệ."""
        center_and_popup_hwnds([])
        hide_browser_hwnds([])
        # Với HWND giả lập không hợp lệ
        center_and_popup_hwnds([99999999])
        hide_browser_hwnds([99999999])

    def test_browser_controller_toggle_state(self):
        """Kiểm tra toggle_browser() chuyển trạng thái is_hidden chính xác."""
        ctrl = BrowserController()
        try:
            self.assertFalse(ctrl.is_hidden)
            # Giả lập hide_browser
            ctrl.hide_browser()
            self.assertTrue(ctrl.is_hidden)

            # Toggle khi đang ẩn -> chuyển thành hiện (is_hidden = False)
            ctrl.toggle_browser()
            self.assertFalse(ctrl.is_hidden)

            # Toggle khi đang hiện -> chuyển thành ẩn (is_hidden = True)
            ctrl.toggle_browser()
            self.assertTrue(ctrl.is_hidden)
        finally:
            ctrl.close()

    def test_is_logged_in_logic(self):
        """Kiểm tra logic nhận biết trạng thái đăng nhập qua mock page."""
        ctrl = BrowserController()
        try:
            # 1. Page trên domain khác -> False
            mock_page1 = MagicMock()
            mock_page1.url = "https://google.com"
            ctrl._get_current_page_impl = MagicMock(return_value=mock_page1)
            self.assertFalse(ctrl._is_logged_in_impl())

            # 2. Page có chứa dangnhap / sso -> False
            mock_page2 = MagicMock()
            mock_page2.url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/dangnhap"
            ctrl._get_current_page_impl = MagicMock(return_value=mock_page2)
            self.assertFalse(ctrl._is_logged_in_impl())

            # 3. Page có input password hiển thị -> False
            mock_page3 = MagicMock()
            mock_page3.url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"
            mock_page3.locator.return_value.count.return_value = 1
            ctrl._get_current_page_impl = MagicMock(return_value=mock_page3)
            self.assertFalse(ctrl._is_logged_in_impl())

            # 4. Page trên QLVB, không có mật khẩu, không hết hạn -> True (đã đăng nhập)
            mock_page4 = MagicMock()
            mock_page4.url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"
            mock_page4.locator.return_value.count.return_value = 0
            mock_page4.evaluate.return_value = False
            ctrl._get_current_page_impl = MagicMock(return_value=mock_page4)
            self.assertTrue(ctrl._is_logged_in_impl())
        finally:
            ctrl.close()

    def test_find_browser_hwnds_never_grabs_unrelated_windows(self):
        """Khi profile_dir/instance_tag không có tiến trình khớp, phải trả về [] chứ không lấy nhầm Chrome khác."""
        hwnds = find_browser_hwnds(
            profile_dir="/nonexistent_qlvb_profile_xyz",
            instance_tag="nonexistent_tag_999"
        )
        self.assertEqual(hwnds, [])

    def test_hide_guard_event_lifecycle(self):
        """Hide-guard phải bật khi hide_browser(), tắt khi show_browser() và dừng khi close()."""
        ctrl = BrowserController()
        try:
            self.assertFalse(ctrl._hide_guard_event.is_set())
            ctrl.hide_browser()
            self.assertTrue(ctrl.is_hidden)
            self.assertTrue(ctrl._hide_guard_event.is_set())

            ctrl.show_browser(as_popup=True)
            self.assertFalse(ctrl.is_hidden)
            self.assertFalse(ctrl._hide_guard_event.is_set())
        finally:
            ctrl.close()
        self.assertTrue(ctrl._stop_guard)

    def test_is_alive_and_reset_when_context_closed(self):
        """Khi toàn bộ tab/context bị đóng, is_alive() phải trả về False, reset context về None và is_logged_in() không crash."""
        ctrl = BrowserController()
        try:
            closed_page = MagicMock()
            closed_page.is_closed.return_value = True
            mock_ctx = MagicMock()
            mock_ctx.pages = [closed_page]
            ctrl.context = mock_ctx
            ctrl._context_closed = False

            self.assertFalse(ctrl.is_alive())
            self.assertIsNone(ctrl.context)
            self.assertTrue(ctrl._context_closed)
            self.assertFalse(ctrl.is_logged_in())
        finally:
            ctrl.close()

    def test_wait_for_login_returns_false_immediately_when_closed(self):
        """Khi trình duyệt bị đóng, wait_for_login phải thoát ngay trả về False."""
        import time as _time
        ctrl = BrowserController()
        try:
            ctrl.is_alive = MagicMock(return_value=False)
            t0 = _time.time()
            ok = ctrl.wait_for_login(timeout=30.0, poll_interval=0.05)
            elapsed = _time.time() - t0
            self.assertFalse(ok)
            self.assertLess(elapsed, 1.0)
        finally:
            ctrl.close()

    def test_login_watcher_invokes_on_closed_when_browser_closed(self):
        """start_login_watcher phải gọi on_closed khi người dùng đóng cửa sổ Chrome."""
        import threading as _threading
        ctrl = BrowserController()
        try:
            ctrl.is_alive = MagicMock(return_value=False)
            closed_event = _threading.Event()
            t = ctrl.start_login_watcher(on_closed=closed_event.set)
            t.join(timeout=2.0)
            self.assertTrue(closed_event.is_set())
        finally:
            ctrl.close()

    def test_apply_window_icon_helper_importable(self):
        """Kiểm tra helper đặt icon Windows Taskbar và file app_icon.ico tồn tại hợp lệ."""
        import gui
        self.assertTrue(callable(gui._set_windows_app_id))
        self.assertTrue(callable(gui.apply_window_icon))
        ico_path = os.path.join(CURRENT_DIR, "app_icon.ico")
        self.assertTrue(os.path.exists(ico_path))

    def test_is_main_browser_window_filtering(self):
        """Chỉ chấp nhận Chrome_WidgetWin_1 không có owner, có WS_CAPTION | WS_SYSMENU, không WS_EX_NOACTIVATE và có tiêu đề."""
        if not WINDOWS_API_AVAILABLE:
            self.skipTest("Không khả dụng trên hệ điều hành khác Windows")

        valid_style = browser_mod.WS_CAPTION | browser_mod.WS_SYSMENU

        with patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod.user32, "GetWindow", return_value=0), \
             patch.object(browser_mod, "_get_window_style", return_value=valid_style), \
             patch.object(browser_mod, "_get_window_exstyle", return_value=0), \
             patch.object(browser_mod, "_get_window_class", return_value="Chrome_WidgetWin_1"), \
             patch.object(browser_mod, "_get_window_title", return_value="Hệ thống Quản lý văn bản - Chrome"):
            self.assertTrue(_is_main_browser_window(101))

        # Từ chối Chrome_WidgetWin_0 (cửa sổ ẩn nội bộ của Chrome)
        with patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod.user32, "GetWindow", return_value=0), \
             patch.object(browser_mod, "_get_window_style", return_value=valid_style), \
             patch.object(browser_mod, "_get_window_exstyle", return_value=0), \
             patch.object(browser_mod, "_get_window_class", return_value="Chrome_WidgetWin_0"), \
             patch.object(browser_mod, "_get_window_title", return_value="Chrome"):
            self.assertFalse(_is_main_browser_window(102))

        # Từ chối cửa sổ rỗng tiêu đề
        with patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod.user32, "GetWindow", return_value=0), \
             patch.object(browser_mod, "_get_window_style", return_value=valid_style), \
             patch.object(browser_mod, "_get_window_exstyle", return_value=0), \
             patch.object(browser_mod, "_get_window_class", return_value="Chrome_WidgetWin_1"), \
             patch.object(browser_mod, "_get_window_title", return_value="   "):
            self.assertFalse(_is_main_browser_window(103))

        # Từ chối cửa sổ con/owned (GW_OWNER != 0)
        with patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod.user32, "GetWindow", return_value=99), \
             patch.object(browser_mod, "_get_window_style", return_value=valid_style), \
             patch.object(browser_mod, "_get_window_exstyle", return_value=0), \
             patch.object(browser_mod, "_get_window_class", return_value="Chrome_WidgetWin_1"), \
             patch.object(browser_mod, "_get_window_title", return_value="Popup"):
            self.assertFalse(_is_main_browser_window(104))

        # Từ chối cửa sổ không có thanh tiêu đề WS_CAPTION
        with patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod.user32, "GetWindow", return_value=0), \
             patch.object(browser_mod, "_get_window_style", return_value=0), \
             patch.object(browser_mod, "_get_window_exstyle", return_value=0), \
             patch.object(browser_mod, "_get_window_class", return_value="Chrome_WidgetWin_1"), \
             patch.object(browser_mod, "_get_window_title", return_value="Popup"):
            self.assertFalse(_is_main_browser_window(105))

        # Từ chối cửa sổ chỉ có WS_CAPTION nhưng thiếu WS_SYSMENU
        with patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod.user32, "GetWindow", return_value=0), \
             patch.object(browser_mod, "_get_window_style", return_value=browser_mod.WS_CAPTION), \
             patch.object(browser_mod, "_get_window_exstyle", return_value=0), \
             patch.object(browser_mod, "_get_window_class", return_value="Chrome_WidgetWin_1"), \
             patch.object(browser_mod, "_get_window_title", return_value="Popup"):
            self.assertFalse(_is_main_browser_window(106))

        # Từ chối cửa sổ có cờ WS_EX_NOACTIVATE
        with patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod.user32, "GetWindow", return_value=0), \
             patch.object(browser_mod, "_get_window_style", return_value=valid_style), \
             patch.object(browser_mod, "_get_window_exstyle", return_value=browser_mod.WS_EX_NOACTIVATE), \
             patch.object(browser_mod, "_get_window_class", return_value="Chrome_WidgetWin_1"), \
             patch.object(browser_mod, "_get_window_title", return_value="Popup"):
            self.assertFalse(_is_main_browser_window(107))

    def test_center_and_popup_hwnds_only_shows_single_primary_window(self):
        """center_and_popup_hwnds chỉ được phép hiện tối đa 1 cửa sổ chính đầu tiên và bỏ qua cửa sổ phụ."""
        if not WINDOWS_API_AVAILABLE:
            self.skipTest("Không khả dụng trên hệ điều hành khác Windows")

        with patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod, "_is_main_browser_window", side_effect=lambda h: h in (101, 202)), \
             patch.object(browser_mod, "_get_work_area", return_value=(0, 0, 1920, 1040)), \
             patch.object(browser_mod, "_restore_taskbar_style") as mock_restore, \
             patch.object(browser_mod.user32, "ShowWindow") as mock_show, \
             patch.object(browser_mod.user32, "SetWindowPos") as mock_setpos, \
             patch.object(browser_mod.user32, "SetForegroundWindow") as mock_fg:
            center_and_popup_hwnds([999, 101, 202], width=560, height=740)
            self.assertEqual(mock_restore.call_count, 1)
            mock_restore.assert_called_once_with(101)
            mock_setpos.assert_called_once()
            mock_fg.assert_called_once_with(101)
            self.assertTrue(all(call.args[0] == 101 for call in mock_show.call_args_list))

    def test_fit_login_popup_impl_resizes_via_cdp_and_handles_non_login(self):
        """_fit_login_popup_impl phải tính đúng kích thước DIP và gọi Browser.setWindowBounds qua CDP."""
        ctrl = BrowserController()
        try:
            mock_page = MagicMock()
            mock_page.is_closed.return_value = False
            mock_page.evaluate.return_value = {
                "boxW": 470,
                "boxH": 560,
                "chromeW": 16,
                "chromeH": 88,
                "availLeft": 0,
                "availTop": 0,
                "availW": 1920,
                "availH": 1032,
            }
            mock_cdp = MagicMock()
            mock_cdp.send.side_effect = [
                {"windowId": 42, "bounds": {"windowState": "maximized"}},
                {},
                {}
            ]
            mock_ctx = MagicMock()
            mock_ctx.pages = [mock_page]
            mock_ctx.new_cdp_session.return_value = mock_cdp

            ctrl.context = mock_ctx
            ctrl.page = mock_page
            ctrl._context_closed = False

            ok = ctrl._fit_login_popup_impl()
            self.assertTrue(ok)
            expected_w = 470 + 36 + 16  # 522
            expected_h = 560 + 32 + 88  # 680
            expected_left = (1920 - expected_w) // 2
            expected_top = (1032 - expected_h) // 2
            mock_cdp.send.assert_any_call("Browser.getWindowForTarget")
            mock_cdp.send.assert_any_call("Browser.setWindowBounds", {
                "windowId": 42,
                "bounds": {
                    "left": expected_left,
                    "top": expected_top,
                    "width": expected_w,
                    "height": expected_h,
                    "windowState": "normal"
                }
            })
            mock_cdp.detach.assert_called_once()

            # Khi không ở trang đăng nhập (evaluate trả về None) -> trả về False sạch sẽ
            mock_page.evaluate.return_value = None
            mock_cdp.reset_mock()
            self.assertFalse(ctrl._fit_login_popup_impl())
            mock_cdp.send.assert_not_called()
        finally:
            ctrl.close()

    def test_start_login_watcher_deduplicates_concurrent_calls(self):
        """Gọi start_login_watcher liên tiếp khi đang theo dõi không được tạo thêm luồng trùng."""
        import threading as _threading
        ctrl = BrowserController()
        try:
            gate = _threading.Event()
            ctrl.is_alive = MagicMock(return_value=True)
            ctrl.is_logged_in = MagicMock(side_effect=lambda: (gate.wait(timeout=2.0), True)[1])
            ctrl.show_browser = MagicMock()
            ctrl.hide_browser = MagicMock()

            t1 = ctrl.start_login_watcher()
            t2 = ctrl.start_login_watcher()
            self.assertIs(t1, t2)
            gate.set()
            t1.join(timeout=3.0)
        finally:
            ctrl.close()

    def test_ensure_silent_download_preferences_merges_chrome_and_edge_keys(self):
        """Phải ghi cấu hình tắt prompt/hub/QuickView/SafeBrowsing cho Default & Profile 1 mà vẫn giữ nguyên các khóa khác."""
        tmp_prof = tempfile.mkdtemp(prefix="qlvb_prefs_")
        try:
            default_dir = os.path.join(tmp_prof, "Default")
            profile1_dir = os.path.join(tmp_prof, "Profile 1")
            os.makedirs(default_dir, exist_ok=True)
            os.makedirs(profile1_dir, exist_ok=True)

            with open(os.path.join(default_dir, "Preferences"), "w", encoding="utf-8") as f:
                json.dump({
                    "intl": {"accept_languages": "vi,en"},
                    "browser": {"show_toolbar": True},
                    "profile": {"name": "QLVB", "default_content_setting_values": {"notifications": 2}},
                }, f)

            ok = ensure_silent_download_preferences(tmp_prof)
            self.assertTrue(ok)

            for sub in (default_dir, profile1_dir):
                with open(os.path.join(sub, "Preferences"), "r", encoding="utf-8") as f:
                    prefs = json.load(f)
                self.assertFalse(prefs["download"]["prompt_for_download"])
                self.assertFalse(prefs["download"]["bubble_enabled"])
                self.assertFalse(prefs["download_bubble"]["partial_view_enabled"])
                self.assertFalse(prefs["browser"]["show_hub_popup_on_download_start"])
                self.assertFalse(prefs["edge"]["quick_view_office_files_enabled"])
                self.assertTrue(prefs["plugins"]["always_open_pdf_externally"])
                self.assertFalse(prefs["safebrowsing"]["enabled"])
                self.assertEqual(prefs["profile"]["default_content_setting_values"]["automatic_downloads"], 1)

            with open(os.path.join(default_dir, "Preferences"), "r", encoding="utf-8") as f:
                default_prefs = json.load(f)
            self.assertEqual(default_prefs["intl"]["accept_languages"], "vi,en")
            self.assertTrue(default_prefs["browser"]["show_toolbar"])
            self.assertEqual(default_prefs["profile"]["default_content_setting_values"]["notifications"], 2)
        finally:
            shutil.rmtree(tmp_prof, ignore_errors=True)

    def test_find_auxiliary_browser_hwnds_safety(self):
        """find_auxiliary_browser_hwnds phải trả về [] khi không khớp PID, và chỉ bắt popup phụ hiển thị đúng PID."""
        self.assertEqual(find_auxiliary_browser_hwnds("/nonexistent_qlvb_prof", instance_tag="no_tag"), [])

        if not WINDOWS_API_AVAILABLE:
            self.skipTest("Không khả dụng trên hệ điều hành khác Windows")

        # Giả lập 4 cửa sổ:
        # 201: main window (bỏ qua)
        # 202: Chrome_WidgetWin_0 nội bộ (bỏ qua)
        # 203: Chrome_WidgetWin_1 popup phụ visible thuộc PID 5555 (phải bắt)
        # 204: Chrome_WidgetWin_1 popup thuộc PID khác 9999 (bỏ qua)
        pid_map = {201: 5555, 202: 5555, 203: 5555, 204: 9999}
        cls_map = {
            201: "Chrome_WidgetWin_1",
            202: "Chrome_WidgetWin_0",
            203: "Chrome_WidgetWin_1",
            204: "Chrome_WidgetWin_1",
        }

        def _fake_enum(cb, _lparam):
            for h in (201, 202, 203, 204):
                cb(h, 0)
            return 1

        def _fake_get_pid(hwnd, ptr):
            # ctypes.byref(pid) -> ptr._obj holds wintypes.DWORD
            ptr._obj.value = pid_map.get(hwnd, 0)
            return 1

        with patch.object(browser_mod, "get_browser_pids", return_value={5555}), \
             patch.object(browser_mod.user32, "EnumWindows", side_effect=_fake_enum), \
             patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod.user32, "IsWindowVisible", return_value=1), \
             patch.object(browser_mod, "_get_window_class", side_effect=lambda h: cls_map[h]), \
             patch.object(browser_mod, "_is_main_browser_window", side_effect=lambda h: h == 201), \
             patch.object(browser_mod.user32, "GetWindowThreadProcessId", side_effect=_fake_get_pid):
            found = find_auxiliary_browser_hwnds("~/.qlvb_project_profile", instance_tag="tag_5555")
            self.assertEqual(found, [203])

    def test_hide_browser_hwnds_moves_offscreen(self):
        """hide_browser_hwnds phải đẩy cửa sổ ra ngoài màn hình (-32000, -32000) và không đặt cờ SWP_NOMOVE."""
        if not WINDOWS_API_AVAILABLE:
            self.skipTest("Không khả dụng trên hệ điều hành khác Windows")

        with patch.object(browser_mod.user32, "IsWindow", return_value=1), \
             patch.object(browser_mod.user32, "ShowWindow") as mock_show, \
             patch.object(browser_mod, "_get_window_exstyle", return_value=browser_mod.WS_EX_APPWINDOW), \
             patch.object(browser_mod, "_set_window_exstyle") as mock_set_ex, \
             patch.object(browser_mod.user32, "SetWindowPos") as mock_setpos:
            hide_browser_hwnds([301])
            self.assertTrue(mock_show.called)
            mock_set_ex.assert_called_once()
            mock_setpos.assert_called_once()
            args = mock_setpos.call_args.args
            self.assertEqual(args[0], 301)
            self.assertEqual(args[2], -32000)
            self.assertEqual(args[3], -32000)
            flags = args[6]
            self.assertEqual(flags & browser_mod.SWP_NOMOVE, 0)
            self.assertNotEqual(flags & browser_mod.SWP_HIDEWINDOW, 0)


if __name__ == "__main__":
    unittest.main()

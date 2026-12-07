import os
import sys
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
        import web_agent
        self.assertTrue(callable(gui._set_windows_app_id))
        self.assertTrue(callable(gui.apply_window_icon))
        self.assertTrue(callable(web_agent._set_windows_app_id))
        self.assertTrue(callable(web_agent.apply_window_icon))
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


if __name__ == "__main__":
    unittest.main()

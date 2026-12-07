import os
import sys
import unittest
from unittest.mock import MagicMock, patch

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.search import SearchEngine


class _FakeInputLocator:
    def __init__(self, raise_on_fill: bool = False):
        self.raise_on_fill = raise_on_fill
        self.value = ""
        self.click_called = False

    def count(self):
        return 1

    def click(self, *args, **kwargs):
        self.click_called = True
        raise AssertionError("fill_input không được gọi loc.click() làm treo 30s")

    def fill(self, val, *args, **kwargs):
        if self.raise_on_fill:
            raise TimeoutError("Element obscured in hidden popup")
        self.value = str(val)

    def evaluate(self, script, arg=None):
        if "el.value || ''" in script:
            return self.value
        if "el.value = val" in script and arg is not None:
            self.value = str(arg)
        elif "el.value = ''" in script:
            self.value = ""
        return self.value

    def press(self, *args, **kwargs):
        pass


class TestSearchReliability(unittest.TestCase):

    def test_fill_input_uses_js_when_fill_times_out_and_never_clicks(self):
        """fill_input phải điền được giá trị qua JS ngay cả khi loc.fill() timeout và tuyệt đối không gọi loc.click()."""
        fake_loc = _FakeInputLocator(raise_on_fill=True)
        loc_wrapper = MagicMock()
        loc_wrapper.first = fake_loc

        page = MagicMock()
        page.frames = []
        page.locator.return_value = loc_wrapper

        se = SearchEngine(page=page)
        ok = se.fill_input("#txt_trichyeu", "C3-1")

        self.assertTrue(ok)
        self.assertFalse(fake_loc.click_called)
        self.assertEqual(fake_loc.value, "C3-1")

    def test_fill_search_form_raises_when_keyword_cannot_be_filled(self):
        """Nếu không điền được từ khóa tìm kiếm, fill_search_form phải báo lỗi thay vì tìm rỗng cả kho 17.708 văn bản."""
        page = MagicMock()
        page.title.return_value = "Tra cứu văn bản"
        page.url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"
        page.frames = []

        se = SearchEngine(page=page)
        se.fill_input = MagicMock(side_effect=[False, True, True, True, True])

        with self.assertRaises(RuntimeError) as ctx:
            se.fill_search_form(keyword="C3-1")

        self.assertIn("Trích yếu", str(ctx.exception))

    def test_wait_for_search_results_waits_past_stale_table_until_fresh_ajax(self):
        """wait_for_search_results không được trả về sớm khi DOM cũ (17708 VB) còn gắn data-qlvb-stale='1'."""
        page = MagicMock()
        page.frames = []

        # Poll 1: bảng cũ (17708 VB, stillStale=True)
        # Poll 2: đang loading (loading=True, stillStale=True)
        # Poll 3: AJAX thay thế DOM xong (loading=False, stillStale=False, 70 VB)
        states = [
            {"loading": False, "stillStale": True, "rowCount": 100, "hasNoData": False, "curTotal": 17708, "curSig": "100|old"},
            {"loading": True, "stillStale": True, "rowCount": 0, "hasNoData": False, "curTotal": 17708, "curSig": "0|"},
            {"loading": False, "stillStale": False, "rowCount": 70, "hasNoData": False, "curTotal": 70, "curSig": "70|C3-1"},
        ]
        page.evaluate.side_effect = states

        se = SearchEngine(page=page)
        snap = {"prev_total": 17708, "prev_sig": "100|old"}

        with patch("core.search.time.sleep", return_value=None):
            ok = se.wait_for_search_results(prev_snapshot=snap, timeout_sec=10.0)

        self.assertTrue(ok)
        self.assertEqual(page.evaluate.call_count, 3)

    def test_capture_search_snapshot_prioritizes_dt_basic_and_resets_total(self):
        """capture_search_snapshot phải ưu tiên #dt_basic trước table chung và reset window.totalRecManual = null."""
        captured_scripts = []

        def _fake_eval(script):
            captured_scripts.append(script)
            return {"prev_total": 89, "prev_sig": "89|2808/QD-UBND", "had_rows": True}

        page = MagicMock()
        page.frames = []
        page.evaluate.side_effect = _fake_eval

        se = SearchEngine(page=page)
        snap = se.capture_search_snapshot()

        self.assertEqual(snap.get("prev_total"), 89)
        self.assertTrue(snap.get("had_rows"))
        js = captured_scripts[0]
        self.assertIn("document.querySelector('#dt_basic') || document.querySelector('table')", js)
        self.assertNotIn("querySelector('#dt_basic, table')", js)
        self.assertIn("window.totalRecManual = null", js)

    def test_wait_for_search_results_returns_false_on_timeout_when_stale_persists(self):
        """Nếu hết timeout mà stillStale=True và curSig == prev_sig thì phải trả False để không lấy nhầm dự án cũ."""
        page = MagicMock()
        page.frames = []
        page.evaluate.return_value = {
            "loading": False,
            "stillStale": True,
            "rowCount": 89,
            "hasNoData": False,
            "curTotal": 89,
            "curSig": "89|2808/QD-UBND",
        }

        se = SearchEngine(page=page)
        snap = {"prev_total": 89, "prev_sig": "89|2808/QD-UBND", "had_rows": True}

        # Giả lập thời gian chạy vượt quá timeout_sec ngay lần lặp sau
        with patch("core.search.time.sleep", return_value=None), patch(
            "core.search.time.time", side_effect=[0.0, 0.1, 20.0]
        ):
            ok = se.wait_for_search_results(prev_snapshot=snap, timeout_sec=5.0)

        self.assertFalse(ok)

    def test_execute_search_retries_with_force_reload_and_raises_if_still_stale(self):
        """execute_search tự động reload Tra cứu nếu DOM cũ bị treo; nếu vẫn treo sau retry thì báo lỗi RuntimeError."""
        page = MagicMock()
        page.frames = []
        se = SearchEngine(page=page)

        se.navigate_to_tra_cuu = MagicMock(return_value=True)
        se.fill_search_form = MagicMock()
        se.capture_search_snapshot = MagicMock(side_effect=[
            {"prev_total": 89, "prev_sig": "89|old", "had_rows": True},
            {"prev_total": 89, "prev_sig": "89|old", "had_rows": True},
        ])
        se.trigger_search = MagicMock(return_value=True)
        se.wait_for_search_results = MagicMock(side_effect=[False, True])

        ok = se.execute_search(keyword="Du an moi", timeout_sec=5.0)
        self.assertTrue(ok)
        se.navigate_to_tra_cuu.assert_called_once_with(force_reload=True)
        se.trigger_search.assert_any_call(prefer_click=True)

        # Trường hợp retry vẫn bị treo bảng cũ -> raise RuntimeError
        se2 = SearchEngine(page=page)
        se2.navigate_to_tra_cuu = MagicMock(return_value=True)
        se2.fill_search_form = MagicMock()
        se2.capture_search_snapshot = MagicMock(side_effect=[
            {"prev_total": 89, "prev_sig": "89|old", "had_rows": True},
            {"prev_total": 89, "prev_sig": "89|old", "had_rows": True},
        ])
        se2.trigger_search = MagicMock(return_value=True)
        se2.wait_for_search_results = MagicMock(side_effect=[False, False])

        with self.assertRaises(RuntimeError):
            se2.execute_search(keyword="Du an moi", timeout_sec=5.0)


if __name__ == "__main__":
    unittest.main()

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


if __name__ == "__main__":
    unittest.main()

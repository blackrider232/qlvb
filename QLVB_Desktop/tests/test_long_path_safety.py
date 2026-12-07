import os
import sys
import unittest
import tempfile
import shutil

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.naming import NameFormatter
from core.orchestrator import to_win_long_path


class TestLongPathSafety(unittest.TestCase):

    def setUp(self):
        self.fmt = NameFormatter()
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_dynamic_length_budget(self):
        """Kiểm tra ngân sách độ dài đảm bảo đường dẫn luôn <= 240 ký tự."""
        ngay = "11.09.26"
        loai = "Công văn"
        so = "15502/STC-HTĐT"
        cq = "Sở TC"
        tom = "Báo cáo mức lãi suất vốn vay và tiến độ thanh toán quỹ đất đối ứng dự án BT đầu tư xây dựng cầu Trần Hưng Đạo"

        target_dir = os.path.join(self.test_dir, "downloads_folder_with_long_prefix_1234567890")
        os.makedirs(target_dir, exist_ok=True)
        target_dir_len = len(os.path.abspath(target_dir))

        avail_total = max(80, 240 - target_dir_len - 2)
        max_file_len = min(70, max(45, avail_total // 3))
        max_folder_len = min(135, max(60, avail_total - max_file_len))

        # Folder ưu tiên tóm tắt dài
        folder_name = self.fmt.build_doc_folder_name(ngay, loai, cq, tom, so, max_len=max_folder_len)
        doc_dir = os.path.join(target_dir, folder_name)

        # File ưu tiên ngắn gọn
        avail_for_file = min(max_file_len, max(45, 240 - len(os.path.abspath(doc_dir)) - 1))
        short_tom = self.fmt.shorten_summary(tom, max_words=6, max_chars=28)

        file_name = self.fmt.build_file_name(ngay, loai, cq, short_tom, so, extension=".pdf", max_len=avail_for_file)
        final_main_path = os.path.join(doc_dir, file_name)

        app_name = self.fmt.build_file_name(ngay, loai, cq, short_tom, so, extension=".pdf", appendix_idx=1, max_len=avail_for_file)
        final_app_path = os.path.join(doc_dir, app_name)

        self.assertLessEqual(len(final_main_path), 240)
        self.assertLessEqual(len(final_app_path), 240)
        self.assertLessEqual(len(file_name), 70)
        self.assertGreater(len(folder_name), len(file_name))

    def test_to_win_long_path(self):
        """Kiểm tra helper to_win_long_path chuyển đổi đúng trên Windows."""
        p = os.path.join(self.test_dir, "test.txt")
        long_p = to_win_long_path(p)
        if sys.platform.startswith("win"):
            self.assertTrue(long_p.startswith("\\\\?\\"))
        else:
            self.assertEqual(long_p, os.path.abspath(p))


if __name__ == "__main__":
    unittest.main()

import os
import sys
import unittest
import tempfile
import shutil

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.db import Database
from core.naming import NameFormatter
from core.orchestrator import (
    QLVBOrchestrator,
    SAFE_MAX_PATH,
    clamp_filename_to_max_path,
    compute_file_len_budget,
    compute_safe_path_budgets,
    to_win_long_path,
)
from core.summarizer import DocumentSummarizer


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

    def test_long_parent_folder_165_chars_stays_within_windows_max_path(self):
        """Thư mục cha dài ~165 ký tự (như đường dẫn Google Drive sâu) vẫn tạo đường dẫn <= 245 ký tự."""
        pad_len = max(10, 165 - len(os.path.abspath(self.test_dir)) - 1)
        long_parent = os.path.join(self.test_dir, "D" * pad_len)
        os.makedirs(long_parent, exist_ok=True)
        self.assertGreaterEqual(len(os.path.abspath(long_parent)), 165)

        budget = compute_safe_path_budgets(long_parent)
        self.assertTrue(budget["use_doc_subfolder"])

        ngay = "13.11.26"
        loai = "Báo cáo"
        so = "19790/BC-STC"
        cq = "Sở TC"
        tom = "đề xuất thực hiện Dự án đầu tư xây dựng tuyến đường Hà Đông Xuân Mai"

        folder_name = self.fmt.build_doc_folder_name(ngay, loai, cq, tom, so, max_len=budget["max_folder_len"])
        doc_dir = os.path.join(long_parent, folder_name)
        os.makedirs(to_win_long_path(doc_dir), exist_ok=True)

        avail_for_file = compute_file_len_budget(doc_dir, max_file_cap=70, target_max_path=budget["target_max_path"])
        short_tom = self.fmt.shorten_summary(tom, max_words=6, max_chars=28)

        raw_main = self.fmt.build_file_name(ngay, loai, cq, short_tom, so, extension=".pdf", max_len=avail_for_file)
        final_main = clamp_filename_to_max_path(doc_dir, raw_main, max_path=budget["target_max_path"])
        raw_app = self.fmt.build_file_name(ngay, loai, cq, short_tom, so, extension=".pdf", appendix_idx=1, max_len=avail_for_file)
        final_app = clamp_filename_to_max_path(doc_dir, raw_app, max_path=budget["target_max_path"], ensure_unique=True)

        full_main = os.path.join(doc_dir, final_main)
        full_app = os.path.join(doc_dir, final_app)
        self.assertLessEqual(len(os.path.abspath(full_main)), SAFE_MAX_PATH)
        self.assertLessEqual(len(os.path.abspath(full_app)), SAFE_MAX_PATH)
        self.assertTrue(full_main.endswith(".pdf"))
        self.assertTrue(full_app.endswith(".pdf"))

    def test_extreme_parent_folder_flattens_and_keeps_unique_safe_paths(self):
        """Khi thư mục cha dài > 195 ký tự, lưu phẳng trực tiếp để <= 245 ký tự và tránh trùng tên."""
        pad_len = max(10, 200 - len(os.path.abspath(self.test_dir)) - 1)
        extreme_parent = os.path.join(self.test_dir, "E" * pad_len)
        os.makedirs(extreme_parent, exist_ok=True)
        self.assertGreaterEqual(len(os.path.abspath(extreme_parent)), 200)

        budget = compute_safe_path_budgets(extreme_parent)
        self.assertFalse(budget["use_doc_subfolder"])

        first_name = clamp_filename_to_max_path(
            extreme_parent,
            "13.11.26_Bao cao_19790-BC-STC_So TC_de xuat thuc hien Du an.pdf",
            max_path=budget["target_max_path"],
            ensure_unique=True,
        )
        first_path = os.path.join(extreme_parent, first_name)
        with open(to_win_long_path(first_path), "wb") as fp:
            fp.write(b"%PDF-1.4\n%first\n")

        second_name = clamp_filename_to_max_path(
            extreme_parent,
            "13.11.26_Bao cao_19790-BC-STC_So TC_de xuat thuc hien Du an.pdf",
            max_path=budget["target_max_path"],
            ensure_unique=True,
        )
        second_path = os.path.join(extreme_parent, second_name)

        self.assertNotEqual(first_name, second_name)
        self.assertLessEqual(len(os.path.abspath(first_path)), SAFE_MAX_PATH)
        self.assertLessEqual(len(os.path.abspath(second_path)), SAFE_MAX_PATH)
        self.assertTrue(first_name.endswith(".pdf"))
        self.assertTrue(second_name.endswith(".pdf"))

    def test_orchestrator_end_to_end_long_target_dir_saves_under_245(self):
        """QLVBOrchestrator.process_document_record phải lưu file chính và phụ lục <= 245 ký tự."""
        pad_len = max(10, 165 - len(os.path.abspath(self.test_dir)) - 1)
        out_dir = os.path.join(self.test_dir, "F" * pad_len)
        os.makedirs(out_dir, exist_ok=True)
        self.assertGreaterEqual(len(os.path.abspath(out_dir)), 165)

        db = Database(os.path.join(self.test_dir, "index.db"))

        class DummySearch:
            page = None

            def is_session_expired(self):
                return False

            def close_detail_modal(self):
                return None

        class DummyDownloader:
            def download_document_files(self, docid, dest_folder, page=None):
                os.makedirs(dest_folder, exist_ok=True)
                p1 = os.path.join(dest_folder, "19790_BC_STC_chinh.pdf")
                p2 = os.path.join(dest_folder, "Phu luc 1 bang tong hop.pdf")
                with open(p1, "wb") as f1:
                    f1.write(b"%PDF-1.4\n%main\n")
                with open(p2, "wb") as f2:
                    f2.write(b"%PDF-1.4\n%appendix\n")
                return [p1, p2]

        try:
            orch = QLVBOrchestrator(
                db=db,
                search_engine=DummySearch(),
                downloader=DummyDownloader(),
                summarizer=DocumentSummarizer(mode="off"),
                formatter=self.fmt,
                base_dir=out_dir,
                require_doc_date=True,
            )
            ok = orch.process_document_record(
                row_info={
                    "row_index": 0,
                    "title_cell_idx": 1,
                    "direct_docid": "doc_19790",
                    "so_ky_hieu": "19790/BC-STC",
                    "ngay": "13/11/2026",
                    "co_quan": "Sở Tài chính",
                    "loai_van_ban": "Báo cáo",
                    "trich_yeu": "Báo cáo đề xuất thực hiện Dự án đầu tư xây dựng tuyến đường Hà Đông Xuân Mai",
                    "found_date_col": True,
                },
                project_id="SINGLE",
                project_name="Test",
                keyword_matched="Ha Dong Xuan Mai",
                target_dir=out_dir,
                seen_docids=set(),
            )
            self.assertTrue(ok)
            doc_rec = db.get_document("doc_19790")
            self.assertIsNotNone(doc_rec)
            saved_main = doc_rec["main_file_path"]
            self.assertTrue(os.path.isfile(saved_main))
            self.assertLessEqual(len(os.path.abspath(saved_main)), SAFE_MAX_PATH)
            self.assertTrue(saved_main.lower().endswith(".pdf"))

            saved_files = db.get_files_by_docid("doc_19790")
            self.assertEqual(len(saved_files), 2)
            for rf in saved_files:
                abs_p = os.path.abspath(os.path.join(out_dir, rf["relative_path"]))
                self.assertTrue(os.path.isfile(abs_p))
                self.assertLessEqual(len(abs_p), SAFE_MAX_PATH)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()

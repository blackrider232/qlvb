import os
import sys
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.crosscheck import cross_check_documents, FolderInventory, normalize_doc_number_key
from core.db import Database
from core.naming import NameFormatter
from core.orchestrator import QLVBOrchestrator
from core.summarizer import DocumentSummarizer


class TestCrossCheckAndDedup(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="qlvb_cc_")

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_existing_match_via_index_db_with_real_file(self):
        """Văn bản có trong index.db và tệp thực tế còn trên đĩa -> phân loại Đã có."""
        doc_dir = os.path.join(self.test_dir, "02.10.26_Công văn_21978-SXD-QLQH_Sở XD_Góp ý")
        os.makedirs(doc_dir, exist_ok=True)
        pdf_path = os.path.join(doc_dir, "02.10.26_Công văn_21978-SXD-QLQH_Sở XD.pdf")
        with open(pdf_path, "wb") as f:
            f.write(b"%PDF-1.4 content")

        db = Database(os.path.join(self.test_dir, "index.db"))
        db.save_document(
            docid="2775906",
            so_ky_hieu="21978/SXD-QLQH",
            ngay_ban_hanh="02/10/2026",
            loai_van_ban="Công văn",
            co_quan_ban_hanh="Sở XD",
            trich_yeu_goc="V/v đề xuất Dự án",
            main_file_path=pdf_path,
            file_count=1,
        )
        db.close()

        rows = [
            {
                "direct_docid": "2775906",
                "so_ky_hieu": "21978/SXD-QLQH",
                "ngay": "02/10/2026",
                "co_quan": "Sở Xây dựng",
                "trich_yeu": "V/v đề xuất Dự án",
            },
            {
                "direct_docid": "2775904",
                "so_ky_hieu": "21696/VP-ĐMPT",
                "ngay": "01/10/2026",
                "co_quan": "Văn phòng UBND TP",
                "trich_yeu": "V/v đề xuất Dự án mới",
            },
        ]

        report = cross_check_documents(rows, self.test_dir, require_doc_date=True)
        self.assertEqual(report["existing_count"], 1)
        self.assertEqual(report["new_count"], 1)
        self.assertEqual(report["existing"][0]["docid"], "2775906")
        self.assertEqual(report["existing"][0]["source"], "index.db")
        self.assertEqual(report["new"][0]["docid"], "2775904")

    def test_deleted_file_in_db_marked_new_and_redownloaded_by_orchestrator(self):
        """Nếu index.db có bản ghi nhưng file đã bị xóa khỏi đĩa -> báo Mới và Orchestrator phải tải lại."""
        missing_pdf = os.path.join(self.test_dir, "01.10.26_Công văn_21696-VP-ĐMPT", "vanban.pdf")
        db = Database(os.path.join(self.test_dir, "index.db"))
        db.save_document(
            docid="2775904",
            so_ky_hieu="21696/VP-ĐMPT",
            ngay_ban_hanh="01/10/2026",
            loai_van_ban="Công văn",
            co_quan_ban_hanh="VP UBND",
            trich_yeu_goc="V/v đề xuất Dự án",
            main_file_path=missing_pdf,
            file_count=1,
        )

        rows = [
            {
                "direct_docid": "2775904",
                "so_ky_hieu": "21696/VP-ĐMPT",
                "ngay": "01/10/2026",
                "co_quan": "Văn phòng UBND TP",
                "trich_yeu": "V/v đề xuất Dự án",
                "found_date_col": True,
            }
        ]
        report = cross_check_documents(rows, self.test_dir, require_doc_date=True)
        self.assertEqual(report["existing_count"], 0)
        self.assertEqual(report["new_count"], 1)

        # Kiểm tra Orchestrator cũng tải lại chứ không bỏ qua theo bản ghi DB mồ côi
        search_engine = MagicMock()
        search_engine.is_session_expired.return_value = False
        downloader = MagicMock()

        def _fake_dl(docid, dest_folder, page):
            os.makedirs(dest_folder, exist_ok=True)
            out = os.path.join(dest_folder, "21696_VP-DMPT.pdf")
            with open(out, "wb") as f:
                f.write(b"%PDF-1.4 redownloaded")
            return [out]

        downloader.download_document_files.side_effect = _fake_dl
        orch = QLVBOrchestrator(
            db=db,
            search_engine=search_engine,
            downloader=downloader,
            summarizer=DocumentSummarizer(mode="off"),
            formatter=NameFormatter(),
            base_dir=self.test_dir,
        )

        ok = orch.process_document_record(
            row_info=rows[0],
            project_id="SINGLE",
            project_name="Tra cứu đơn lẻ",
            keyword_matched="test",
            target_dir=self.test_dir,
            seen_docids=set(),
        )
        db.close()

        self.assertTrue(ok)
        downloader.download_document_files.assert_called_once()

    def test_filesystem_match_without_index_db_skips_in_crosscheck_and_orchestrator(self):
        """Thư mục không có index.db nhưng đã có file/thư mục mang số ký hiệu -> báo Đã có và Bước 3 không tải lại."""
        doc_dir = os.path.join(self.test_dir, "15.05.26_Thông báo_439-TB-VP_VP UBND_Kết luận cuộc họp")
        os.makedirs(doc_dir, exist_ok=True)
        with open(os.path.join(doc_dir, "439-TB-VP.pdf"), "wb") as f:
            f.write(b"%PDF-1.4 existing on disk")

        rows = [
            {
                "direct_docid": "2587471",
                "so_ky_hieu": "439/TB-VP",
                "ngay": "15/05/2026",
                "co_quan": "Văn phòng UBND TP",
                "trich_yeu": "Thông báo kết luận chỉ đạo",
                "found_date_col": True,
            }
        ]
        report = cross_check_documents(rows, self.test_dir, require_doc_date=True)
        self.assertEqual(report["existing_count"], 1)
        self.assertEqual(report["new_count"], 0)
        self.assertEqual(report["existing"][0]["source"], "Thư mục hiện có")

        db = Database(os.path.join(self.test_dir, "index.db"))
        search_engine = MagicMock()
        search_engine.is_session_expired.return_value = False
        downloader = MagicMock()

        orch = QLVBOrchestrator(
            db=db,
            search_engine=search_engine,
            downloader=downloader,
            summarizer=DocumentSummarizer(mode="off"),
            formatter=NameFormatter(),
            base_dir=self.test_dir,
        )
        ok = orch.process_document_record(
            row_info=rows[0],
            project_id="SINGLE",
            project_name="Tra cứu đơn lẻ",
            keyword_matched="test",
            target_dir=self.test_dir,
            seen_docids=set(),
        )
        db.close()

        self.assertFalse(ok)
        downloader.download_document_files.assert_not_called()

    def test_token_boundary_and_date_conflict_safety(self):
        """12/UBND không được khớp nhầm 112-UBND; văn bản trùng số khác ngày không được khớp nhầm."""
        f1 = os.path.join(self.test_dir, "01.03.26_Công văn_112-UBND_UBND TP_Noi dung.pdf")
        f2 = os.path.join(self.test_dir, "05.03.26_Công văn_100-CV-STC_Sở TC_Nam 2026.pdf")
        for fp in (f1, f2):
            with open(fp, "wb") as f:
                f.write(b"%PDF-1.4 content")

        inv = FolderInventory(self.test_dir)
        self.assertIsNone(inv.find_existing_match(docid="9991", so_ky_hieu="12/UBND", ngay="01/03/2026"))
        self.assertIsNone(inv.find_existing_match(docid="9992", so_ky_hieu="100/CV-STC", ngay="01/02/2025"))
        self.assertIsNotNone(inv.find_existing_match(docid="9993", so_ky_hieu="100/CV-STC", ngay="05/03/2026"))
        self.assertEqual(normalize_doc_number_key("4190/SKHCN-KTS&XHS"), "4190-skhcn-kts-xhs")

    def test_draft_filtering_counted_separately(self):
        """Văn bản dự thảo thiếu số hiệu hoặc ngày phải tách riêng vào skipped_draft khi require_doc_date=True."""
        rows = [
            {"direct_docid": "1", "so_ky_hieu": "", "ngay": "01/10/2026", "trich_yeu": "Dự thảo chưa số"},
            {"direct_docid": "2", "so_ky_hieu": "123/CV-STC", "ngay": "", "trich_yeu": "Dự thảo chưa ngày"},
            {"direct_docid": "3", "so_ky_hieu": "456/CV-STC", "ngay": "02/10/2026", "trich_yeu": "Văn bản chính thức"},
        ]
        report = cross_check_documents(rows, self.test_dir, require_doc_date=True)
        self.assertEqual(report["skipped_draft_count"], 2)
        self.assertEqual(report["new_count"], 1)
        self.assertEqual(report["existing_count"], 0)
        self.assertEqual(report["new"][0]["docid"], "3")


if __name__ == "__main__":
    unittest.main()

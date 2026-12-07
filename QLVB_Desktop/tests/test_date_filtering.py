import os
import sys
import unittest
from unittest.mock import MagicMock, patch

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.search import parse_row_record
from core.orchestrator import QLVBOrchestrator


class TestDateFiltering(unittest.TestCase):

    def test_parse_row_with_valid_doc_date(self):
        headers = ["STT", "Số ký hiệu", "Ngày văn bản", "Cơ quan ban hành", "Trích yếu"]
        texts = ["1", "123/QĐ-UBND", "15/08/2023", "UBND TP Hà Nội", "Quyết định phê duyệt chủ trương đầu tư KĐT Tây Hồ Tây"]
        res = parse_row_record(headers, texts)

        self.assertEqual(res["ngay"], "15/08/2023")
        self.assertTrue(res["has_ngay"])
        self.assertTrue(res["found_date_col"])
        self.assertEqual(res["so_ky_hieu"], "123/QĐ-UBND")

    def test_parse_row_with_empty_doc_date(self):
        headers = ["STT", "Số ký hiệu", "Ngày văn bản", "Cơ quan ban hành", "Trích yếu"]
        texts = ["1", "Dự thảo/QĐ", "", "UBND TP Hà Nội", "Dự thảo Quyết định phê duyệt chủ trương"]
        res = parse_row_record(headers, texts)

        self.assertEqual(res["ngay"], "")
        self.assertFalse(res["has_ngay"])
        self.assertTrue(res["found_date_col"])

    def test_parse_row_distinguishes_ngay_den_and_ngay_vb(self):
        # Trường hợp văn bản đến: có cả Ngày đến và Ngày văn bản
        headers = ["STT", "Số đến", "Ngày đến", "Số ký hiệu", "Ngày văn bản", "Trích yếu"]
        
        # 1. Văn bản có ngày đến nhưng chưa có ngày văn bản
        texts_no_doc_date = ["1", "1055", "20/10/2023", "789/BC-KH", "", "Báo cáo tiến độ chuẩn bị dự án"]
        res1 = parse_row_record(headers, texts_no_doc_date)
        self.assertEqual(res1["ngay"], "")
        self.assertFalse(res1["has_ngay"])
        self.assertTrue(res1["found_date_col"])

        # 2. Văn bản có cả ngày đến và ngày văn bản khác nhau
        texts_with_both = ["2", "1056", "25/10/2023", "790/BC-KH", "22/10/2023", "Báo cáo thẩm định dự án"]
        res2 = parse_row_record(headers, texts_with_both)
        self.assertEqual(res2["ngay"], "22/10/2023")  # Phải lấy đúng Ngày văn bản, không lấy Ngày đến
        self.assertTrue(res2["has_ngay"])

    def test_parse_row_with_ngay_ban_hanh(self):
        headers = ["STT", "Số/Ký hiệu", "Ngày ban hành", "Đơn vị ban hành", "Trích yếu"]
        texts = ["1", "456/TB-VP", "05-09-2024", "Văn phòng UBND", "Thông báo kết luận cuộc họp"]
        res = parse_row_record(headers, texts)

        self.assertEqual(res["ngay"], "05/09/2024")
        self.assertTrue(res["has_ngay"])
        self.assertTrue(res["found_date_col"])

    def test_parse_row_rejects_invalid_date(self):
        headers = ["STT", "Số ký hiệu", "Ngày văn bản", "Trích yếu"]
        texts = ["1", "123/TB", "00/00/0000", "Thông báo chưa chốt ngày"]
        res = parse_row_record(headers, texts)

        self.assertEqual(res["ngay"], "")
        self.assertFalse(res["has_ngay"])

    def test_orchestrator_skips_when_no_date_and_require_true(self):
        mock_db = MagicMock()
        mock_search = MagicMock()
        mock_search.is_session_expired.return_value = False
        mock_downloader = MagicMock()
        mock_summarizer = MagicMock()
        mock_formatter = MagicMock()
        logs = []

        orchestrator = QLVBOrchestrator(
            db=mock_db,
            search_engine=mock_search,
            downloader=mock_downloader,
            summarizer=mock_summarizer,
            formatter=mock_formatter,
            base_dir="/fake/dir",
            require_doc_date=True,
            log_callback=logs.append
        )

        row_info = {
            "row_index": 0,
            "title_cell_idx": 3,
            "trich_yeu": "Dự thảo kế hoạch đầu tư",
            "ngay": "",
            "found_date_col": True,
            "so_ky_hieu": "DT-01",
            "co_quan": "Sở KH&ĐT",
            "loai_van_ban": "Kế hoạch",
            "direct_docid": "doc123"
        }

        success = orchestrator.process_document_record(
            row_info=row_info,
            project_id="DA01",
            project_name="Dự án 1",
            keyword_matched="Kế hoạch",
            target_dir="/fake/dir/DA01",
            seen_docids=set()
        )

        self.assertFalse(success)
        mock_downloader.download_document_files.assert_not_called()
        self.assertTrue(any("Bỏ qua vì chưa có ngày văn bản trên hệ thống" in log for log in logs))

    def test_orchestrator_proceeds_when_has_date(self):
        mock_db = MagicMock()
        mock_db.has_document.return_value = False
        mock_search = MagicMock()
        mock_search.is_session_expired.return_value = False
        mock_downloader = MagicMock()
        mock_downloader.download_document_files.return_value = []
        mock_summarizer = MagicMock()
        mock_formatter = MagicMock()
        logs = []

        orchestrator = QLVBOrchestrator(
            db=mock_db,
            search_engine=mock_search,
            downloader=mock_downloader,
            summarizer=mock_summarizer,
            formatter=mock_formatter,
            base_dir="/fake/dir",
            require_doc_date=True,
            log_callback=logs.append
        )

        row_info = {
            "row_index": 0,
            "title_cell_idx": 3,
            "trich_yeu": "Quyết định phê duyệt dự án",
            "ngay": "15/08/2023",
            "found_date_col": True,
            "so_ky_hieu": "123/QĐ-UBND",
            "co_quan": "UBND TP",
            "loai_van_ban": "Quyết định",
            "direct_docid": "doc456"
        }

        # Sẽ thử tải (gọi download_document_files)
        orchestrator.process_document_record(
            row_info=row_info,
            project_id="DA01",
            project_name="Dự án 1",
            keyword_matched="Tây Hồ Tây",
            target_dir="/fake/dir/DA01",
            seen_docids=set()
        )

        mock_downloader.download_document_files.assert_called_once()
        self.assertFalse(any("Bỏ qua vì chưa có ngày văn bản trên hệ thống" in log for log in logs))


if __name__ == "__main__":
    unittest.main()

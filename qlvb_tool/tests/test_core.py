import os
import sys
import shutil
import tempfile
import unittest

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.naming import NameFormatter
from core.summarizer import DocumentSummarizer
from core.db import Database
from core.main_file import score_file, separate_main_and_appendix_files
from core.projects import create_sample_projects_excel, load_projects_from_excel


class TestQLVBCore(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="qlvb_test_")
        self.config_dir = os.path.join(CURRENT_DIR, "config")
        self.formatter = NameFormatter(config_dir=self.config_dir)

    def tearDown(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_naming_date_short(self):
        self.assertEqual(self.formatter.format_date_short("15/08/2023"), "15.08.23")
        self.assertEqual(self.formatter.format_date_short("2023-08-15"), "15.08.23")
        self.assertEqual(self.formatter.format_date_short("5/4/2021"), "05.04.21")

    def test_naming_sanitization(self):
        dirty = 'Quyết định / V/v: Giao đất "KĐT" Tây Hồ <Tây>?'
        clean = self.formatter.sanitize_string(dirty)
        for char in ['/', '\\', ':', '*', '?', '"', '<', '>', '|']:
            self.assertNotIn(char, clean)

    def test_naming_build_file_name(self):
        # Có số ký hiệu
        name = self.formatter.build_file_name(
            date_str="15/08/2023",
            loai_vb="Quyết định",
            co_quan="UBND thành phố Hà Nội",
            tom_tat="Chấp thuận chủ trương đầu tư KĐT Tây Hồ Tây",
            so_ky_hieu="1234/QĐ-UBND",
            extension=".pdf",
            appendix_idx=0
        )
        self.assertTrue(name.startswith("15.08.23_Quyết định_1234-QĐ-UBND_UBND TP_"))
        self.assertTrue(name.endswith(".pdf"))
        self.assertNotIn("/", name)

        # Phụ lục 1 (đặt trước nội dung tóm tắt)
        name_pl = self.formatter.build_file_name(
            date_str="15/08/2023",
            loai_vb="Quyết định",
            co_quan="UBND thành phố Hà Nội",
            tom_tat="Chấp thuận chủ trương đầu tư KĐT Tây Hồ Tây",
            so_ky_hieu="1234/QĐ-UBND",
            extension=".pdf",
            appendix_idx=1
        )
        self.assertIn("_Phụ lục_", name_pl)
        self.assertTrue(name_pl.endswith(".pdf"))

    def test_summarizer_rule_based(self):
        s = DocumentSummarizer(mode="off")
        title = "V/v phê duyệt điều chỉnh cục bộ quy hoạch chi tiết 1/500 dự án Tây Hồ Tây"
        res = s.summarize(trich_yeu=title)
        self.assertEqual(res["method"], "rule_based")
        self.assertNotIn("V/v", res["tom_tat"])
        self.assertTrue(len(res["tom_tat"]) > 0)

    def test_summarizer_secret_doc(self):
        s = DocumentSummarizer(skip_secret=True)
        title = "Tài liệu MẬT về phương án an ninh"
        self.assertTrue(s.is_secret_doc(title))
        res = s.summarize(trich_yeu=title)
        self.assertIn("secret_skipped", res["method"])

    def test_database_operations(self):
        db_path = os.path.join(self.temp_dir, "test.db")
        db = Database(db_path)

        # Lưu văn bản
        db.save_document(
            docid="99999",
            so_ky_hieu="555/QĐ-UBND",
            ngay_ban_hanh="10/10/2023",
            loai_van_ban="Quyết định",
            co_quan_ban_hanh="UBND TP",
            trich_yeu_goc="Về việc đầu tư",
            tom_tat_ai="Đầu tư xây dựng",
            main_file_path=os.path.join(self.temp_dir, "main.pdf"),
            file_count=2
        )
        self.assertTrue(db.has_document("99999"))
        doc = db.get_document("99999")
        self.assertEqual(doc["so_ky_hieu"], "555/QĐ-UBND")

        # Lưu file đính kèm
        db.record_file(
            docid="99999",
            file_hash="hash123",
            file_name="main.pdf",
            file_type=".pdf",
            file_size=1024,
            is_main=True,
            relative_path="DA01/main.pdf"
        )
        db.record_file(
            docid="99999",
            file_hash="hash456",
            file_name="pl1.pdf",
            file_type=".pdf",
            file_size=2048,
            is_main=False,
            relative_path="DA01/pl1.pdf"
        )

        files = db.get_files_by_docid("99999")
        self.assertEqual(len(files), 2)

        # Liên kết dự án
        db.link_project_document(
            project_id="DA01",
            project_name="Dự án 1",
            keyword_matched="Tây Hồ",
            docid="99999",
            file_path=os.path.join(self.temp_dir, "main.pdf")
        )

        hist = db.get_history_documents(keyword="555")
        self.assertEqual(len(hist), 1)
        self.assertIn("Dự án 1", hist[0]["projects"])

        db.close()

    def test_main_file_separation(self):
        # Tạo file giả lập
        main_fake = os.path.join(self.temp_dir, "123_QD_UBND.pdf")
        pl_fake = os.path.join(self.temp_dir, "phu_luc_1.pdf")
        with open(main_fake, "wb") as f:
            f.write(b"%PDF-1.4 sample content with /ByteRange /Sig digital signature")
        with open(pl_fake, "wb") as f:
            f.write(b"%PDF-1.4 sample content appendix")

        main_res, app_res = separate_main_and_appendix_files([pl_fake, main_fake], so_ky_hieu="123/QĐ-UBND")
        self.assertEqual(os.path.basename(main_res), "123_QD_UBND.pdf")
        self.assertEqual(len(app_res), 1)

    def test_project_excel_roundtrip(self):
        sample_xlsx = os.path.join(self.temp_dir, "test_projects.xlsx")
        create_sample_projects_excel(sample_xlsx)
        self.assertTrue(os.path.exists(sample_xlsx))

        projects = load_projects_from_excel(sample_xlsx)
        self.assertGreaterEqual(len(projects), 5)
        self.assertEqual(projects[0].project_id, "DA01")
        self.assertTrue(len(projects[0].keywords) >= 1)

    def test_parse_row_record_dt_basic(self):
        from core.search import parse_row_record
        headers = ['STT', 'Số eOffice', 'Trích yếu', 'Số đến', 'Số ký hiệu', 'Phúc đáp', 'Văn bản ký số', 'Ngày văn bản', 'Trạng thái xử lý', 'Ngày đến', 'Độ khẩn', 'Đơn vị ban hành', 'Chủ trì', 'Tệp']
        texts = ['1', '', 'BC Kết quả kiểm tra việc thực hiện Dự án Khu biệt thự nhà vườn Orange Garden', '102413', '797/BC-SNNMT', '', 'Đã ký số', '23/10/2026', '2', '24/10/2026', 'Thường', 'Sở Nông nghiệp và Môi trường', 'Phòng Hạ tầng đô thị', '']
        
        parsed = parse_row_record(headers, texts)
        self.assertEqual(parsed["so_ky_hieu"], "797/BC-SNNMT")
        self.assertEqual(parsed["ngay"], "23/10/2026")
        self.assertEqual(parsed["co_quan"], "Sở Nông nghiệp và Môi trường")
        self.assertIn("Orange Garden", parsed["trich_yeu"])

    def test_normalize_date_input(self):
        from core.search import normalize_date_input
        self.assertEqual(normalize_date_input("2026-10-24"), "24/10/2026")
        self.assertEqual(normalize_date_input("2026/10/24"), "24/10/2026")
        self.assertEqual(normalize_date_input("1/5/2026"), "01/05/2026")
        self.assertEqual(normalize_date_input("24/10/2026"), "24/10/2026")
        self.assertEqual(normalize_date_input("05-09-2026"), "05/09/2026")
        self.assertEqual(normalize_date_input(""), "")
        self.assertEqual(normalize_date_input(None), "")

    def test_search_engine_fill_form_advanced_parameters(self):
        from unittest.mock import MagicMock
        from core.search import SearchEngine

        mock_page = MagicMock()
        mock_page.title.return_value = "Tra cứu văn bản"
        mock_page.url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"
        mock_page.frames = []

        se = SearchEngine(page=mock_page)
        se.fill_input = MagicMock()

        se.fill_search_form(
            keyword="Quy hoạch Tây Hồ Tây",
            so_ky_hieu="123/QĐ-UBND",
            co_quan="UBND thành phố Hà Nội",
            from_date="2026-01-01",
            to_date="24/10/2026"
        )

        # Kiểm tra fill_input được gọi với đúng 5 tiêu chí
        calls = se.fill_input.call_args_list
        self.assertEqual(len(calls), 5)
        # 1. Trích yếu
        self.assertIn("txt_trichyeu", calls[0][0][0])
        self.assertEqual(calls[0][0][1], "Quy hoạch Tây Hồ Tây")
        # 2. Số ký hiệu
        self.assertIn("txt_so_kyhieu", calls[1][0][0])
        self.assertEqual(calls[1][0][1], "123/QĐ-UBND")
        # 3. Cơ quan ban hành
        self.assertIn("txt_coquan_banhanh", calls[2][0][0])
        self.assertEqual(calls[2][0][1], "UBND thành phố Hà Nội")
        # 4. Từ ngày (đã được chuẩn hóa)
        self.assertIn("txt_start_date_theoky", calls[3][0][0])
        self.assertEqual(calls[3][0][1], "01/01/2026")
        self.assertTrue(calls[3][1].get("is_date"))
        # 5. Đến ngày (đã được chuẩn hóa)
        self.assertIn("txt_end_date_theoky", calls[4][0][0])
        self.assertEqual(calls[4][0][1], "24/10/2026")
        self.assertTrue(calls[4][1].get("is_date"))

    def test_orchestrator_passes_advanced_criteria(self):
        from unittest.mock import MagicMock
        from core.orchestrator import QLVBOrchestrator

        mock_db = MagicMock()
        mock_search = MagicMock()
        mock_search.parse_current_table_rows.return_value = []
        mock_search.go_to_next_page.return_value = False
        mock_downloader = MagicMock()
        mock_summarizer = MagicMock()
        mock_formatter = MagicMock()

        orchestrator = QLVBOrchestrator(
            db=mock_db,
            search_engine=mock_search,
            downloader=mock_downloader,
            summarizer=mock_summarizer,
            formatter=mock_formatter,
            base_dir=self.temp_dir,
            log_callback=lambda x: None
        )

        res = orchestrator.run_single_search(
            keyword="Thương mại",
            so_ky_hieu="456/SCT",
            co_quan="Sở Công thương",
            from_date="01/01/2026",
            to_date="20/10/2026"
        )

        mock_search.fill_search_form.assert_called_once_with(
            keyword="Thương mại",
            so_ky_hieu="456/SCT",
            co_quan="Sở Công thương",
            from_date="01/01/2026",
            to_date="20/10/2026"
        )
        self.assertEqual(res["total_downloaded"], 0)

    def test_search_engine_fill_form_clears_empty_inputs(self):
        from unittest.mock import MagicMock
        from core.search import SearchEngine

        mock_page = MagicMock()
        mock_page.title.return_value = "Tra cứu văn bản"
        mock_page.url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"
        mock_page.frames = []

        se = SearchEngine(page=mock_page)
        se.fill_input = MagicMock()

        # Gọi khi không truyền tiêu chí nào
        se.fill_search_form(
            keyword="",
            so_ky_hieu="",
            co_quan="",
            from_date="",
            to_date=""
        )

        calls = se.fill_input.call_args_list
        self.assertEqual(len(calls), 5)
        for call in calls:
            # Tham số thứ 2 là value, phải bằng rỗng "" để trigger clear
            self.assertEqual(call[0][1], "")

    def test_browser_controller_signature_has_co_quan(self):
        import inspect
        from core.browser import BrowserController

        sig = inspect.signature(BrowserController.check_tra_cuu_and_count)
        self.assertIn("co_quan", sig.parameters)
        self.assertIn("kw", sig.parameters)
        self.assertIn("so_kh", sig.parameters)
        self.assertIn("from_d", sig.parameters)
        self.assertIn("to_d", sig.parameters)


if __name__ == "__main__":
    unittest.main()

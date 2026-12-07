import json
import os
import sys
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.downloader import Downloader
from core.naming import NameFormatter
from core.orchestrator import QLVBOrchestrator


class _FakeDownload:
    def __init__(self, filename: str, payload: bytes, fail_long_over: int = 255):
        self.suggested_filename = filename
        self.payload = payload
        self.fail_long_over = fail_long_over
        self.saved_paths = []
        self.deleted = False

    def save_as(self, path: str):
        if len(path) > self.fail_long_over:
            raise OSError(f"Path exceeds limit ({len(path)} > {self.fail_long_over})")
        with open(path, "wb") as f:
            f.write(self.payload)
        self.saved_paths.append(path)

    def delete(self):
        self.deleted = True


class _FakeContext:
    def __init__(self):
        self.pages = []
        self.listeners = {}

    def on(self, event: str, handler):
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler):
        handlers = self.listeners.get(event, [])
        if handler in handlers:
            handlers.remove(handler)

    def cookies(self, urls=None):
        return [{"name": "JSESSIONID", "value": "test"}]


class _FakePage:
    def __init__(self, context=None):
        self.context = context
        self.frames = []
        self.listeners = {}
        self.url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"
        self.on_trigger = None
        self.on_wait = None
        self.wait_calls = 0
        self.attach_list = []
        self.triggered_filedownloads = []
        self.all_file_download_available = True

    def on(self, event: str, handler):
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler):
        handlers = self.listeners.get(event, [])
        if handler in handlers:
            handlers.remove(handler)

    def emit(self, event: str, arg):
        for h in list(self.listeners.get(event, [])):
            h(arg)

    def evaluate(self, script: str, arg=None):
        if "typeof window.allFileDownload" in script or 'typeof allFileDownload' in script:
            return self.all_file_download_available
        if "allFileDownload(" in script:
            if self.on_trigger:
                self.on_trigger()
            return None
        if "typeof NEORemoting" in script and "getRSet" not in script:
            return True
        if "getFileAttachLst" in script:
            return json.dumps(self.attach_list, ensure_ascii=False)
        if "typeof filedownload" in script and "filedownload(" not in script:
            return True
        if "filedownload(" in script and isinstance(arg, list):
            self.triggered_filedownloads.append(arg)
            return None
        return None

    def wait_for_timeout(self, ms: int):
        self.wait_calls += 1
        if self.on_wait:
            self.on_wait(self.wait_calls)


class TestDownloaderReliability(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="qlvb_rel_")

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_orchestrator_uses_temp_staging_for_long_base_dir(self):
        """staging_root phải nằm trong %TEMP% (ngắn) kể cả khi base_dir dài > 190 ký tự."""
        pad_len = max(20, 200 - len(self.test_dir) - 25)
        deep_base = os.path.join(
            self.test_dir,
            "Thu_muc_du_an_dai_" + "a" * pad_len,
        )
        db = MagicMock()
        db.get_all_records_for_report.return_value = []
        search_engine = MagicMock()
        search_engine.parse_current_table_rows.return_value = []
        search_engine.go_to_next_page.return_value = False
        downloader = Downloader()
        summarizer = MagicMock()
        formatter = NameFormatter()

        orch = QLVBOrchestrator(
            db=db,
            search_engine=search_engine,
            downloader=downloader,
            summarizer=summarizer,
            formatter=formatter,
            base_dir=deep_base,
        )
        self.assertGreater(len(deep_base), 190)
        self.assertTrue(
            os.path.abspath(orch.staging_root).startswith(os.path.abspath(tempfile.gettempdir()))
        )
        self.assertLess(len(orch.staging_root), 120)

        os.makedirs(orch.staging_root, exist_ok=True)
        with open(os.path.join(orch.staging_root, "temp.part"), "w", encoding="utf-8") as f:
            f.write("tmp")

        orch.run_single_search(keyword="test", target_dir=deep_base)
        self.assertFalse(os.path.exists(orch.staging_root))
        self.assertTrue(os.path.exists(deep_base))

    def test_download_via_browser_long_filename_in_deep_dest_folder(self):
        """Tên file gốc 120 ký tự trong thư mục 220 ký tự vẫn lưu an toàn <= 235 ký tự."""
        pad_needed = max(10, 220 - len(self.test_dir) - 1)
        deep_dest = os.path.join(self.test_dir, "d" * pad_needed)
        self.assertGreaterEqual(len(deep_dest), 220)

        ctx = _FakeContext()
        page = _FakePage(context=ctx)
        ctx.pages.append(page)
        downloader = Downloader(context=ctx)

        long_name = "Cong_van_tong_hop_de_xuat_du_an_Trung_tam_Khoa_hoc_Cong_nghe_Doi_moi_sang_tao_" + "x" * 45 + ".pdf"
        self.assertGreater(len(long_name), 120)
        dl = _FakeDownload(long_name, b"%PDF-1.4 long path test", fail_long_over=240)
        page.on_trigger = lambda: page.emit("download", dl)

        files = downloader.download_via_browser(docid="2775904", dest_folder=deep_dest, page=page)
        self.assertEqual(len(files), 1)
        self.assertLessEqual(len(files[0]), 235)
        self.assertTrue(files[0].endswith(".pdf"))
        self.assertTrue(os.path.exists(files[0]))
        self.assertEqual(downloader.last_error, "")

    def test_download_via_browser_fallback_captures_delayed_multi_files(self):
        """Fallback getFileAttachLst với 3 file (tên chứa dấu ngoặc kép & tải trễ) phải nhận đủ cả 3 file."""
        dest_dir = os.path.join(self.test_dir, "multi_fb")
        ctx = _FakeContext()
        page = _FakePage(context=ctx)
        ctx.pages.append(page)
        page.all_file_download_available = False  # Buộc đi thẳng sang Step 3 fallback
        page.attach_list = [
            {"is_phieu_trinh": "0", "hdd_file": "/f1.pdf", "name": 'Cong van "chinh" 21978.pdf', "file_id": "1"},
            {"is_phieu_trinh": "0", "hdd_file": "/f2.pdf", "name": "Phieu gop y 19 trang.pdf", "file_id": "2"},
            {"is_phieu_trinh": "0", "hdd_file": "/f3.jpg", "name": "Mo hinh phat trien.jpg", "file_id": "3"},
        ]

        dls = [
            _FakeDownload('Cong van "chinh" 21978.pdf', b"%PDF-1.4 main"),
            _FakeDownload("Phieu gop y 19 trang.pdf", b"%PDF-1.4 scan"),
            _FakeDownload("Mo hinh phat trien.jpg", b"\xff\xd8\xff\xe0img"),
        ]

        # Giả lập file thứ 1 đến ở poll 4, file 2 ở poll 6, file 3 đến trễ ở poll 9
        emitted = set()

        def _on_wait(call_num):
            if call_num == 4 and 0 not in emitted:
                emitted.add(0)
                page.emit("download", dls[0])
            elif call_num == 6 and 1 not in emitted:
                emitted.add(1)
                page.emit("download", dls[1])
            elif call_num == 9 and 2 not in emitted:
                emitted.add(2)
                page.emit("download", dls[2])

        page.on_wait = _on_wait
        downloader = Downloader(context=ctx)

        files = downloader.download_via_browser(docid="2775906", dest_folder=dest_dir, page=page)
        self.assertEqual(len(page.triggered_filedownloads), 3)
        self.assertEqual(page.triggered_filedownloads[0][1], 'Cong van "chinh" 21978.pdf')
        self.assertEqual(len(files), 3)

    def test_download_zip_direct_saves_single_pdf_response(self):
        """Nếu download_all.jsp trả về trực tiếp file PDF (không nén ZIP), vẫn phải lưu thành công."""
        dest_dir = os.path.join(self.test_dir, "direct_pdf")
        ctx = _FakeContext()
        downloader = Downloader(context=ctx)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = b"%PDF-1.4 " + b"A" * 200
        mock_resp.headers = {"content-disposition": 'attachment; filename="21696_VP-DMPT.pdf"'}

        with patch("core.downloader.requests.get", return_value=mock_resp):
            files = downloader.download_zip_direct(
                docid="2775904",
                dest_folder=dest_dir,
                page_url="https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi",
            )

        self.assertIsNotNone(files)
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].endswith("21696_VP-DMPT.pdf"))
        self.assertTrue(os.path.exists(files[0]))
        self.assertEqual(downloader.last_error, "")

    def test_naming_omits_summary_cleanly_when_budget_too_small(self):
        """Khi ngân sách còn lại cho tóm tắt < 4 ký tự, bỏ phần tóm tắt thay vì cắt cụt dở dang (_Gó.pdf)."""
        fmt = NameFormatter()
        name = fmt.build_file_name(
            date_str="02/10/2026",
            loai_vb="Công văn",
            co_quan="Sở XD",
            tom_tat="Góp ý đề xuất triển khai Dự án",
            so_ky_hieu="21978/SXD-QLQH",
            extension=".pdf",
            max_len=45,
        )
        # Prefix "02.10.26_Công văn_21978-SXD-QLQH_Sở XD_" (39) + ".pdf" (4) = 43 -> avail_len = 2 < 4
        self.assertEqual(name, "02.10.26_Công văn_21978-SXD-QLQH_Sở XD.pdf")
        self.assertNotIn("_Gó", name)


if __name__ == "__main__":
    unittest.main()

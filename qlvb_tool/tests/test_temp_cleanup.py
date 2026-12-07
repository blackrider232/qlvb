import io
import os
import sys
import shutil
import tempfile
import unittest
import zipfile
from unittest.mock import MagicMock, patch

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.downloader import Downloader, classify_download_bytes
from core.orchestrator import QLVBOrchestrator, cleanup_stale_temp_files


class FakeDownload:
    def __init__(self, filename: str, payload: bytes):
        self.suggested_filename = filename
        self.payload = payload
        self.save_calls = 0
        self.delete_calls = 0

    def save_as(self, path: str):
        self.save_calls += 1
        with open(path, "wb") as f:
            f.write(self.payload)

    def delete(self):
        self.delete_calls += 1


class FakePage:
    def __init__(self, context=None):
        self.context = context
        self.frames = []
        self.listeners = {}
        self.closed = False
        self.url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"
        self.on_trigger = None

    def on(self, event: str, handler):
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler):
        handlers = self.listeners.get(event, [])
        if handler in handlers:
            handlers.remove(handler)

    def emit(self, event: str, arg):
        for h in list(self.listeners.get(event, [])):
            h(arg)

    def evaluate(self, script: str):
        if "typeof window.allFileDownload" in script:
            return True
        if "allFileDownload(" in script and self.on_trigger:
            self.on_trigger()
        return None

    def wait_for_timeout(self, ms: int):
        pass

    def close(self):
        self.closed = True

    def is_closed(self):
        return self.closed


class FakeContext:
    def __init__(self):
        self.pages = []
        self.listeners = {}

    def on(self, event: str, handler):
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler):
        handlers = self.listeners.get(event, [])
        if handler in handlers:
            handlers.remove(handler)

    def emit(self, event: str, arg):
        for h in list(self.listeners.get(event, [])):
            h(arg)

    def cookies(self, urls=None):
        return [{"name": "JSESSIONID", "value": "abc"}]


class TestTempCleanup(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="qlvb_test_suite_")

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_download_via_browser_no_listener_leak_and_cleans_artifacts(self):
        """Gọi download_via_browser nhiều lần không được rò rỉ listener, phải xóa artifact và đóng popup tab."""
        ctx = FakeContext()
        main_page = FakePage(context=ctx)
        ctx.pages.append(main_page)
        downloader = Downloader(context=ctx)

        downloads = []
        popups = []

        for idx in range(5):
            dest_dir = os.path.join(self.test_dir, f"doc_{idx}")
            dl = FakeDownload(f"vanban_{idx}.pdf", b"%PDF-1.4 test")
            popup = FakePage(context=ctx)
            downloads.append(dl)
            popups.append(popup)

            def _trigger(current_dl=dl, current_popup=popup):
                ctx.emit("page", current_popup)
                current_popup.emit("download", current_dl)

            main_page.on_trigger = _trigger
            files = downloader.download_via_browser(docid=str(100 + idx), dest_folder=dest_dir, page=main_page)

            self.assertEqual(len(files), 1)
            self.assertTrue(os.path.exists(files[0]))
            self.assertEqual(dl.save_calls, 1)
            self.assertEqual(dl.delete_calls, 1)
            self.assertTrue(popup.closed)
            self.assertEqual(len(main_page.listeners.get("download", [])), 0)
            self.assertEqual(len(popup.listeners.get("download", [])), 0)
            self.assertEqual(len(ctx.listeners.get("page", [])), 0)

    def test_classify_download_bytes_office_and_zip_without_temp_files(self):
        """Nhận diện đúng .docx, .xlsx, .zip trực tiếp trên RAM."""
        def _make_zip(entries):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                for name, data in entries.items():
                    z.writestr(name, data)
            return buf.getvalue()

        self.assertEqual(classify_download_bytes(_make_zip({"word/document.xml": b"<w/>"})), ".docx")
        self.assertEqual(classify_download_bytes(_make_zip({"xl/workbook.xml": b"<x/>"})), ".xlsx")
        self.assertEqual(classify_download_bytes(_make_zip({"readme.txt": b"hello"})), ".zip")

    def test_download_zip_direct_in_memory_without_temp_zip(self):
        """download_zip_direct phải giải nén từ RAM mà không tạo file .zip tạm."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("vanban.pdf", b"%PDF-1.4 content")
            z.writestr("phuluc.docx", b"docx content")
        zip_bytes = buf.getvalue()

        ctx = FakeContext()
        downloader = Downloader(context=ctx)
        dest_dir = os.path.join(self.test_dir, "zip_out")

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = zip_bytes

        with patch("core.downloader.requests.get", return_value=mock_resp), \
             patch("tempfile.NamedTemporaryFile", side_effect=AssertionError("Không được tạo NamedTemporaryFile")):
            extracted = downloader.download_zip_direct(
                docid="999",
                dest_folder=dest_dir,
                page_url="https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"
            )

        self.assertIsNotNone(extracted)
        self.assertEqual(len(extracted), 2)
        for p in extracted:
            self.assertTrue(os.path.exists(p))

    def test_cleanup_stale_temp_files(self):
        """cleanup_stale_temp_files phải xóa sạch qlvb_dl_* và .qlvb_tmp, giữ nguyên thư mục khác."""
        fake_tmp = os.path.join(self.test_dir, "fake_tmp")
        fake_base = os.path.join(self.test_dir, "fake_base")
        old_1 = os.path.join(fake_tmp, "qlvb_dl_abc123")
        old_2 = os.path.join(fake_tmp, "qlvb_dl_def456")
        unrelated = os.path.join(fake_tmp, "other_app_dir")
        staging = os.path.join(fake_base, ".qlvb_tmp")

        for d in [old_1, old_2, unrelated, staging]:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "sample.txt"), "w", encoding="utf-8") as f:
                f.write("data")

        with patch("core.orchestrator.tempfile.gettempdir", return_value=fake_tmp):
            cleaned = cleanup_stale_temp_files(base_dir=fake_base)

        self.assertEqual(cleaned, 3)
        self.assertFalse(os.path.exists(old_1))
        self.assertFalse(os.path.exists(old_2))
        self.assertFalse(os.path.exists(staging))
        self.assertTrue(os.path.exists(unrelated))

    def test_orchestrator_removes_staging_root_after_run(self):
        """QLVBOrchestrator phải dọn sạch thư mục .qlvb_tmp sau khi chạy xong."""
        base_dir = os.path.join(self.test_dir, "orch_out")
        os.makedirs(base_dir, exist_ok=True)

        db = MagicMock()
        db.get_all_records_for_report.return_value = []
        search_engine = MagicMock()
        search_engine.parse_current_table_rows.return_value = []
        search_engine.go_to_next_page.return_value = False
        downloader = MagicMock()
        summarizer = MagicMock()
        formatter = MagicMock()

        orch = QLVBOrchestrator(
            db=db,
            search_engine=search_engine,
            downloader=downloader,
            summarizer=summarizer,
            formatter=formatter,
            base_dir=base_dir
        )
        # Giả lập có file tạm còn tồn tại trong staging_root trước khi chạy xong
        os.makedirs(orch.staging_root, exist_ok=True)
        with open(os.path.join(orch.staging_root, "leftover.tmp"), "w", encoding="utf-8") as f:
            f.write("leftover")

        orch.run_single_search(keyword="test", target_dir=base_dir)
        self.assertFalse(os.path.exists(orch.staging_root))


if __name__ == "__main__":
    unittest.main()

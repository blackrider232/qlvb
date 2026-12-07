import os
import sys
import unittest
from unittest.mock import MagicMock, patch
import time

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.summarizer import DocumentSummarizer


class TestGeminiThreadSafety(unittest.TestCase):

    def test_summarizer_invalid_key_fallback(self):
        """Kiểm tra nếu API key sai, DocumentSummarizer tự động fallback sang rule-based mà không crash."""
        s = DocumentSummarizer(api_key="AIzaSyInvalidKeyTest123", model="gemini-2.5-flash", mode="full")
        res = s.summarize(
            trich_yeu="V/v bổ sung báo cáo Chương trình Xúc tiến đầu tư năm 2026",
            so_ky_hieu="123/STC",
            co_quan="Sở Tài chính",
            loai_vb="Công văn"
        )
        self.assertIn("tom_tat", res)
        self.assertEqual(res["method"], "rule_based (gemini_fallback)")
        self.assertIn("bổ sung", res["tom_tat"])

    def test_summarizer_off_mode(self):
        """Kiểm tra chế độ tắt AI dùng rule-based."""
        s = DocumentSummarizer(api_key="any_key", mode="off")
        res = s.summarize(
            trich_yeu="V/v phê duyệt kế hoạch vốn đầu tư công",
            so_ky_hieu="456/QĐ-UBND"
        )
        self.assertIn("tom_tat", res)
        self.assertEqual(res["method"], "rule_based")
        self.assertIn("phê duyệt kế hoạch", res["tom_tat"])

    def test_summarizer_secret_doc_skipped(self):
        """Văn bản có từ khóa MẬT không bao giờ được gửi lên Gemini API."""
        s = DocumentSummarizer(api_key="valid_or_invalid_key", mode="full", skip_secret=True)
        res = s.summarize(
            trich_yeu="Báo cáo tài liệu mật về an ninh kinh tế",
            so_ky_hieu="789/BC-CATP"
        )
        self.assertEqual(res["method"], "rule_based (secret_skipped)")


if __name__ == '__main__':
    unittest.main()

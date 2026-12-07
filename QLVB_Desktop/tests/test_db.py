import unittest
import os
import sys

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.db import Database


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.db_path = os.path.join(CURRENT_DIR, "tests", "test_index.db")
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.db = Database(self.db_path)

    def tearDown(self):
        self.db.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_save_and_has_document(self):
        self.assertFalse(self.db.has_document("123456"))
        self.db.save_document(
            docid="123456",
            so_ky_hieu="123/QĐ-UBND",
            ngay_ban_hanh="15/03/2024",
            loai_van_ban="Quyết định",
            co_quan_ban_hanh="UBND TP",
            trich_yeu_goc="Về việc phê duyệt chủ trương đầu tư",
            tom_tat_ai="Phê duyệt chủ trương đầu tư KĐT Tây Hồ Tây",
            confidence_ai=0.95
        )
        self.assertTrue(self.db.has_document("123456"))
        doc = self.db.get_document("123456")
        self.assertEqual(doc["so_ky_hieu"], "123/QĐ-UBND")
        self.assertEqual(doc["tom_tat_ai"], "Phê duyệt chủ trương đầu tư KĐT Tây Hồ Tây")

    def test_link_project_document(self):
        self.db.save_document(docid="123456", so_ky_hieu="123/QĐ-UBND")
        self.db.link_project_document(
            project_id="DA01",
            project_name="Khu đô thị Tây Hồ Tây",
            keyword_matched="Tây Hồ Tây",
            docid="123456",
            file_path="D:/test/file.pdf"
        )
        records = self.db.get_all_records_for_report()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["project_id"], "DA01")
        self.assertEqual(records[0]["keyword_matched"], "Tây Hồ Tây")


if __name__ == "__main__":
    unittest.main()

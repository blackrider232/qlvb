import os
import sys
import unittest

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.search import resolve_agency_for_search, normalize_date_input


class TestAgencyResolution(unittest.TestCase):

    def test_construction_department(self):
        self.assertEqual(resolve_agency_for_search("Sở XD"), "Sở Xây dựng")
        self.assertEqual(resolve_agency_for_search("sxd"), "Sở Xây dựng")
        self.assertEqual(resolve_agency_for_search("SXD"), "Sở Xây dựng")
        self.assertEqual(resolve_agency_for_search("so xay dung"), "Sở Xây dựng")
        self.assertEqual(resolve_agency_for_search("sở xây dựng"), "Sở Xây dựng")

    def test_finance_department(self):
        self.assertEqual(resolve_agency_for_search("Sở TC"), "Sở Tài chính")
        self.assertEqual(resolve_agency_for_search("stc"), "Sở Tài chính")
        self.assertEqual(resolve_agency_for_search("STC"), "Sở Tài chính")
        self.assertEqual(resolve_agency_for_search("so tai chinh"), "Sở Tài chính")

    def test_ubnd_city(self):
        self.assertEqual(resolve_agency_for_search("UBND TP"), "UBND thành phố Hà Nội")
        self.assertEqual(resolve_agency_for_search("ubnd tp hà nội"), "UBND thành phố Hà Nội")
        self.assertEqual(resolve_agency_for_search("UBND TP HN"), "UBND thành phố Hà Nội")
        self.assertEqual(resolve_agency_for_search("ủy ban nhân dân thành phố"), "UBND thành phố Hà Nội")

    def test_other_departments(self):
        self.assertEqual(resolve_agency_for_search("Sở KH&ĐT"), "Sở Kế hoạch và Đầu tư")
        self.assertEqual(resolve_agency_for_search("skhđt"), "Sở Kế hoạch và Đầu tư")
        self.assertEqual(resolve_agency_for_search("Sở QH-KT"), "Sở Quy hoạch - Kiến trúc")
        self.assertEqual(resolve_agency_for_search("sqhkt"), "Sở Quy hoạch - Kiến trúc")
        self.assertEqual(resolve_agency_for_search("Sở TN&MT"), "Sở Tài nguyên và Môi trường")
        self.assertEqual(resolve_agency_for_search("stnmt"), "Sở Tài nguyên và Môi trường")
        self.assertEqual(resolve_agency_for_search("Sở GTVT"), "Sở Giao thông vận tải")
        self.assertEqual(resolve_agency_for_search("sgtvt"), "Sở Giao thông vận tải")
        self.assertEqual(resolve_agency_for_search("Cục Thuế"), "Cục Thuế thành phố Hà Nội")

    def test_empty_or_unknown_agency(self):
        self.assertEqual(resolve_agency_for_search(""), "")
        self.assertEqual(resolve_agency_for_search("   "), "")
        self.assertEqual(resolve_agency_for_search("Công ty Cổ phần ABC"), "Công ty Cổ phần ABC")

    def test_date_normalization(self):
        self.assertEqual(normalize_date_input("2026-10-25"), "25/10/2026")
        self.assertEqual(normalize_date_input("2026/10/25"), "25/10/2026")
        self.assertEqual(normalize_date_input("5/9/2026"), "05/09/2026")
        self.assertEqual(normalize_date_input("25/10/2026"), "25/10/2026")


if __name__ == '__main__':
    unittest.main()

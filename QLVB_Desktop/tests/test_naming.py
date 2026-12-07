import unittest
import os
import sys

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from core.naming import NameFormatter
from core.summarizer import DocumentSummarizer
from core.main_file import separate_main_and_appendix_files


class TestNamingAndLogic(unittest.TestCase):
    def setUp(self):
        config_dir = os.path.join(CURRENT_DIR, "config")
        self.formatter = NameFormatter(config_dir=config_dir)
        self.summarizer = DocumentSummarizer(mode="off")

    def test_date_formatting(self):
        self.assertEqual(self.formatter.format_date_short("15/03/2024"), "15.03.24")
        self.assertEqual(self.formatter.format_date_short("02-04-2023"), "02.04.23")
        self.assertEqual(self.formatter.format_date_short("2026-10-24"), "24.10.26")

    def test_co_quan_abbreviation(self):
        self.assertEqual(self.formatter.normalize_co_quan("Ủy ban nhân dân thành phố Hà Nội"), "UBND TP")
        self.assertEqual(self.formatter.normalize_co_quan("Sở Kế hoạch và Đầu tư"), "Sở KH&ĐT")
        self.assertEqual(self.formatter.normalize_co_quan("Sở Quy hoạch - Kiến trúc"), "Sở QH-KT")
        self.assertEqual(self.formatter.normalize_co_quan("Ủy ban nhân dân quận Tây Hồ"), "UBND Q.Tây Hồ")

    def test_loai_van_ban(self):
        self.assertEqual(self.formatter.normalize_loai_van_ban("Quyết định", "123/QĐ-UBND"), "Quyết định")
        self.assertEqual(self.formatter.normalize_loai_van_ban("", "456/TB-VP"), "Thông báo")
        self.assertEqual(self.formatter.normalize_loai_van_ban("", "789/TTr-SKHĐT"), "Tờ trình")

    def test_full_filename_formatting(self):
        fname = self.formatter.build_file_name(
            date_str="15/03/2024",
            loai_vb="Quyết định",
            co_quan="UBND TP",
            tom_tat="Chấp thuận chủ trương đầu tư dự án KĐT Tây Hồ Tây",
            extension=".pdf",
            appendix_idx=0
        )
        self.assertEqual(fname, "15.03.24_Quyết định_UBND TP_Chấp thuận chủ trương đầu tư dự án KĐT Tây Hồ Tây.pdf")

    def test_appendix_naming(self):
        fname_pl1 = self.formatter.build_file_name(
            date_str="15/03/2024",
            loai_vb="Quyết định",
            co_quan="UBND TP",
            tom_tat="Chấp thuận chủ trương đầu tư dự án KĐT Tây Hồ Tây",
            extension=".pdf",
            appendix_idx=1
        )
        # Quy tắc mới: File phụ và phụ lục chỉ cần hiện ngày, loại văn bản (phụ lục...) và tóm tắt
        self.assertEqual(fname_pl1, "15.03.24_Phụ lục_Chấp thuận chủ trương đầu tư dự án KĐT Tây Hồ Tây.pdf")

    def test_rule_based_summary(self):
        raw = "V/v phê duyệt đồ án quy hoạch chi tiết xây dựng khu đô thị mới Tây Hồ Tây"
        summary = self.summarizer.rule_based_summary(raw)
        self.assertNotIn("V/v", summary)
        self.assertTrue(summary.startswith("phê duyệt"))

    def test_custom_format_pattern(self):
        # Mẫu gọn gàng: {ngay}_{so_kh}_{tom_tat}
        fname1 = self.formatter.build_file_name(
            date_str="25/10/2026",
            loai_vb="Quyết định",
            co_quan="UBND thành phố Hà Nội",
            tom_tat="Chấp thuận chủ trương đầu tư",
            so_ky_hieu="123/QĐ-UBND",
            format_pattern="[Gọn gàng] {ngay}_{so_kh}_{tom_tat}"
        )
        self.assertEqual(fname1, "25.10.26_123-QĐ-UBND_Chấp thuận chủ trương đầu tư.pdf")

        # Mẫu trích yếu gốc: {ngay}_{so_kh}_{co_quan}_{trich_yeu}
        fname2 = self.formatter.build_file_name(
            date_str="25/10/2026",
            loai_vb="Công văn",
            co_quan="Sở Tài chính",
            tom_tat="Ý kiến về vốn",
            so_ky_hieu="456/STC",
            format_pattern="{ngay}_{so_kh}_{co_quan}_{trich_yeu}",
            trich_yeu="Về việc tham gia ý kiến chủ trương đầu tư dự án"
        )
        self.assertEqual(fname2, "25.10.26_456-STC_Sở TC_Về việc tham gia ý kiến chủ trương đầu tư dự án.pdf")

        # Mẫu tên gốc: {ten_goc}
        fname3 = self.formatter.build_file_name(
            date_str="25/10/2026",
            loai_vb="Công văn",
            co_quan="UBND TP",
            tom_tat="Tóm tắt",
            original_filename="VB_Chinh_Thuc_123.pdf",
            format_pattern="[Nguyên bản] {ten_goc}"
        )
        self.assertEqual(fname3, "VB_Chinh_Thuc_123.pdf")

    def test_draft_and_phieu_trinh_recognition(self):
        # 1. Nhận diện Phiếu trình
        loai_pt1 = self.formatter.normalize_loai_van_ban("", "", trich_yeu="Phiếu trình giải quyết công việc dự án Tây Hồ")
        self.assertEqual(loai_pt1, "Phiếu trình")

        loai_pt2 = self.formatter.normalize_loai_van_ban("Phiếu xin ý kiến", "")
        self.assertEqual(loai_pt2, "Phiếu trình")

        # 2. Nhận diện Dự thảo khi thiếu số hiệu và ngày (is_draft=True)
        loai_draft = self.formatter.normalize_loai_van_ban("", "", trich_yeu="Kế hoạch phân bổ ngân sách", is_draft=True)
        self.assertEqual(loai_draft, "Dự thảo")

    def test_appendix_and_phieu_trinh_naming(self):
        # File phụ lục chỉ cần hiện ngày, loại văn bản (Phụ lục) và tóm tắt
        fname_pl = self.formatter.build_file_name(
            date_str="25/10/2026",
            loai_vb="Quyết định",
            co_quan="UBND TP",
            tom_tat="Chủ trương đầu tư",
            so_ky_hieu="123/QĐ-UBND",
            appendix_idx=1
        )
        self.assertEqual(fname_pl, "25.10.26_Phụ lục_Chủ trương đầu tư.pdf")

        fname_pl2 = self.formatter.build_file_name(
            date_str="25/10/2026",
            loai_vb="Quyết định",
            co_quan="UBND TP",
            tom_tat="Chủ trương đầu tư",
            so_ky_hieu="123/QĐ-UBND",
            appendix_idx=2
        )
        self.assertEqual(fname_pl2, "25.10.26_Phụ lục 2_Chủ trương đầu tư.pdf")

        # File đính kèm là Phiếu trình: ngày_Phiếu trình_tóm tắt
        fname_pt = self.formatter.build_file_name(
            date_str="25/10/2026",
            loai_vb="Quyết định",
            co_quan="UBND TP",
            tom_tat="Chủ trương đầu tư",
            so_ky_hieu="123/QĐ-UBND",
            appendix_idx=1,
            original_filename="Phieu_trinh_ky_lanh_dao.pdf"
        )
        self.assertEqual(fname_pt, "25.10.26_Phiếu trình_Chủ trương đầu tư.pdf")

        # File đính kèm là Tờ trình: ngày_Tờ trình_tóm tắt
        fname_tt = self.formatter.build_file_name(
            date_str="25/10/2026",
            loai_vb="Công văn",
            co_quan="Sở XD",
            tom_tat="Quy hoạch chi tiết",
            so_ky_hieu="456/SXD",
            appendix_idx=1,
            original_filename="To_trinh_so_12.pdf"
        )
        self.assertEqual(fname_tt, "25.10.26_Tờ trình_Quy hoạch chi tiết.pdf")

        # Văn bản dự thảo (bỏ trống số hiệu và ngày) đặt tên có chữ 'Dự thảo'
        fname_du_thao = self.formatter.build_file_name(
            date_str="",
            loai_vb="Dự thảo",
            co_quan="Sở KH&ĐT",
            tom_tat="Quy chế quản lý dự án",
            so_ky_hieu=""
        )
        self.assertTrue(fname_du_thao.startswith("Dự thảo_Sở KH&ĐT_"))

    def test_phieu_trinh_content_detection(self):
        from core.main_file import is_phieu_trinh, get_appendix_label

        # 1. Nhận diện từ chuỗi text trang 1
        sample_pt_text = """
        SỞ TÀI CHÍNH HÀ NỘI
        PHÒNG ĐẤU THẦU, THẨM ĐỊNH VÀ GIÁM SÁT ĐẦU TƯ
        CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM
        Độc lập - Tự do - Hạnh phúc
        PHIẾU TRÌNH GIẢI QUYẾT CÔNG VIỆC
        Kính gửi: Giám đốc Sở Tài chính; Phó Giám đốc Sở...
        I. ĐƠN VỊ TRÌNH
        1. Trích yếu hồ sơ/Nội dung công việc: Thẩm định kết quả lựa chọn nhà đầu tư
        II. Ý KIẾN CỦA ĐƠN VỊ TRÌNH
        """
        self.assertTrue(is_phieu_trinh("", text=sample_pt_text))

        # 2. Không phải phiếu trình
        sample_cv_text = """
        UBND THÀNH PHỐ HÀ NỘI
        SỞ TÀI CHÍNH
        Số: 1234/STC-ĐTTĐ
        CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM
        Độc lập - Tự do - Hạnh phúc
        V/v tham gia ý kiến chủ trương đầu tư
        """
        self.assertFalse(is_phieu_trinh("", text=sample_cv_text))

    def test_bao_cao_and_cong_van_detection(self):
        # 1. Nhận diện Báo cáo
        loai_bc = self.formatter.normalize_loai_van_ban("", "7356/BC-STC", trich_yeu="Báo cáo thẩm định kết quả lựa chọn nhà đầu tư")
        self.assertEqual(loai_bc, "Báo cáo")

        # 2. Nhận diện Công văn (trích yếu V/v...)
        loai_cv = self.formatter.normalize_loai_van_ban("", "1186/MTTQ-BTT", trich_yeu="V/v bổ sung báo cáo Chương trình Xúc tiến đầu tư")
        self.assertEqual(loai_cv, "Công văn")

    def test_doc_folder_and_new_default_naming(self):
        # Kiểm tra thứ tự mặc định mới: ngày_loại_số_cơquan_tómtắt
        folder_name = self.formatter.build_doc_folder_name(
            date_str="15/05/2026",
            loai_vb="Báo cáo",
            co_quan="Sở Tài chính",
            tom_tat="Thẩm định kết quả lựa chọn nhà đầu tư",
            so_ky_hieu="7356/BC-STC"
        )
        self.assertEqual(
            folder_name,
            "15.05.26_Báo cáo_7356-BC-STC_Sở TC_Thẩm định kết quả lựa chọn nhà đầu tư"
        )

        file_name = self.formatter.build_file_name(
            date_str="15/05/2026",
            loai_vb="Báo cáo",
            co_quan="Sở Tài chính",
            tom_tat="Thẩm định kết quả lựa chọn nhà đầu tư",
            so_ky_hieu="7356/BC-STC",
            extension=".pdf"
        )
        self.assertEqual(
            file_name,
            "15.05.26_Báo cáo_7356-BC-STC_Sở TC_Thẩm định kết quả lựa chọn nhà đầu tư.pdf"
        )

    def test_shorten_summary_and_folder_vs_file_length(self):
        # 1. Test helper shorten_summary
        long_tom = "Báo cáo mức lãi suất vốn vay và tiến độ thanh toán quỹ đất đối ứng dự án BT đầu tư xây dựng cầu Trần Hưng Đạo"
        short_tom = self.formatter.shorten_summary(long_tom, max_words=6, max_chars=28)
        self.assertLessEqual(len(short_tom), 28)
        self.assertTrue(short_tom.startswith("Báo cáo mức lãi suất"))

        # 2. Test thư mục cho phép tóm tắt dài (độ dài > 100 ký tự khi tóm tắt chi tiết)
        long_folder = self.formatter.build_doc_folder_name(
            date_str="11/09/2026",
            loai_vb="Công văn",
            co_quan="Sở Tài chính",
            tom_tat=long_tom,
            so_ky_hieu="15502/STC-HTĐT",
            max_len=135
        )
        # Thư mục chứa trọn vẹn tóm tắt dài (độ dài an toàn trong max_len)
        self.assertIn("dự án BT", long_folder)
        self.assertGreater(len(long_folder), 100)
        self.assertLessEqual(len(long_folder), 135)

        # 3. Test tên file bên trong thư mục được rút ngắn gọn gàng (<= 70 ký tự)
        short_file = self.formatter.build_file_name(
            date_str="11/09/2026",
            loai_vb="Công văn",
            co_quan="Sở Tài chính",
            tom_tat=short_tom,
            so_ky_hieu="15502/STC-HTĐT",
            extension=".pdf",
            max_len=70
        )
        self.assertLessEqual(len(short_file), 70)
        self.assertTrue(short_file.endswith(".pdf"))

        # 4. Test tên file phụ lục bên trong thư mục: nhãn Phụ lục đứng trước tóm tắt ngắn
        short_app = self.formatter.build_file_name(
            date_str="11/09/2026",
            loai_vb="Công văn",
            co_quan="Sở Tài chính",
            tom_tat=short_tom,
            so_ky_hieu="15502/STC-HTĐT",
            extension=".pdf",
            appendix_idx=1,
            max_len=70
        )
        self.assertIn("_Phụ lục_", short_app)
        self.assertLessEqual(len(short_app), 70)

    def test_appendix_distinct_summary(self):
        from core.main_file import clean_appendix_filename_title, extract_appendix_content_summary

        # 1. Test clean_appendix_filename_title
        t1 = clean_appendix_filename_title("Phu_luc_1_Danh_muc_du_an.xlsx")
        self.assertEqual(t1, "Danh muc du an")

        t2 = clean_appendix_filename_title("Bang_tinh_du_toan_xay_lap.xlsx")
        self.assertEqual(t2, "Bang tinh du toan xay lap")

        t3 = clean_appendix_filename_title("Phieu_trinh_ky_lanh_dao.pdf")
        self.assertEqual(t3, "ky lanh dao")

        t_bad = clean_appendix_filename_title("Attach_1234.pdf")
        self.assertEqual(t_bad, "")

        # 2. Test summarize_appendix
        # Trường hợp có tên file có nghĩa
        app_sum1 = self.summarizer.summarize_appendix(
            appendix_path="test/Bang_tinh_kinh_phi.xlsx",
            detected_type="Phụ lục",
            original_filename="Bang_tinh_kinh_phi.xlsx",
            main_summary="Chấp thuận chủ trương đầu tư KĐT Tây Hồ Tây"
        )
        self.assertIn("Bang tinh kinh phi", app_sum1)
        self.assertNotEqual(app_sum1, "Chấp thuận chủ trương đầu tư KĐT Tây Hồ Tây")

        # Trường hợp fallback không có text: không để giống hệt file chính
        app_sum_pt = self.summarizer.summarize_appendix(
            appendix_path="test/Attach_001.pdf",
            detected_type="Phiếu trình",
            original_filename="Attach_001.pdf",
            main_summary="Phê duyệt kế hoạch lựa chọn nhà thầu"
        )
        self.assertTrue(app_sum_pt.startswith("Ý kiến trình"))
        self.assertNotEqual(app_sum_pt, "Phê duyệt kế hoạch lựa chọn nhà thầu")

        # 3. Test tên file phụ sinh ra có tóm tắt riêng biệt
        pt_filename = self.formatter.build_file_name(
            date_str="25/10/2026",
            loai_vb="Quyết định",
            co_quan="UBND TP",
            tom_tat=app_sum_pt,
            so_ky_hieu="123/QĐ-UBND",
            appendix_idx=1,
            original_filename="Phieu_trinh.pdf"
        )
        self.assertEqual(pt_filename, f"25.10.26_Phiếu trình_{app_sum_pt}.pdf")


if __name__ == "__main__":
    unittest.main()

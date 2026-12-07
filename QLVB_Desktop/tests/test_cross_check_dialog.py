import os
import sys
import tkinter as tk
import unittest

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

import gui


class TestCrossCheckResultDialog(unittest.TestCase):

    def setUp(self):
        try:
            self.root = tk.Tk()
            self.root.withdraw()
        except tk.TclError as e:
            self.skipTest(f"Tkinter display unavailable: {e}")

    def tearDown(self):
        if getattr(self, "root", None):
            try:
                self.root.destroy()
            except Exception:
                pass

    def _sample_report(self, new_items=None, existing_items=None):
        if new_items is None:
            new_items = [
                {
                    "so_ky_hieu": "614/TB-VP",
                    "ngay": "25/09/2025",
                    "co_quan": "UBND thành phố Hà Nội",
                    "trich_yeu": "THÔNG BÁO Kết luận, chỉ đạo của Phó Chủ tịch UBND Thành phố Dương Đức Tuấn tại cuộc họp nghe báo cáo phương án đầu tư tuyến đường Nguyễn Hoàng Tôn kéo dài " + ("x" * 90),
                },
                {
                    "so_ky_hieu": "50/TTr-KHĐT",
                    "ngay": "05/06/2024",
                    "co_quan": "Sở Kế hoạch và Đầu tư",
                    "trich_yeu": "Về việc giao nhiệm vụ nghiên cứu lập Báo cáo nghiên cứu tiền khả thi",
                },
            ]
        if existing_items is None:
            existing_items = [
                {
                    "so_ky_hieu": "100/CV-STC",
                    "ngay": "01/03/2025",
                    "co_quan": "Sở Tài chính",
                    "trich_yeu": "Văn bản đã có trong thư mục",
                    "source": "index.db",
                    "matched_name": "01.03.25_Công văn_100-CV-STC_Sở TC.pdf",
                }
            ]
        return {
            "out_dir": r"H:\My Drive\Du lieu so hoa\Du an Nguyen Hoang Ton",
            "criteria_summary": "Trích yếu: 'nguyễn hoàng tôn'",
            "total_reported": len(new_items) + len(existing_items),
            "existing_count": len(existing_items),
            "new_count": len(new_items),
            "skipped_draft_count": 2,
            "truncated": False,
            "new": new_items,
            "existing": existing_items,
        }

    def test_dialog_is_resizable_maximizable_with_pinned_step3_footer(self):
        """Bảng đối chiếu Bước 2 phải phóng to được, không transient, ghim thanh nút Bước 3 ở đáy và cuộn ngang/dọc."""
        dlg = gui.CrossCheckResultDialog(self.root, self._sample_report())
        try:
            dlg.update_idletasks()
            dlg.update()

            self.assertEqual(dlg.wm_transient(), "")
            self.assertEqual(tuple(bool(x) for x in dlg.resizable()), (True, True))

            self.assertEqual(dlg.footer.pack_info().get("side"), "bottom")
            self.assertGreater(dlg.footer.winfo_height(), 0)

            self.assertIn("Đóng & Tải 2 văn bản mới (Bước 3)", dlg.btn_start_step3.cget("text"))
            self.assertIn("Đóng bảng để vào Bước 3", dlg.btn_close_step3.cget("text"))

            self.assertFalse(dlg._is_maximized)
            dlg._toggle_maximize()
            dlg.update_idletasks()
            self.assertTrue(dlg._is_maximized)
            self.assertIn("Thu gọn", dlg.btn_maximize.cget("text"))

            dlg._toggle_maximize()
            dlg.update_idletasks()
            self.assertFalse(dlg._is_maximized)
            self.assertIn("Phóng to", dlg.btn_maximize.cget("text"))

            self.assertEqual(len(dlg._trees), 2)
            for tree in dlg._trees:
                self.assertTrue(bool(tree.cget("yscrollcommand")))
                self.assertTrue(bool(tree.cget("xscrollcommand")))

            active_tree = dlg._trees[0]
            before_w = int(active_tree.column("trich_yeu", "width"))
            dlg._auto_fit_active_tree()
            after_w = int(active_tree.column("trich_yeu", "width"))
            self.assertGreater(after_w, before_w)

            first_iid = active_tree.get_children("")[0]
            active_tree.selection_set(first_iid)
            dlg._on_row_select(active_tree, False)
            self.assertIn("614/TB-VP", dlg.lbl_row_preview.cget("text"))

            dlg._sort_tree_column(active_tree, "ngay")
            sorted_dates = [active_tree.set(iid, "ngay") for iid in active_tree.get_children("")]
            self.assertEqual(sorted_dates, ["05/06/2024", "25/09/2025"])

            dlg._sort_tree_column(active_tree, "ngay")
            sorted_dates_desc = [active_tree.set(iid, "ngay") for iid in active_tree.get_children("")]
            self.assertEqual(sorted_dates_desc, ["25/09/2025", "05/06/2024"])
        finally:
            dlg.destroy()

    def test_dialog_when_no_new_documents_has_clear_close_button(self):
        """Khi không có văn bản mới, vẫn có nút đóng rõ ràng ở thanh đáy."""
        dlg = gui.CrossCheckResultDialog(self.root, self._sample_report(new_items=[]))
        try:
            dlg.update_idletasks()
            self.assertFalse(hasattr(dlg, "btn_start_step3"))
            self.assertIn("Đóng bảng", dlg.btn_close_step3.cget("text"))
            self.assertGreater(dlg.footer.winfo_height(), 0)
        finally:
            dlg.destroy()


if __name__ == "__main__":
    unittest.main()

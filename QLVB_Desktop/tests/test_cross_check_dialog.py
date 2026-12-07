import os
import sys
import tempfile
import tkinter as tk
import unittest

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

import gui
from core.crosscheck import cross_check_documents, make_document_selection_key
from core.db import Database
from core.naming import NameFormatter
from core.orchestrator import QLVBOrchestrator
from core.summarizer import DocumentSummarizer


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

            self.assertIn("Đóng & Tải 2 văn bản đã chọn (Bước 3)", dlg.btn_start_step3.cget("text"))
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
                self.assertEqual(tree["columns"][0], "chon")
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
        """Khi không có văn bản mới, nút Tải Bước 3 bị khóa cho tới khi người dùng tích chọn VB đã có để tải lại."""
        dlg = gui.CrossCheckResultDialog(self.root, self._sample_report(new_items=[]))
        try:
            dlg.update_idletasks()
            self.assertTrue(hasattr(dlg, "btn_start_step3"))
            self.assertEqual(str(dlg.btn_start_step3.cget("state")), "disabled")
            self.assertIn("Đóng bảng", dlg.btn_close_step3.cget("text"))
            self.assertGreater(dlg.footer.winfo_height(), 0)

            dlg._toggle_key(dlg._existing_keys[0])
            dlg.update_idletasks()
            self.assertEqual(str(dlg.btn_start_step3.cget("state")), "normal")
            self.assertIn("Đóng & Tải 1 văn bản đã chọn (Bước 3)", dlg.btn_start_step3.cget("text"))
        finally:
            dlg.destroy()

    def test_dialog_selection_toggles_bulk_actions_and_persists_to_parent(self):
        """Cho phép chọn/bỏ từng văn bản, thao tác Chọn tất cả/Bỏ chọn/Đảo chọn và lưu lựa chọn khi đóng."""
        saved_plans = []
        setattr(self.root, "apply_cross_check_selection", lambda plan: saved_plans.append(plan))
        dlg = gui.CrossCheckResultDialog(self.root, self._sample_report())
        try:
            dlg.update_idletasks()
            initial_plan = dlg.get_selection_plan()
            self.assertEqual(initial_plan["selected_new_count"], 2)
            self.assertEqual(initial_plan["skipped_new_count"], 0)
            self.assertEqual(initial_plan["selected_existing_count"], 0)

            # Bỏ chọn văn bản mới đầu tiên
            dlg._toggle_key(dlg._new_keys[0])
            plan_after_one = dlg.get_selection_plan()
            self.assertEqual(plan_after_one["selected_new_count"], 1)
            self.assertEqual(plan_after_one["excluded_keys"], [dlg._new_keys[0]])
            self.assertIn("Đóng & Tải 1 văn bản đã chọn (Bước 3)", dlg.btn_start_step3.cget("text"))

            # Bỏ chọn tất cả trên tab Mới -> nút Tải bị disabled
            dlg._set_active_tab_selection(False)
            self.assertEqual(dlg.get_selection_plan()["selected_total"], 0)
            self.assertEqual(str(dlg.btn_start_step3.cget("state")), "disabled")

            # Đảo chọn -> cả 2 văn bản mới được chọn lại
            dlg._invert_active_tab_selection()
            self.assertEqual(dlg.get_selection_plan()["selected_new_count"], 2)
            self.assertEqual(str(dlg.btn_start_step3.cget("state")), "normal")

            # Bỏ chọn lại 1 VB mới và tích chọn 1 VB đã có để tải lại
            dlg._toggle_key(dlg._new_keys[1])
            dlg._notebook.select(dlg._tab_existing)
            dlg._set_active_tab_selection(True)
            final_plan = dlg.get_selection_plan()
            self.assertEqual(final_plan["excluded_keys"], [dlg._new_keys[1]])
            self.assertEqual(final_plan["force_keys"], [dlg._existing_keys[0]])
            self.assertEqual(final_plan["selected_total"], 2)

            dlg._close_dialog()
            self.assertEqual(len(saved_plans), 1)
            self.assertEqual(saved_plans[0]["excluded_keys"], [dlg._new_keys[1]])
            self.assertEqual(saved_plans[0]["force_keys"], [dlg._existing_keys[0]])
        finally:
            try:
                delattr(self.root, "apply_cross_check_selection")
            except Exception:
                pass
            if dlg.winfo_exists():
                dlg.destroy()


class TestOrchestratorSelectionFiltering(unittest.TestCase):

    def test_crosscheck_emits_selection_keys_and_orchestrator_filters(self):
        """cross_check_documents tạo selection_key và run_single_search tôn trọng excluded_doc_keys / force_download_keys."""
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "out")
            os.makedirs(out_dir, exist_ok=True)
            existing_pdf = os.path.join(out_dir, "01.03.25_Cong van_100-CV-STC_So TC.pdf")
            with open(existing_pdf, "wb") as f:
                f.write(b"%PDF-1.4\n%test\n")

            db = Database(os.path.join(out_dir, "index.db"))
            try:
                db.save_document(
                    docid="doc_exist",
                    so_ky_hieu="100/CV-STC",
                    ngay_ban_hanh="01/03/2025",
                    loai_van_ban="Công văn",
                    co_quan_ban_hanh="Sở Tài chính",
                    trich_yeu_goc="Văn bản đã có",
                    tom_tat_ai="",
                    confidence_ai=1.0,
                    main_file_path=existing_pdf,
                    file_count=1,
                )

                rows = [
                    {
                        "row_index": 0,
                        "title_cell_idx": 1,
                        "direct_docid": "doc_skip",
                        "so_ky_hieu": "10/CV-SKH",
                        "ngay": "10/03/2025",
                        "co_quan": "Sở Tài chính",
                        "loai_van_ban": "Công văn",
                        "trich_yeu": "Văn bản mới nhưng bị bỏ chọn",
                        "found_date_col": True,
                    },
                    {
                        "row_index": 1,
                        "title_cell_idx": 1,
                        "direct_docid": "doc_keep",
                        "so_ky_hieu": "20/CV-SKH",
                        "ngay": "11/03/2025",
                        "co_quan": "Sở Tài chính",
                        "loai_van_ban": "Công văn",
                        "trich_yeu": "Văn bản mới được chọn tải",
                        "found_date_col": True,
                    },
                    {
                        "row_index": 2,
                        "title_cell_idx": 1,
                        "direct_docid": "doc_exist",
                        "so_ky_hieu": "100/CV-STC",
                        "ngay": "01/03/2025",
                        "co_quan": "Sở Tài chính",
                        "loai_van_ban": "Công văn",
                        "trich_yeu": "Văn bản đã có",
                        "found_date_col": True,
                    },
                ]

                report = cross_check_documents(rows, out_dir)
                self.assertEqual(report["new_count"], 2)
                self.assertEqual(report["existing_count"], 1)
                self.assertEqual(report["new"][0]["selection_key"], "id:doc_skip")
                self.assertEqual(report["existing"][0]["selection_key"], "id:doc_exist")

                class FakeSearch:
                    page = None

                    def is_session_expired(self):
                        return False

                    def navigate_to_tra_cuu(self, force_reload=False):
                        return True

                    def fill_search_form(self, **kwargs):
                        return True

                    def trigger_search(self, **kwargs):
                        return True

                    def wait_for_table_loaded(self, timeout_sec=6.0):
                        return True

                    def ensure_page_size_100(self):
                        return True

                    def parse_current_table_rows(self):
                        return rows

                    def go_to_next_page(self):
                        return False

                    def get_attachment_candidates(self):
                        return [{"name": "van_ban.pdf", "text": "van_ban.pdf"}]

                    def close_detail_modal(self):
                        return None

                class FakeDownloader:
                    def __init__(self):
                        self.downloaded_docids = []

                    def download_document_files(self, docid, dest_folder, page=None):
                        self.downloaded_docids.append(docid)
                        os.makedirs(dest_folder, exist_ok=True)
                        f_path = os.path.join(dest_folder, f"{docid}.pdf")
                        with open(f_path, "wb") as fp:
                            fp.write(b"%PDF-1.4\n%downloaded\n")
                        return [f_path]

                fake_dl = FakeDownloader()
                orch = QLVBOrchestrator(
                    db=db,
                    search_engine=FakeSearch(),
                    downloader=fake_dl,
                    summarizer=DocumentSummarizer(mode="off"),
                    formatter=NameFormatter(config_dir=os.path.join(CURRENT_DIR, "config")),
                    base_dir=out_dir,
                    require_doc_date=True,
                )

                res = orch.run_single_search(
                    keyword="test",
                    target_dir=out_dir,
                    excluded_doc_keys={make_document_selection_key(docid="doc_skip")},
                    force_download_keys={make_document_selection_key(docid="doc_exist")},
                )

                self.assertEqual(res["total_downloaded"], 2)
                self.assertEqual(fake_dl.downloaded_docids, ["doc_keep", "doc_exist"])
                self.assertNotIn("doc_skip", fake_dl.downloaded_docids)
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()

import gc
import os
import sys
import shutil
import tempfile
import time
import hashlib
from typing import List, Callable, Optional, Dict, Any

from .projects import Project
from .db import Database
from .naming import NameFormatter
from .summarizer import DocumentSummarizer
from .downloader import Downloader
from .search import SearchEngine
from .main_file import separate_main_and_appendix_files, detect_file_doc_type, get_appendix_label
from .report import generate_excel_report
from .crosscheck import FolderInventory, make_document_selection_key


SAFE_MAX_PATH = 245


def to_win_long_path(path: str) -> str:
    """Hỗ trợ đường dẫn dài trên Windows để tránh WinError 3 khi path dài."""
    if not path:
        return path
    abs_p = os.path.abspath(path)
    if sys.platform.startswith("win") and not abs_p.startswith("\\\\?\\"):
        if abs_p.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_p[2:]
        return "\\\\?\\" + abs_p
    return abs_p


def compute_safe_path_budgets(target_dir: str, max_path: int = SAFE_MAX_PATH) -> Dict[str, Any]:
    """Tính ngân sách độ dài thư mục con và tên file sao cho tổng đường dẫn luôn <= max_path."""
    target_dir_len = len(os.path.abspath(target_dir))
    avail_240 = 240 - target_dir_len - 2
    if avail_240 >= 105:
        max_file_len = min(70, max(45, avail_240 // 3))
        max_folder_len = min(135, max(60, avail_240 - max_file_len))
        return {
            "use_doc_subfolder": True,
            "max_folder_len": max_folder_len,
            "max_file_len": max_file_len,
            "target_max_path": 240,
        }

    avail_total = max_path - target_dir_len - 2
    if avail_total >= 48:
        max_folder_len = min(135, max(24, int(avail_total * 0.56)))
        max_file_len = min(70, max(20, avail_total - max_folder_len))
        return {
            "use_doc_subfolder": True,
            "max_folder_len": max_folder_len,
            "max_file_len": max_file_len,
            "target_max_path": max_path,
        }

    avail_flat = max(12, min(70, max_path - target_dir_len - 1))
    return {
        "use_doc_subfolder": False,
        "max_folder_len": 0,
        "max_file_len": avail_flat,
        "target_max_path": max_path,
    }


def compute_file_len_budget(doc_dir: str, max_file_cap: int = 70, target_max_path: int = SAFE_MAX_PATH) -> int:
    """Tính ngân sách độ dài tối đa cho tên file trong doc_dir theo target_max_path."""
    remaining = target_max_path - len(os.path.abspath(doc_dir)) - 1
    return max(12, min(max_file_cap, remaining))


def clamp_filename_to_max_path(
    doc_dir: str,
    file_name: str,
    max_path: int = SAFE_MAX_PATH,
    ensure_unique: bool = False,
) -> str:
    """Cắt gọn tên file nhưng giữ nguyên phần mở rộng để đường dẫn tuyệt đối không vượt max_path."""
    stem, ext = os.path.splitext(file_name)
    max_name_len = max(len(ext) + 4, max_path - len(os.path.abspath(doc_dir)) - 1)

    def _fit(base_stem: str, suffix_tag: str = "") -> str:
        allowed_stem = max(1, max_name_len - len(suffix_tag) - len(ext))
        if len(base_stem) <= allowed_stem:
            trimmed = base_stem
        else:
            trimmed = base_stem[:allowed_stem].rstrip(" ._-")
            if not trimmed:
                trimmed = base_stem[:allowed_stem]
        return f"{trimmed}{suffix_tag}{ext}"

    candidate = _fit(stem)
    if ensure_unique:
        idx = 2
        while os.path.exists(to_win_long_path(os.path.join(doc_dir, candidate))):
            candidate = _fit(stem, f"_{idx}")
            idx += 1
    return candidate


def calculate_sha256(file_path: str) -> str:
    h = hashlib.sha256()
    with open(to_win_long_path(file_path), "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def safe_rmtree(path: str, retries: int = 3, delay: float = 0.15) -> bool:
    """Xóa thư mục an toàn trên Windows có thử lại nếu file vừa đóng chưa nhả handle."""
    if not path:
        return True
    long_p = to_win_long_path(path)
    if not os.path.exists(long_p):
        return True
    for _ in range(max(1, retries)):
        try:
            shutil.rmtree(long_p, ignore_errors=False)
            return True
        except Exception:
            gc.collect()
            time.sleep(delay)
    shutil.rmtree(long_p, ignore_errors=True)
    return not os.path.exists(long_p)


def cleanup_stale_temp_files(base_dir: Optional[str] = None) -> int:
    """Dọn sạch các thư mục tạm qlvb_dl_* cũ trong %TEMP% và .qlvb_tmp trong base_dir."""
    cleaned = 0
    tmp_root = tempfile.gettempdir()
    try:
        for entry in os.listdir(tmp_root):
            if entry.startswith("qlvb_dl_"):
                full_p = os.path.join(tmp_root, entry)
                if os.path.isdir(full_p) and safe_rmtree(full_p):
                    cleaned += 1
    except Exception:
        pass

    if base_dir:
        staging_p = os.path.join(base_dir, ".qlvb_tmp")
        if os.path.exists(to_win_long_path(staging_p)) and safe_rmtree(staging_p):
            cleaned += 1

    return cleaned


class QLVBOrchestrator:
    """Bộ điều phối toàn bộ chu trình tìm kiếm, tải, tóm tắt và lưu trữ văn bản."""

    def __init__(
        self,
        db: Database,
        search_engine: SearchEngine,
        downloader: Downloader,
        summarizer: DocumentSummarizer,
        formatter: NameFormatter,
        base_dir: str,
        delay_range: tuple = (1.5, 3.0),
        require_doc_date: bool = True,
        naming_format: Optional[str] = None,
        log_callback: Optional[Callable[[str], None]] = None,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        session_timeout_callback: Optional[Callable[[], bool]] = None
    ):
        self.db = db
        self.search = search_engine
        self.downloader = downloader
        self.summarizer = summarizer
        self.formatter = formatter
        self.base_dir = base_dir
        self.staging_root = os.path.join(tempfile.gettempdir(), f"qlvb_dl_{os.getpid()}")
        self.delay_range = delay_range
        self.require_doc_date = require_doc_date
        self.naming_format = naming_format
        self.log_callback = log_callback or self._safe_print
        self.progress_callback = progress_callback
        self.session_timeout_callback = session_timeout_callback
        self.is_stopped = False
        self._folder_inventories: Dict[str, FolderInventory] = {}
        if self.downloader is not None and hasattr(self.downloader, "log_callback") and getattr(self.downloader, "log_callback", None) is None:
            self.downloader.log_callback = self.log

    def _get_inventory(self, target_dir: str) -> FolderInventory:
        key = os.path.abspath(target_dir or self.base_dir or "")
        if key not in self._folder_inventories:
            self._folder_inventories[key] = FolderInventory(key)
        return self._folder_inventories[key]

    @staticmethod
    def _safe_print(msg: str):
        try:
            print(msg)
        except (UnicodeEncodeError, Exception):
            try:
                sys.stdout.buffer.write((str(msg) + "\n").encode("utf-8", errors="replace"))
                sys.stdout.buffer.flush()
            except Exception:
                pass

    def log(self, msg: str):
        try:
            self.log_callback(msg)
        except Exception:
            self._safe_print(msg)

    def stop(self):
        self.is_stopped = True

    def check_and_handle_session(self):
        """Kiểm tra và xử lý khi phiên làm việc bị hết hạn."""
        if self.search.is_session_expired():
            self.log("[!] CẢNH BÁO: Phiên đăng nhập đã hết hạn hoặc bị đăng xuất!")
            if self.session_timeout_callback:
                self.session_timeout_callback()
            else:
                self.log(">>> Vui lòng đăng nhập lại trên cửa sổ trình duyệt để tiếp tục...")
                while not self.is_stopped and self.search.is_session_expired():
                    time.sleep(3.0)
            self.log("[+] Đã kết nối lại phiên làm việc thành công!")

    def process_document_record(
        self,
        row_info: Dict[str, Any],
        project_id: str,
        project_name: str,
        keyword_matched: str,
        target_dir: str,
        seen_docids: set,
        excluded_doc_keys: Optional[set] = None,
        force_download_keys: Optional[set] = None
    ) -> bool:
        """Xử lý tải và lưu một văn bản cụ thể. Trả về True nếu tải mới thành công."""
        self.check_and_handle_session()
        if self.is_stopped:
            return False

        trich_yeu = row_info.get("trich_yeu", "")
        ngay = (row_info.get("ngay") or "").strip()
        so_kh = row_info.get("so_ky_hieu", "")
        cq_ban_hanh = row_info.get("co_quan", "")
        loai_vb_raw = row_info.get("loai_van_ban", "")
        docid = row_info.get("direct_docid")

        # 0. Kiểm tra logic: Chỉ tải các văn bản nào đã có ngày văn bản trên hệ thống
        # Nếu cột ngày văn bản có trên bảng nhưng dòng này trống -> Bỏ qua ngay mà không cần mở modal
        if self.require_doc_date and row_info.get("found_date_col", False) and not ngay:
            self.log(f"      [Bỏ qua] {so_kh or trich_yeu[:50]}... -> Bỏ qua vì chưa có ngày văn bản trên hệ thống.")
            return False

        # Bỏ qua sớm nếu người dùng đã bỏ chọn ở Bước 2 (và đủ thông tin định danh trên dòng)
        early_keys = set()
        if docid:
            early_keys.add(make_document_selection_key(docid=docid))
        if so_kh and ngay:
            early_keys.add(make_document_selection_key(so_ky_hieu=so_kh, ngay=ngay, trich_yeu=trich_yeu))
        if early_keys and excluded_doc_keys and (early_keys & excluded_doc_keys):
            if not (force_download_keys and (early_keys & force_download_keys)):
                self.log(f"      [Bỏ qua theo lựa chọn] {so_kh or docid or trich_yeu[:40]} -> Người dùng đã bỏ chọn ở Bước 2.")
                return False

        # Nếu chưa có docid trực tiếp từ dòng (hoặc chưa có ngày khi bảng không có cột ngày rõ ràng), click mở chi tiết
        opened_modal = False
        if not docid or (not ngay and not row_info.get("found_date_col", False)):
            try:
                frame = self.search.get_target_frame()
                table_rows = frame.locator("table:visible tbody tr")
                click_row = table_rows.nth(row_info["row_index"])
                if click_row.is_visible(timeout=2000):
                    cells = click_row.locator("td").all()
                    click_target = cells[row_info["title_cell_idx"]] if cells and row_info["title_cell_idx"] < len(cells) else click_row
                    click_target.click()
                    opened_modal = True
                    time.sleep(1.0)
                    if not docid:
                        docid = self.search.extract_docid_from_detail()
                    if not ngay and hasattr(self.search, "extract_ngay_from_detail"):
                        detail_date = self.search.extract_ngay_from_detail()
                        if detail_date:
                            ngay = detail_date
                            row_info["ngay"] = ngay
            except Exception:
                pass

        # Văn bản được coi là chính thức khi có cả Số ký hiệu và Ngày ban hành hợp lệ
        has_number = bool(so_kh and so_kh.strip() and so_kh.strip() not in ["-", "..."])
        has_date = bool(ngay and ngay.strip() and ngay.strip() not in ["-", "00.00.00", "..."])
        is_official = has_number and has_date
        is_draft = not is_official

        # Nếu bật chế độ lọc văn bản chính thức (require_doc_date) thì bỏ qua dự thảo (thiếu số hiệu hoặc ngày)
        if self.require_doc_date and is_draft:
            missing_parts = []
            if not has_number: missing_parts.append("thiếu số ký hiệu")
            if not has_date: missing_parts.append("thiếu ngày ban hành")
            self.log(f"      [Bỏ qua] {so_kh or trich_yeu[:50]}... -> Bỏ qua vì là văn bản DỰ THẢO ({', '.join(missing_parts)}).")
            if opened_modal:
                self.search.close_detail_modal()
            return False

        if not docid:
            # Fallback tạo docid dựa trên số hiệu và trích yếu
            docid = hashlib.md5(f"{so_kh}_{ngay}_{trich_yeu}".encode()).hexdigest()[:12]

        if docid in seen_docids:
            self.search.close_detail_modal()
            return False
        seen_docids.add(docid)

        id_key = make_document_selection_key(docid=docid)
        meta_key = make_document_selection_key(so_ky_hieu=so_kh, ngay=ngay, trich_yeu=trich_yeu)
        candidate_keys = {k for k in (id_key, meta_key) if k}
        is_forced = bool(force_download_keys and (candidate_keys & force_download_keys))
        is_excluded = bool(excluded_doc_keys and (candidate_keys & excluded_doc_keys))

        if is_excluded and not is_forced:
            self.log(f"      [Bỏ qua theo lựa chọn] {so_kh or docid} -> Người dùng đã bỏ chọn ở Bước 2.")
            if opened_modal:
                self.search.close_detail_modal()
            return False
        if is_forced:
            self.log(f"      [Tải lại theo lựa chọn] {so_kh or docid} -> Tải lại theo yêu cầu người dùng ở Bước 2.")

        # 1. Khử trùng: Kiểm tra xem văn bản đã có trong DB và file thực sự còn trên ổ đĩa hay không
        if not is_forced and self.db.has_document(docid):
            existing_doc = self.db.get_document(docid)
            orig_main_path = existing_doc.get("main_file_path", "")
            all_files = self.db.get_files_by_docid(docid)

            has_real_disk_file = bool(orig_main_path and os.path.isfile(to_win_long_path(orig_main_path)))
            if not has_real_disk_file:
                for f_info in all_files:
                    rel_path = f_info.get("relative_path", "")
                    if not rel_path:
                        continue
                    src_cand = os.path.join(self.base_dir, rel_path)
                    dest_cand = os.path.join(target_dir, rel_path)
                    if os.path.isfile(to_win_long_path(src_cand)) or os.path.isfile(to_win_long_path(dest_cand)):
                        has_real_disk_file = True
                        break

            if has_real_disk_file:
                dest_main_path = ""

                # Sao chép trọn bộ các file thuộc văn bản vào thư mục dự án (giữ nguyên thư mục con của văn bản)
                for f_info in all_files:
                    rel_path = f_info.get("relative_path", "")
                    if rel_path:
                        src_f = os.path.join(self.base_dir, rel_path)
                        dest_f = os.path.join(target_dir, rel_path)
                        os.makedirs(to_win_long_path(os.path.dirname(dest_f)), exist_ok=True)
                        if os.path.exists(to_win_long_path(src_f)) and not os.path.exists(to_win_long_path(dest_f)):
                            shutil.copy2(to_win_long_path(src_f), to_win_long_path(dest_f))
                        if f_info.get("is_main"):
                            dest_main_path = dest_f

                if not dest_main_path and orig_main_path and os.path.exists(to_win_long_path(orig_main_path)):
                    doc_sub = os.path.basename(os.path.dirname(orig_main_path))
                    dest_dir = os.path.join(target_dir, doc_sub) if doc_sub != os.path.basename(target_dir) else target_dir
                    os.makedirs(to_win_long_path(dest_dir), exist_ok=True)
                    dest_main_path = os.path.join(dest_dir, os.path.basename(orig_main_path))
                    if not os.path.exists(to_win_long_path(dest_main_path)):
                        shutil.copy2(to_win_long_path(orig_main_path), to_win_long_path(dest_main_path))
                    if dest_dir and os.path.exists(to_win_long_path(dest_dir)) and not os.listdir(to_win_long_path(dest_dir)):
                        try:
                            os.rmdir(to_win_long_path(dest_dir))
                        except Exception:
                            pass

                self.db.link_project_document(
                    project_id=project_id,
                    project_name=project_name,
                    keyword_matched=keyword_matched,
                    docid=docid,
                    file_path=dest_main_path or orig_main_path,
                    status="Đã có từ trước"
                )
                self.log(f"      [Trùng lặp] Văn bản {so_kh or docid} đã tải -> Đồng bộ trọn bộ sang dự án")
                self.search.close_detail_modal()
                return False
            else:
                self.log(f"      [Tải lại] Văn bản {so_kh or docid} có trong DB nhưng file không còn trên ổ đĩa -> Tải lại")

        # 1b. Đối chiếu trực tiếp trên thư mục đích (kể cả khi chưa có trong index.db)
        existing_match = None
        if not is_forced:
            existing_match = self._get_inventory(target_dir).find_existing_match(
                docid=docid,
                so_ky_hieu=so_kh,
                ngay=ngay
            )
        if existing_match:
            matched_path = existing_match.get("matched_path", "")
            matched_name = existing_match.get("matched_name", "")
            norm_loai_exist = self.formatter.normalize_loai_van_ban(
                raw_type=loai_vb_raw,
                so_ky_hieu=so_kh,
                trich_yeu=trich_yeu,
                is_draft=is_draft
            )
            norm_cq_exist = self.formatter.normalize_co_quan(cq_ban_hanh)
            self.db.save_document(
                docid=docid,
                so_ky_hieu=so_kh,
                ngay_ban_hanh=ngay,
                loai_van_ban=norm_loai_exist,
                co_quan_ban_hanh=norm_cq_exist,
                trich_yeu_goc=trich_yeu,
                tom_tat_ai="",
                confidence_ai=1.0,
                main_file_path=matched_path,
                file_count=1
            )
            self.db.link_project_document(
                project_id=project_id,
                project_name=project_name,
                keyword_matched=keyword_matched,
                docid=docid,
                file_path=matched_path,
                status="Đã có trong thư mục"
            )
            self.log(f"      [Đã có sẵn] Văn bản {so_kh or docid} đã tồn tại trong thư mục ({matched_name}) -> Không tải lại")
            self.search.close_detail_modal()
            return False

        # 2. Tải văn bản mới qua cơ chế đa tầng
        self.log(f"      [Tải mới] {so_kh or '(chưa rõ số)'}: {trich_yeu[:60]}...")
        try:
            os.makedirs(to_win_long_path(self.staging_root), exist_ok=True)
            temp_extract_dir = os.path.join(self.staging_root, f"d_{int(time.time() * 1000)}")
            os.makedirs(to_win_long_path(temp_extract_dir), exist_ok=True)
        except OSError:
            temp_extract_dir = tempfile.mkdtemp(prefix="qlvb_dl_")
        doc_dir = None

        try:
            self.log(f"      [Bắt đầu tải] docid={docid}...")
            downloaded_files = self.downloader.download_document_files(
                docid=docid,
                dest_folder=temp_extract_dir,
                page=self.search.page
            )

            if not downloaded_files:
                dl_err = getattr(self.downloader, "last_error", "")
                self.log(f"        [!] Không tải được file đính kèm ({dl_err or 'hệ thống không phản hồi'})")
                self.search.close_detail_modal()
                return False

            self.log(f"        [+] Đã đón thành công {len(downloaded_files)} file đính kèm!")

            # Phân tách file chính và phụ lục
            main_temp, appendix_temps = separate_main_and_appendix_files(downloaded_files, so_kh)

            # Chuẩn hóa loại văn bản và cơ quan (nhận diện Phiếu trình, Phụ lục, Dự thảo)
            norm_loai = self.formatter.normalize_loai_van_ban(
                raw_type=loai_vb_raw,
                so_ky_hieu=so_kh,
                trich_yeu=trich_yeu,
                is_draft=is_draft
            )
            norm_cq = self.formatter.normalize_co_quan(cq_ban_hanh)

            # Tóm tắt cốt lõi qua Gemini AI / Rule-based
            summary_res = self.summarizer.summarize(
                trich_yeu=trich_yeu,
                so_ky_hieu=so_kh,
                co_quan=norm_cq,
                loai_vb=norm_loai,
                pdf_path=main_temp
            )
            core_summary = summary_res["tom_tat"]
            conf = summary_res.get("confidence", 1.0)
            method = summary_res.get("method", "")

            self.log(f"        -> Tóm tắt ({method}): '{core_summary}'")

            # Ngân sách độ dài an toàn cho Windows Explorer (tổng đường dẫn tuyệt đối <= 240/245 ký tự)
            budget = compute_safe_path_budgets(target_dir)
            target_max_path = budget["target_max_path"]
            use_doc_subfolder = budget["use_doc_subfolder"]

            if use_doc_subfolder:
                # Tóm tắt dài cho folder (ưu tiên tóm tắt chi tiết, đầy đủ ngữ cảnh)
                folder_summary = core_summary
                if trich_yeu and len(folder_summary) < 40:
                    cleaned_ty = self.summarizer.rule_based_summary(trich_yeu, max_words=20)
                    if len(cleaned_ty) > len(folder_summary):
                        folder_summary = cleaned_ty

                # Tạo thư mục riêng cho từng văn bản: ngày_loại_số_cơquan_tómtắt (tóm tắt dài)
                doc_folder_name = self.formatter.build_doc_folder_name(
                    date_str=ngay,
                    loai_vb=norm_loai,
                    co_quan=norm_cq,
                    tom_tat=folder_summary,
                    so_ky_hieu=so_kh,
                    max_len=budget["max_folder_len"],
                    format_pattern=self.naming_format,
                    trich_yeu=trich_yeu
                )
                doc_dir = os.path.join(target_dir, doc_folder_name)
                os.makedirs(to_win_long_path(doc_dir), exist_ok=True)
            else:
                doc_dir = target_dir
                self.log(
                    f"        [Đường dẫn dài] Thư mục đích dài {len(os.path.abspath(target_dir))} ký tự -> "
                    f"Lưu trực tiếp để đảm bảo <= {target_max_path} ký tự cho Windows."
                )

            # Ngân sách còn lại cho tên file để đảm bảo tuyệt đối doc_dir + file_name <= target_max_path ký tự
            file_cap = budget["max_file_len"] if target_max_path == 240 else 70
            avail_for_file = compute_file_len_budget(doc_dir, max_file_cap=file_cap, target_max_path=target_max_path)

            # Tóm tắt ngắn gọn dành riêng cho file bên trong folder (~20-25 ký tự)
            file_summary = self.formatter.shorten_summary(core_summary, max_words=6, max_chars=28)

            # Đặt tên và di chuyển file chính vào thư mục riêng của văn bản (tên file ngắn gọn)
            main_ext = os.path.splitext(main_temp)[1]
            final_main_name = self.formatter.build_file_name(
                date_str=ngay,
                loai_vb=norm_loai,
                co_quan=norm_cq,
                tom_tat=file_summary,
                so_ky_hieu=so_kh,
                extension=main_ext,
                appendix_idx=0,
                max_len=avail_for_file,
                format_pattern=self.naming_format,
                trich_yeu=trich_yeu,
                original_filename=os.path.basename(main_temp),
                file_path=main_temp
            )
            final_main_name = clamp_filename_to_max_path(
                doc_dir,
                final_main_name,
                max_path=target_max_path,
                ensure_unique=not use_doc_subfolder,
            )
            final_main_path = os.path.join(doc_dir, final_main_name)
            shutil.move(to_win_long_path(main_temp), to_win_long_path(final_main_path))

            # Đặt tên và di chuyển các file phụ lục vào thư mục riêng của văn bản (tóm tắt riêng biệt cho từng file)
            final_app_paths = []
            for a_idx, app_temp in enumerate(appendix_temps, start=1):
                app_ext = os.path.splitext(app_temp)[1]
                app_orig_name = os.path.basename(app_temp)
                app_type = detect_file_doc_type(app_temp) or get_appendix_label(app_temp, a_idx)

                # Tóm tắt nội dung RIÊNG BIỆT cho file phụ, không để giống hệt file chính
                app_summary = self.summarizer.summarize_appendix(
                    appendix_path=app_temp,
                    detected_type=app_type,
                    original_filename=app_orig_name,
                    doc_trich_yeu=trich_yeu,
                    main_summary=core_summary,
                    appendix_idx=a_idx
                )

                final_app_name = self.formatter.build_file_name(
                    date_str=ngay,
                    loai_vb=norm_loai,
                    co_quan=norm_cq,
                    tom_tat=app_summary,
                    so_ky_hieu=so_kh,
                    extension=app_ext,
                    appendix_idx=a_idx,
                    max_len=avail_for_file,
                    format_pattern=self.naming_format,
                    trich_yeu=trich_yeu,
                    original_filename=app_orig_name,
                    file_path=app_temp
                )
                final_app_name = clamp_filename_to_max_path(
                    doc_dir,
                    final_app_name,
                    max_path=target_max_path,
                    ensure_unique=True,
                )
                final_app_path = os.path.join(doc_dir, final_app_name)
                shutil.move(to_win_long_path(app_temp), to_win_long_path(final_app_path))
                final_app_paths.append(final_app_path)

            # Ghi vào DB
            self.db.save_document(
                docid=docid,
                so_ky_hieu=so_kh,
                ngay_ban_hanh=ngay,
                loai_van_ban=norm_loai,
                co_quan_ban_hanh=norm_cq,
                trich_yeu_goc=trich_yeu,
                tom_tat_ai=core_summary,
                confidence_ai=conf,
                main_file_path=final_main_path,
                file_count=len(downloaded_files)
            )

            self.db.link_project_document(
                project_id=project_id,
                project_name=project_name,
                keyword_matched=keyword_matched,
                docid=docid,
                file_path=final_main_path,
                status="Đã tải"
            )

            # Ghi nhận file hash
            main_hash = calculate_sha256(final_main_path)
            self.db.record_file(
                docid=docid,
                file_hash=main_hash,
                file_name=os.path.basename(final_main_path),
                file_type=main_ext,
                file_size=os.path.getsize(to_win_long_path(final_main_path)),
                is_main=True,
                relative_path=os.path.relpath(final_main_path, self.base_dir)
            )

            for f_app in final_app_paths:
                self.db.record_file(
                    docid=docid,
                    file_hash=calculate_sha256(f_app),
                    file_name=os.path.basename(f_app),
                    file_type=os.path.splitext(f_app)[1],
                    file_size=os.path.getsize(to_win_long_path(f_app)),
                    is_main=False,
                    relative_path=os.path.relpath(f_app, self.base_dir)
                )

            self._get_inventory(target_dir).register_downloaded(
                docid=docid,
                so_ky_hieu=so_kh,
                ngay=ngay,
                saved_path=final_main_path
            )
            self.log(f"        [OK] Đã lưu: {final_main_name}")
            return True

        except Exception as e:
            self.log(f"        [LỖI LƯU VĂN BẢN] {so_kh or docid}: {e}")
            # Fallback: Nếu đã tải được file về mà lỗi ở bước đặt tên/tóm tắt, vẫn cứu file gốc an toàn
            saved_any = False
            try:
                safe_so = self.formatter.sanitize_string(so_kh or docid) or "doc"
                fallback_target = doc_dir if (doc_dir and os.path.exists(to_win_long_path(doc_dir))) else target_dir
                for f in os.listdir(temp_extract_dir):
                    src_f = os.path.join(temp_extract_dir, f)
                    if os.path.isfile(src_f) and not f.endswith(".tmp") and not f.endswith(".crdownload"):
                        safe_f = self.formatter.sanitize_string(f)
                        fallback_name = clamp_filename_to_max_path(
                            fallback_target,
                            f"SAVED_{safe_so}_{safe_f}",
                            max_path=SAFE_MAX_PATH,
                            ensure_unique=True,
                        )
                        dest_f = os.path.join(fallback_target, fallback_name)
                        shutil.copy2(to_win_long_path(src_f), to_win_long_path(dest_f))
                        self.log(f"        [FALLBACK] Đã cứu file gốc về: {os.path.basename(dest_f)}")
                        saved_any = True
            except Exception:
                pass

            # Tuyệt đối không để lại thư mục trống trên ổ đĩa nếu việc lưu file thất bại
            if doc_dir and os.path.abspath(doc_dir) != os.path.abspath(target_dir) and os.path.exists(to_win_long_path(doc_dir)):
                try:
                    if not os.listdir(to_win_long_path(doc_dir)):
                        os.rmdir(to_win_long_path(doc_dir))
                except Exception:
                    pass

            return saved_any

        finally:
            safe_rmtree(temp_extract_dir)
            self.search.close_detail_modal()

    def _execute_search_with_retry(
        self,
        keyword: str = "",
        so_ky_hieu: str = "",
        co_quan: str = "",
        from_date: str = "",
        to_date: str = "",
    ):
        """Thực thi tìm kiếm và tự động nạp lại trang Tra cứu nếu bảng DOM cũ không chịu cập nhật."""
        fill_kwargs: Dict[str, Any] = {"keyword": keyword}
        if so_ky_hieu:
            fill_kwargs["so_ky_hieu"] = so_ky_hieu
        if co_quan:
            fill_kwargs["co_quan"] = co_quan
        fill_kwargs["from_date"] = from_date
        fill_kwargs["to_date"] = to_date

        self.search.fill_search_form(**fill_kwargs)
        snap = self.search.capture_search_snapshot() if hasattr(self.search, "capture_search_snapshot") else None
        self.search.trigger_search()
        if hasattr(self.search, "wait_for_search_results"):
            ok = self.search.wait_for_search_results(snap, timeout_sec=15.0)
            if not ok:
                try:
                    self.search.navigate_to_tra_cuu(force_reload=True)
                except TypeError:
                    self.search.navigate_to_tra_cuu()
                self.search.fill_search_form(**fill_kwargs)
                snap2 = self.search.capture_search_snapshot() if hasattr(self.search, "capture_search_snapshot") else None
                try:
                    self.search.trigger_search(prefer_click=True)
                except TypeError:
                    self.search.trigger_search()
                ok2 = self.search.wait_for_search_results(snap2, timeout_sec=15.0)
                if not ok2 and isinstance(snap2, dict) and snap2.get("had_rows"):
                    raise RuntimeError(
                        "Hệ thống QLVB chưa cập nhật kết quả tìm kiếm mới (vẫn giữ bảng kết quả của dự án trước). Vui lòng thử lại."
                    )
        else:
            self.search.wait_for_table_loaded(timeout_sec=6.0)
        self.search.ensure_page_size_100()
        self.search.wait_for_table_loaded(timeout_sec=4.0)

    def run_single_search(
        self,
        keyword: str = "",
        so_ky_hieu: str = "",
        co_quan: str = "",
        from_date: str = "",
        to_date: str = "",
        target_dir: Optional[str] = None,
        naming_format: Optional[str] = None,
        excluded_doc_keys: Optional[set] = None,
        force_download_keys: Optional[set] = None
    ) -> Dict[str, Any]:
        """Thực thi tìm kiếm và tải cho chế độ Tra cứu đơn lẻ (Tab 1)."""
        target_dir = target_dir or self.base_dir
        if naming_format:
            self.naming_format = naming_format
        os.makedirs(to_win_long_path(target_dir), exist_ok=True)
        seen_docids = set()
        total_downloaded = 0

        try:
            self.log(f"=== BẮT ĐẦU TRA CỨU ĐƠN LẺ ===")
            criteria = []
            if keyword: criteria.append(f"Trích yếu: '{keyword}'")
            if so_ky_hieu: criteria.append(f"Số ký hiệu: '{so_ky_hieu}'")
            if co_quan: criteria.append(f"Cơ quan: '{co_quan}'")
            if from_date or to_date: criteria.append(f"Thời gian: {from_date or '...'} -> {to_date or '...'}")
            self.log(f"  Tiêu chí: {' | '.join(criteria) if criteria else 'Tất cả'}")

            self._execute_search_with_retry(
                keyword=keyword,
                so_ky_hieu=so_ky_hieu,
                co_quan=co_quan,
                from_date=from_date,
                to_date=to_date,
            )

            match_label = keyword or so_ky_hieu or co_quan or "Tra cứu đơn lẻ"

            page_num = 1
            while not self.is_stopped:
                rows = self.search.parse_current_table_rows()
                if not rows:
                    self.log(f"  Trang {page_num}: Không tìm thấy dòng dữ liệu nào trên bảng.")
                else:
                    self.log(f"  Trang {page_num}: Bắt đầu xử lý {len(rows)} văn bản...")

                total_in_page = len(rows)
                for r_idx, row_info in enumerate(rows, start=1):
                    if self.is_stopped:
                        break
                    doc_name_preview = row_info.get("so_ky_hieu") or row_info.get("trich_yeu", "")[:35]
                    if self.progress_callback:
                        self.progress_callback(r_idx, total_in_page, f"Đang xử lý [{r_idx}/{total_in_page}]: {doc_name_preview}")

                    success = self.process_document_record(
                        row_info=row_info,
                        project_id="SINGLE",
                        project_name="Tra cứu đơn lẻ",
                        keyword_matched=match_label,
                        target_dir=target_dir,
                        seen_docids=seen_docids,
                        excluded_doc_keys=excluded_doc_keys,
                        force_download_keys=force_download_keys
                    )
                    if success:
                        total_downloaded += 1
                        if self.progress_callback:
                            self.progress_callback(r_idx, total_in_page, f"Đã xong [{r_idx}/{total_in_page}]: {doc_name_preview}")
                        time.sleep(1.2)
                    else:
                        if self.progress_callback:
                            self.progress_callback(r_idx, total_in_page, f"Đã bỏ qua/trùng [{r_idx}/{total_in_page}]: {doc_name_preview}")

                if not self.search.go_to_next_page():
                    break
                page_num += 1

            # Cập nhật báo cáo Excel
            report_path = os.path.join(target_dir, "Tong_hop_van_ban.xlsx")
            records = self.db.get_all_records_for_report()
            generate_excel_report(records, report_path)
            self.log(f"\n[HOÀN TẤT] Đã tải {total_downloaded} văn bản mới về: {target_dir}")

            return {
                "total_found": len(seen_docids),
                "total_downloaded": total_downloaded,
                "report_path": report_path
            }
        finally:
            safe_rmtree(self.staging_root)

    def run_projects(self, projects: List[Project]) -> Dict[str, Any]:
        """Thực thi danh sách các dự án từ Excel (Tab 2)."""
        active_projects = [p for p in projects if p.active]
        total_projects = len(active_projects)
        total_docs_found = 0
        new_docs_downloaded = 0

        try:
            self.log(f"=== BẮT ĐẦU XỬ LÝ {total_projects} DỰ ÁN HÀNG LOẠT ===")

            for p_idx, project in enumerate(active_projects, start=1):
                if self.is_stopped:
                    self.log("[!] Quá trình xử lý đã được yêu cầu dừng.")
                    break

                if self.progress_callback:
                    self.progress_callback(p_idx, total_projects, f"Đang xử lý [{p_idx}/{total_projects}]: {project.name}")

                self.log(f"\n[{p_idx}/{total_projects}] Dự án: {project.project_id} - {project.name}")

                safe_p_name = self.formatter.safe_folder_name(f"{project.project_id}_{project.name}")
                project_dir = os.path.join(self.base_dir, safe_p_name)
                os.makedirs(to_win_long_path(project_dir), exist_ok=True)

                seen_docids_in_project = set()

                for kw in project.keywords:
                    if self.is_stopped:
                        break

                    self.log(f"  -> Tìm kiếm từ khóa: '{kw}'")
                    self._execute_search_with_retry(
                        keyword=kw,
                        from_date=project.from_date,
                        to_date=project.to_date,
                    )

                    page_num = 1
                    while not self.is_stopped:
                        rows = self.search.parse_current_table_rows()
                        if not rows:
                            self.log(f"    Trang {page_num}: Không tìm thấy dòng dữ liệu nào trên bảng.")
                        else:
                            self.log(f"    Trang {page_num}: Bắt đầu xử lý {len(rows)} văn bản...")

                        total_in_rows = len(rows)
                        for r_idx, row_info in enumerate(rows, start=1):
                            if self.is_stopped:
                                break

                            total_docs_found += 1
                            doc_name_preview = row_info.get("so_ky_hieu") or row_info.get("trich_yeu", "")[:30]
                            if self.progress_callback:
                                self.progress_callback(r_idx, total_in_rows, f"Dự án [{p_idx}/{total_projects}] - Đang tải [{r_idx}/{total_in_rows}]: {doc_name_preview}")

                            success = self.process_document_record(
                                row_info=row_info,
                                project_id=project.project_id,
                                project_name=project.name,
                                keyword_matched=kw,
                                target_dir=project_dir,
                                seen_docids=seen_docids_in_project
                            )
                            if success:
                                new_docs_downloaded += 1
                                if self.progress_callback:
                                    self.progress_callback(r_idx, total_in_rows, f"Dự án [{p_idx}/{total_projects}] - Đã xong [{r_idx}/{total_in_rows}]: {doc_name_preview}")
                            time.sleep(1.2)

                        if not self.search.go_to_next_page():
                            break
                        page_num += 1

            # Tạo báo cáo Excel tổng hợp
            report_path = os.path.join(self.base_dir, "Tong_hop_van_ban.xlsx")
            records = self.db.get_all_records_for_report()
            generate_excel_report(records, report_path)
            self.log(f"\n[HOÀN TẤT] Đã xuất báo cáo tổng hợp tại: {report_path}")

            return {
                "total_projects": total_projects,
                "total_docs_found": total_docs_found,
                "new_docs_downloaded": new_docs_downloaded,
                "report_path": report_path
            }
        finally:
            safe_rmtree(self.staging_root)

import os
import re
import sqlite3
import sys
import unicodedata
from typing import Any, Dict, List, Optional, Tuple


_IGNORED_DIR_NAMES = {".qlvb_tmp", "__pycache__", ".git"}
_IGNORED_FILE_NAMES = {"index.db", "tong_hop_van_ban.xlsx"}
_DOC_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip", ".rar", ".7z", ".jpg", ".jpeg", ".png",
}


def _to_win_long_path(path: str) -> str:
    """Chuyển sang đường dẫn mở rộng \\\\?\\ trên Windows để đọc/kiểm tra file đường dẫn dài an toàn."""
    if not path:
        return path
    abs_p = os.path.abspath(path)
    if sys.platform.startswith("win") and not abs_p.startswith("\\\\?\\"):
        if abs_p.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_p[2:]
        return "\\\\?\\" + abs_p
    return abs_p


def normalize_doc_number_key(so_ky_hieu: str) -> str:
    """Chuẩn hóa số ký hiệu văn bản để đối chiếu an toàn giữa QLVB, DB và tên thư mục/tệp."""
    if not so_ky_hieu:
        return ""
    s = str(so_ky_hieu).strip().replace("đ", "d").replace("Đ", "d")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[/\\\-_.\s&]+", "-", s)
    s = re.sub(r"[^a-z0-9\-]", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s


def is_meaningful_doc_number(key: str) -> bool:
    """Chỉ coi số ký hiệu là có nghĩa để so khớp tên file/thư mục khi dài >= 4, có cả chữ và số."""
    if not key or len(key) < 4:
        return False
    has_digit = any(ch.isdigit() for ch in key)
    has_letter = any("a" <= ch <= "z" for ch in key)
    return has_digit and has_letter


def extract_short_date_token(date_str: str) -> str:
    """Chuyển chuỗi ngày (dd/mm/yyyy, yyyy-mm-dd, dd.mm.yy, dd-mm-yyyy) về dạng chuẩn dd.mm.yy."""
    if not date_str:
        return ""
    s = str(date_str).strip()
    if not s or s in {"-", "...", "00.00.00", "00/00/0000"}:
        return ""

    m_dmy4 = re.match(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})(?:\s.*)?$", s)
    if m_dmy4:
        d, m, y = int(m_dmy4.group(1)), int(m_dmy4.group(2)), m_dmy4.group(3)
        return f"{d:02d}.{m:02d}.{y[-2:]}"

    m_ymd4 = re.match(r"^(\d{4})[/.\-](\d{1,2})[/.\-](\d{1,2})(?:\s.*)?$", s)
    if m_ymd4:
        y, m, d = m_ymd4.group(1), int(m_ymd4.group(2)), int(m_ymd4.group(3))
        return f"{d:02d}.{m:02d}.{y[-2:]}"

    m_dmy2 = re.match(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2})(?:\s.*)?$", s)
    if m_dmy2:
        d, m, y = int(m_dmy2.group(1)), int(m_dmy2.group(2)), m_dmy2.group(3)
        return f"{d:02d}.{m:02d}.{y}"

    return ""


def _file_exists_nonempty(path: str) -> bool:
    if not path:
        return False
    try:
        lp = _to_win_long_path(path)
        return os.path.isfile(lp) and os.path.getsize(lp) > 0
    except Exception:
        return False


class FolderInventory:
    """Quét chỉ mục (index.db) và các tệp/thư mục thực tế đang có trên đĩa tại thư mục đích."""

    def __init__(self, folder_path: str):
        self.folder_path = os.path.abspath(folder_path) if folder_path else ""
        self.db_docids: Dict[str, str] = {}
        self.db_numbers: Dict[str, Tuple[str, str]] = {}
        self.fs_entries: List[Dict[str, str]] = []
        self._load()

    def _load(self):
        if not self.folder_path:
            return
        long_root = _to_win_long_path(self.folder_path)
        if not os.path.isdir(long_root):
            return

        self._load_db()
        self._scan_filesystem()

    def _load_db(self):
        db_path = os.path.join(self.folder_path, "index.db")
        long_db = _to_win_long_path(db_path)
        if not os.path.isfile(long_db):
            return

        conn = None
        try:
            abs_db = os.path.abspath(db_path)
            if len(abs_db) < 240:
                from pathlib import Path
                conn = sqlite3.connect(f"{Path(abs_db).as_uri()}?mode=ro", uri=True)
            else:
                conn = sqlite3.connect(long_db)
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()

            files_by_docid: Dict[str, List[str]] = {}
            try:
                for frow in cur.execute("SELECT docid, relative_path FROM document_files"):
                    did = str(frow["docid"] or "").strip()
                    rel = str(frow["relative_path"] or "").strip()
                    if did and rel:
                        files_by_docid.setdefault(did, []).append(os.path.join(self.folder_path, rel))
            except Exception:
                pass

            for row in cur.execute("SELECT docid, so_ky_hieu, ngay_ban_hanh, main_file_path FROM documents"):
                did = str(row["docid"] or "").strip()
                so_kh = str(row["so_ky_hieu"] or "").strip()
                ngay = extract_short_date_token(str(row["ngay_ban_hanh"] or ""))
                main_p = str(row["main_file_path"] or "").strip()

                candidates: List[str] = []
                if main_p:
                    candidates.append(main_p)
                    if not os.path.isabs(main_p):
                        candidates.append(os.path.join(self.folder_path, main_p))
                candidates.extend(files_by_docid.get(did, []))

                existing_path = ""
                for cand in candidates:
                    if _file_exists_nonempty(cand):
                        existing_path = os.path.abspath(cand)
                        break

                if existing_path:
                    if did:
                        self.db_docids[did] = existing_path
                    so_key = normalize_doc_number_key(so_kh)
                    if is_meaningful_doc_number(so_key) and so_key not in self.db_numbers:
                        self.db_numbers[so_key] = (existing_path, ngay)
        except Exception:
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _scan_filesystem(self):
        long_root = _to_win_long_path(self.folder_path)
        root_depth = long_root.rstrip("\\/").count(os.sep)

        try:
            for dirpath, dirnames, filenames in os.walk(long_root):
                dirnames[:] = [
                    d for d in dirnames
                    if d.lower() not in _IGNORED_DIR_NAMES and not d.startswith(".")
                ]
                cur_depth = dirpath.rstrip("\\/").count(os.sep) - root_depth
                if cur_depth >= 3:
                    dirnames[:] = []

                valid_files = []
                for fn in filenames:
                    fn_lower = fn.lower()
                    if fn_lower in _IGNORED_FILE_NAMES:
                        continue
                    if fn_lower.endswith((".tmp", ".crdownload")) or fn.startswith("~$"):
                        continue
                    ext = os.path.splitext(fn_lower)[1]
                    if ext in _DOC_EXTENSIONS:
                        full_f = os.path.join(dirpath, fn)
                        try:
                            if os.path.getsize(full_f) > 0:
                                valid_files.append((fn, full_f))
                        except Exception:
                            continue

                if cur_depth >= 1 and valid_files:
                    folder_name = os.path.basename(dirpath)
                    clean_dir_path = dirpath[4:] if dirpath.startswith("\\\\?\\") else dirpath
                    date_prefix = ""
                    m_dp = re.match(r"^(\d{2}\.\d{2}\.\d{2})(?:[_\-\s]|$)", folder_name)
                    if m_dp:
                        date_prefix = m_dp.group(1)
                    self.fs_entries.append({
                        "normalized_name": normalize_doc_number_key(folder_name),
                        "date_prefix": date_prefix,
                        "display_name": folder_name,
                        "full_path": clean_dir_path,
                    })

                for fn, full_f in valid_files:
                    clean_file_path = full_f[4:] if full_f.startswith("\\\\?\\") else full_f
                    stem = os.path.splitext(fn)[0]
                    date_prefix = ""
                    m_dp = re.match(r"^(\d{2}\.\d{2}\.\d{2})(?:[_\-\s]|$)", stem)
                    if m_dp:
                        date_prefix = m_dp.group(1)
                    self.fs_entries.append({
                        "normalized_name": normalize_doc_number_key(stem),
                        "date_prefix": date_prefix,
                        "display_name": fn,
                        "full_path": clean_file_path,
                    })
        except Exception:
            pass

    def find_existing_match(
        self,
        docid: str = "",
        so_ky_hieu: str = "",
        ngay: str = ""
    ) -> Optional[Dict[str, str]]:
        """Kiểm tra xem văn bản đã tồn tại trong index.db hoặc thư mục thực tế hay chưa."""
        did = str(docid or "").strip()
        if did and did in self.db_docids:
            matched_p = self.db_docids[did]
            return {
                "source": "index.db",
                "matched_name": os.path.basename(matched_p),
                "matched_path": matched_p,
            }

        so_key = normalize_doc_number_key(so_ky_hieu)
        if not is_meaningful_doc_number(so_key):
            return None

        row_date = extract_short_date_token(ngay)

        if so_key in self.db_numbers:
            matched_p, db_date = self.db_numbers[so_key]
            if not (row_date and db_date and row_date != db_date):
                return {
                    "source": "index.db",
                    "matched_name": os.path.basename(matched_p),
                    "matched_path": matched_p,
                }

        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(so_key)}(?![a-z0-9])")
        for entry in self.fs_entries:
            norm_name = entry.get("normalized_name", "")
            if not norm_name or not pattern.search(norm_name):
                continue
            entry_date = entry.get("date_prefix", "")
            if row_date and entry_date and row_date != entry_date:
                continue
            return {
                "source": "Thư mục hiện có",
                "matched_name": entry["display_name"],
                "matched_path": entry["full_path"],
            }

        return None

    def register_downloaded(self, docid: str, so_ky_hieu: str, ngay: str, saved_path: str):
        """Cập nhật bộ nhớ đệm sau khi tải thành công một văn bản mới trong cùng phiên chạy."""
        if not saved_path:
            return
        abs_saved = os.path.abspath(saved_path)
        did = str(docid or "").strip()
        short_date = extract_short_date_token(ngay)
        if did:
            self.db_docids[did] = abs_saved
        so_key = normalize_doc_number_key(so_ky_hieu)
        if is_meaningful_doc_number(so_key) and so_key not in self.db_numbers:
            self.db_numbers[so_key] = (abs_saved, short_date)


def make_document_selection_key(
    docid: str = "",
    so_ky_hieu: str = "",
    ngay: str = "",
    trich_yeu: str = ""
) -> str:
    """Tạo khóa định danh ổn định để đồng bộ lựa chọn văn bản giữa Bước 2 và Bước 3."""
    clean_docid = str(docid or "").strip()
    if clean_docid:
        return f"id:{clean_docid}"
    so_kh = str(so_ky_hieu or "").strip()
    ngay_str = str(ngay or "").strip()
    trich = str(trich_yeu or "").strip()
    return f"meta:{normalize_doc_number_key(so_kh)}|{extract_short_date_token(ngay_str)}|{trich[:60].lower().strip()}"


def cross_check_documents(
    rows: List[Dict[str, Any]],
    out_dir: str,
    require_doc_date: bool = True,
    total_reported: Optional[int] = None,
    truncated: bool = False
) -> Dict[str, Any]:
    """Đối chiếu danh sách văn bản tìm được trên QLVB với thư mục tải về để phân loại đã có / mới."""
    inventory = FolderInventory(out_dir)

    existing: List[Dict[str, Any]] = []
    new_docs: List[Dict[str, Any]] = []
    skipped_drafts: List[Dict[str, Any]] = []
    seen_keys = set()

    for row in rows or []:
        so_kh = str(row.get("so_ky_hieu") or "").strip()
        ngay = str(row.get("ngay") or "").strip()
        trich_yeu = str(row.get("trich_yeu") or "").strip()
        co_quan = str(row.get("co_quan") or "").strip()
        loai_vb = str(row.get("loai_van_ban") or "").strip()
        docid = str(row.get("direct_docid") or "").strip()

        dedup_key = make_document_selection_key(
            docid=docid,
            so_ky_hieu=so_kh,
            ngay=ngay,
            trich_yeu=trich_yeu
        )
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        has_number = bool(so_kh and so_kh not in {"-", "..."})
        has_date = bool(ngay and ngay not in {"-", "00.00.00", "..."})
        is_draft = not (has_number and has_date)

        base_item: Dict[str, Any] = {
            "selection_key": dedup_key,
            "docid": docid,
            "so_ky_hieu": so_kh,
            "ngay": ngay,
            "co_quan": co_quan,
            "loai_van_ban": loai_vb,
            "trich_yeu": trich_yeu,
        }

        if require_doc_date and is_draft:
            base_item["status"] = "skipped_draft"
            skipped_drafts.append(base_item)
            continue

        match = inventory.find_existing_match(docid=docid, so_ky_hieu=so_kh, ngay=ngay)
        if match:
            base_item["status"] = "existing"
            base_item["source"] = match["source"]
            base_item["matched_name"] = match["matched_name"]
            base_item["matched_path"] = match["matched_path"]
            existing.append(base_item)
        else:
            base_item["status"] = "new"
            new_docs.append(base_item)

    total_scanned = len(existing) + len(new_docs) + len(skipped_drafts)
    reported = total_reported if (total_reported is not None and total_reported >= total_scanned) else total_scanned

    return {
        "out_dir": os.path.abspath(out_dir) if out_dir else "",
        "total_reported": reported,
        "total_scanned": total_scanned,
        "truncated": bool(truncated),
        "existing_count": len(existing),
        "new_count": len(new_docs),
        "skipped_draft_count": len(skipped_drafts),
        "existing": existing,
        "new": new_docs,
        "skipped_draft": skipped_drafts,
    }

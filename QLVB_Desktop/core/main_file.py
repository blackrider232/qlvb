import os
import re
from typing import List, Tuple, Dict, Any, Optional


def extract_pdf_first_page_text(file_path: str, max_chars: int = 1500) -> str:
    """Đọc nhanh văn bản trang 1 file PDF để nhận diện tiêu đề và thể loại."""
    if not file_path or not os.path.exists(file_path) or not file_path.lower().endswith(".pdf"):
        return ""
    try:
        import pymupdf
        with pymupdf.open(file_path) as doc:
            if len(doc) > 0:
                return doc[0].get_text()[:max_chars]
    except Exception:
        pass
    return ""


def clean_appendix_filename_title(filename: str) -> str:
    """Rút trích nội dung cốt lõi từ tên file gốc của file phụ/phụ lục."""
    if not filename:
        return ""
    base = os.path.splitext(os.path.basename(filename))[0]
    base = re.sub(r"[_\-]+", " ", base).strip()

    # Bỏ qua nếu tên file chỉ là mã số vô nghĩa (attach_123, scan_..., doc_..., signed...)
    lower = base.lower()
    if re.match(r"^(attach|scan|doc|file|tailieu|tailieu_dinhkem|document|vb|vanban|signed|untitled)?\s*\d*$", lower):
        return ""

    # Loại bỏ các tiền tố thể loại văn bản thường gặp ở đầu tên file
    patterns_to_remove = [
        r"^(?:phụ lục|phu luc|pl)\s*\d*\s*[:\-]?\s*",
        r"^(?:phiếu trình|phieu trinh|phiếu xin ý kiến)\s*\d*\s*[:\-]?\s*",
        r"^(?:tờ trình|to trinh|ttr)\s*\d*\s*[:\-]?\s*",
        r"^(?:dự thảo|du thao)\s*\d*\s*[:\-]?\s*",
        r"^(?:báo cáo|bao cao|bc)\s*\d*\s*[:\-]?\s*",
        r"^(?:công văn|cong van|cv)\s*\d*\s*[:\-]?\s*",
        r"^(?:v/v|về việc|ve viec)\s*",
        r"^\d+\s*[\.\-]\s*",  # số thứ tự dạng 01. hoặc 01 -
    ]
    cleaned = base
    for pat in patterns_to_remove:
        cleaned = re.sub(pat, "", cleaned, flags=re.IGNORECASE).strip()

    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-:;")
    if len(cleaned) >= 3 and not re.match(r"^\d+$", cleaned):
        return cleaned[:45]
    return ""


def extract_appendix_content_summary(file_path: str, detected_type: str = "") -> str:
    """Đọc trang 1 file PDF để trích xuất nội dung trích yếu/tiêu đề của file phụ."""
    if not file_path or not file_path.lower().endswith(".pdf") or not os.path.exists(file_path):
        return ""

    text = extract_pdf_first_page_text(file_path, max_chars=2000)
    if not text:
        return ""

    lines = [l.strip() for l in text.splitlines() if l.strip()]

    # 1. Nếu là Phiếu trình: tìm mục "Trích yếu hồ sơ" hoặc "Nội dung công việc"
    if detected_type == "Phiếu trình" or is_phieu_trinh(file_path, text):
        m_ty = re.search(
            r"(?:trích yếu(?: hồ sơ)?|nội dung(?: công việc)?)\s*[:\-]\s*([^\n\r]{6,120})",
            text,
            flags=re.IGNORECASE
        )
        if m_ty:
            content = m_ty.group(1).strip()
            content = re.sub(r"^(v/v|về việc)\s*", "", content, flags=re.IGNORECASE)
            return content[:50].strip(" ._-:;")

        # Tìm dòng "V/v" hoặc "Về việc"
        m_vv = re.search(r"(?:v/v|về việc)\s*[:\-]?\s*([^\n\r]{6,120})", text, flags=re.IGNORECASE)
        if m_vv:
            return m_vv.group(1).strip()[:50].strip(" ._-:;")

    # 2. Nếu là Tờ trình: tìm "Về việc" hoặc "V/v"
    if detected_type == "Tờ trình" or "tờ trình" in text.lower():
        m_tt = re.search(r"(?:v/v|về việc)\s*[:\-]?\s*([^\n\r]{6,120})", text, flags=re.IGNORECASE)
        if m_tt:
            return m_tt.group(1).strip()[:50].strip(" ._-:;")

    # 3. Nếu là Phụ lục: tìm dòng tiêu đề phụ lục
    for idx, line in enumerate(lines[:15]):
        line_clean = line.strip()
        m_pl = re.match(r"^PHỤ LỤC(?:\s*\d+)?\s*[:\-]\s*(.+)", line_clean, flags=re.IGNORECASE)
        if m_pl:
            return m_pl.group(1).strip()[:50].strip(" ._-:;")

        if re.match(r"^PHỤ LỤC(?:\s*\d+)?$", line_clean, flags=re.IGNORECASE):
            for nxt in lines[idx+1:idx+3]:
                if len(nxt) > 5 and not nxt.startswith("(Kèm") and not nxt.startswith("Số:"):
                    return nxt[:50].strip(" ._-:;")

    # 4. Tìm các dòng tiêu đề đặc trưng: BẢNG TỔNG HỢP, DANH MỤC, DỰ TOÁN, BIỂU KÊ...
    for line in lines[:20]:
        l_upper = line.upper()
        for kw in ["BẢNG TỔNG HỢP", "DANH MỤC", "BẢNG KÊ", "BẢNG TÍNH", "DỰ TOÁN", "BIỂU MẪU", "PHƯƠNG ÁN", "KẾ HOẠCH"]:
            if kw in l_upper and len(line) >= 8:
                return line[:50].strip(" ._-:;")

    # 5. Tìm dòng V/v chung nếu có
    m_gen_vv = re.search(r"(?:v/v|về việc)\s*[:\-]?\s*([^\n\r]{6,120})", text, flags=re.IGNORECASE)
    if m_gen_vv:
        return m_gen_vv.group(1).strip()[:50].strip(" ._-:;")

    return ""


def is_phieu_trinh(file_path: str, text: str = "") -> bool:
    """
    Nhận diện chính xác mẫu Phiếu trình giải quyết công việc:
    - Tiêu đề in hoa trang 1: 'PHIẾU TRÌNH GIẢI QUYẾT CÔNG VIỆC', 'PHIẾU TRÌNH'
    - Cụm cấu trúc: 'ĐƠN VỊ TRÌNH', 'Trích yếu hồ sơ/Nội dung công việc', 'Ý kiến chỉ đạo của Lãnh đạo'
    - Từ khóa tên file: 'phiếu trình', 'phieu trinh'
    """
    name = os.path.basename(file_path).lower() if file_path else ""
    name_clean = re.sub(r"[_\-]+", " ", name)
    if any(k in name_clean for k in ["phiếu trình", "phieu trinh", "phieutrinh", "phiếu xin ý kiến"]):
        return True

    if not text and file_path and file_path.lower().endswith(".pdf") and os.path.exists(file_path):
        text = extract_pdf_first_page_text(file_path)

    if text:
        t_clean = text.lower()
        if any(h in t_clean for h in [
            "phiếu trình giải quyết công việc",
            "phiếu trình xử lý công việc",
            "mẫu phiếu trình giải quyết công việc",
            "phiếu trình văn phòng"
        ]):
            return True

        if "phiếu trình" in t_clean and any(m in t_clean for m in [
            "đơn vị trình",
            "trích yếu hồ sơ",
            "lãnh đạo sở",
            "giám đốc sở",
            "phó giám đốc",
            "ý kiến của đơn vị trình"
        ]):
            return True

    return False


def detect_file_doc_type(file_path: str) -> Optional[str]:
    """Nhận diện loại văn bản từ nội dung trang đầu hoặc tên file."""
    if is_phieu_trinh(file_path):
        return "Phiếu trình"

    name_lower = os.path.basename(file_path).lower() if file_path else ""
    if any(k in name_lower for k in ["dự thảo", "du thao", "duthao"]):
        return "Dự thảo"
    if any(k in name_lower for k in ["phụ lục", "phu luc"]):
        return "Phụ lục"

    # Đọc nội dung nếu là PDF
    if file_path and file_path.lower().endswith(".pdf") and os.path.exists(file_path):
        text = extract_pdf_first_page_text(file_path)
        t_clean = text.lower()
        if "dự thảo" in t_clean:
            return "Dự thảo"
        if any(h in t_clean for h in ["phụ lục 1", "phụ lục 2", "phụ lục 3", "phụ lục 4", "bảng phụ lục", "phụ lục"]):
            return "Phụ lục"
        if any(h in t_clean for h in ["báo cáo thẩm định", "báo cáo kết quả", "báo cáo tổng kết", "báo cáo sơ kết", "báo cáo đánh giá", "báo cáo tiến độ", "báo cáo"]):
            return "Báo cáo"
        if "tờ trình" in t_clean:
            return "Tờ trình"
        if "quyết định" in t_clean:
            return "Quyết định"
        if "kế hoạch" in t_clean:
            return "Kế hoạch"
        if "thông báo" in t_clean:
            return "Thông báo"
        if "giấy mời" in t_clean:
            return "Giấy mời"
        if "biên bản" in t_clean:
            return "Biên bản"
        if "kết luận" in t_clean:
            return "Kết luận"
        if "nghị quyết" in t_clean:
            return "Nghị quyết"
        if "chỉ thị" in t_clean:
            return "Chỉ thị"
        if "hướng dẫn" in t_clean:
            return "Hướng dẫn"
        if "quy định" in t_clean:
            return "Quy định"
        if "quy chế" in t_clean:
            return "Quy chế"
        if "hợp đồng" in t_clean:
            return "Hợp đồng"
        if "chương trình" in t_clean:
            return "Chương trình"
        if "phương án" in t_clean:
            return "Phương án"
        if "đề án" in t_clean:
            return "Đề án"
        if "v/v" in t_clean or "về việc" in t_clean:
            return "Công văn"

    return None


def score_file(file_path: str, so_ky_hieu: str = "") -> int:
    """Chấm điểm để chọn văn bản chính (file có điểm cao nhất)."""
    score = 0
    name = os.path.basename(file_path).lower()
    ext = os.path.splitext(name)[1].lower()

    # Ưu tiên PDF
    if ext == ".pdf":
        score += 30
        # Kiểm tra chữ ký số điện tử
        try:
            with open(file_path, "rb") as f:
                header = f.read(4096)
                f.seek(max(0, os.path.getsize(file_path) - 8192))
                tail = f.read()
                if b"/ByteRange" in header or b"/ByteRange" in tail or b"/Sig" in header or b"/Sig" in tail:
                    score += 50
        except Exception:
            pass
    elif ext in [".docx", ".doc"]:
        score += 15

    # Ưu tiên file có chứa số ký hiệu văn bản trong tên
    if so_ky_hieu:
        clean_so = re.sub(r"[^\w]+", "", so_ky_hieu).lower()
        clean_name = re.sub(r"[^\w]+", "", name).lower()
        if clean_so and clean_so in clean_name:
            score += 30

    # Kiểm tra Phiếu trình từ cả tên file lẫn nội dung trang 1 PDF
    # (Phiếu trình là văn bản nội bộ nên trừ điểm để không lấn át văn bản phát hành chính thức)
    if is_phieu_trinh(file_path):
        score -= 50
    else:
        # Trừ điểm file phụ lục, tờ trình, dự thảo theo tên file
        penalty_keywords = ["phụ lục", "phu luc", "pl", "tờ trình", "to trinh", "ttr", "dự thảo", "du thao"]
        for kw in penalty_keywords:
            if kw in name:
                score -= 40
                break

    # Điểm cộng nhẹ theo kích thước file
    try:
        size_kb = os.path.getsize(file_path) / 1024
        if size_kb > 20:
            score += min(10, int(size_kb / 50))
    except Exception:
        pass

    return score


def separate_main_and_appendix_files(
    file_paths: List[str],
    so_ky_hieu: str = ""
) -> Tuple[str, List[str]]:
    """
    Phân tách danh sách file thành (file_chính, [danh_sách_phụ_lục]).
    Nếu chỉ có 1 file thì đó là file chính.
    """
    if not file_paths:
        return "", []

    if len(file_paths) == 1:
        return file_paths[0], []

    scored = []
    for idx, path in enumerate(file_paths):
        s = score_file(path, so_ky_hieu)
        # Giữ thứ tự ban đầu khi bằng điểm
        scored.append((s, -idx, path))

    # Sắp xếp điểm từ cao xuống thấp
    scored.sort(reverse=True)

    main_file = scored[0][2]
    appendix_files = [item[2] for item in scored[1:]]

    return main_file, appendix_files


def get_appendix_label(file_path: str, appendix_idx: int = 1) -> str:
    """
    Xác định nhãn tiếng Việt rõ ràng cho tệp đính kèm:
    - Nếu là Phiếu trình (theo nội dung hoặc tên) -> 'Phiếu trình'
    - Nếu là Dự thảo -> 'Dự thảo'
    - Mặc định -> 'Phụ lục' (kèm số thứ tự nếu có nhiều phụ lục)
    """
    if is_phieu_trinh(file_path):
        return f"Phiếu trình {appendix_idx}" if appendix_idx > 1 else "Phiếu trình"

    detected = detect_file_doc_type(file_path)
    if detected == "Dự thảo":
        return f"Dự thảo {appendix_idx}" if appendix_idx > 1 else "Dự thảo"

    name_lower = os.path.basename(file_path).lower() if file_path else ""
    if any(k in name_lower for k in ["dự thảo", "du thao", "duthao"]):
        return f"Dự thảo {appendix_idx}" if appendix_idx > 1 else "Dự thảo"

    return f"Phụ lục {appendix_idx}" if appendix_idx > 1 else "Phụ lục"

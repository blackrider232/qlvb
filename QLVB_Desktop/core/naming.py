import os
import re
import unicodedata
from typing import Dict, Any, Optional

try:
    import yaml
    YAML_AVAILABLE = True
except ImportError:
    YAML_AVAILABLE = False


class NameFormatter:
    """Xử lý định dạng tên file chuẩn: dd.mm.yy_Loại_CơQuan_TómTắt[_PLn].ext"""

    def __init__(self, config_dir: Optional[str] = None):
        self.co_quan_map: Dict[str, str] = {}
        self.loai_map: Dict[str, list] = {}
        self.default_loai: str = "Công văn"

        if config_dir and os.path.isdir(config_dir) and YAML_AVAILABLE:
            self._load_configs(config_dir)

    def _load_configs(self, config_dir: str):
        # Load co_quan_viet_tat.yaml
        cq_file = os.path.join(config_dir, "co_quan_viet_tat.yaml")
        if not os.path.exists(cq_file) and getattr(sys, "frozen", False):
            meipass_file = os.path.join(getattr(sys, "_MEIPASS", ""), "config", "co_quan_viet_tat.yaml")
            if os.path.exists(meipass_file):
                cq_file = meipass_file

        if os.path.exists(cq_file):
            try:
                if YAML_AVAILABLE:
                    with open(cq_file, "r", encoding="utf-8") as f:
                        data = yaml.safe_load(f) or {}
                        self.co_quan_map = data.get("mappings", {})
                else:
                    # Fallback parser đơn giản khi chưa cài PyYAML
                    with open(cq_file, "r", encoding="utf-8") as f:
                        for line in f:
                            m = re.match(r'^\s*["\']?([^"\':]+)["\']?\s*:\s*["\']?([^"\']+)["\']?', line)
                            if m and m.group(1).strip() != "mappings":
                                self.co_quan_map[m.group(1).strip()] = m.group(2).strip()
            except Exception:
                pass

        # Load loai_van_ban.yaml
        lvb_file = os.path.join(config_dir, "loai_van_ban.yaml")
        if not os.path.exists(lvb_file) and getattr(sys, "frozen", False):
            meipass_file = os.path.join(getattr(sys, "_MEIPASS", ""), "config", "loai_van_ban.yaml")
            if os.path.exists(meipass_file):
                lvb_file = meipass_file

        if os.path.exists(lvb_file):
            try:
                if YAML_AVAILABLE:
                    with open(lvb_file, "r", encoding="utf-8") as f:
                        data = yaml.safe_load(f) or {}
                        self.loai_map = data.get("types", {})
                        self.default_loai = data.get("default_type", "Công văn")
            except Exception:
                pass

    def format_date_short(self, raw_date: str) -> str:
        """Chuyển dd/mm/yyyy hoặc yyyy-mm-dd thành dd.mm.yy."""
        if not raw_date:
            return "00.00.00"

        # Regex tìm yyyy-mm-dd hoặc yyyy/mm/dd trước
        m_iso = re.search(r"(\d{4})[/\-\.](\d{1,2})[/\-\.](\d{1,2})", raw_date.strip())
        if m_iso:
            y, mth, d = m_iso.group(1), m_iso.group(2), m_iso.group(3)
            return f"{int(d):02d}.{int(mth):02d}.{y[2:]}"

        # Regex tìm dd/mm/yyyy hoặc dd-mm-yyyy
        m = re.search(r"(\d{1,2})[/\-\.](\d{1,2})[/\-\.](\d{2,4})", raw_date.strip())
        if m:
            d, mth, y = m.group(1), m.group(2), m.group(3)
            if len(y) == 4:
                y = y[2:]  # lấy 2 số cuối năm
            return f"{int(d):02d}.{int(mth):02d}.{y}"

        return "00.00.00"

    def normalize_loai_van_ban(
        self,
        raw_type: str,
        so_ky_hieu: str = "",
        trich_yeu: str = "",
        is_draft: bool = False
    ) -> str:
        """Chuẩn hóa loại văn bản (Quyết định, Thông báo, Công văn, Phiếu trình, Dự thảo, Phụ lục...)."""
        text_check = f"{raw_type} {so_ky_hieu} {trich_yeu}".lower()

        # 1. Nhận diện Phiếu trình (ưu tiên cao)
        if any(p in text_check for p in ["phiếu trình", "phieu trinh", "phieutrinh", "/pt-", "/ptr-", "phiếu xin ý kiến", "phiếu chuyển", "phiếu xử lý"]):
            return "Phiếu trình"

        # 2. Nhận diện Dự thảo (nếu thiếu số ký hiệu / ngày hoặc trích yếu có từ dự thảo)
        if is_draft or "dự thảo" in text_check or "du thao" in text_check:
            return "Dự thảo"

        # 3. Nhận diện Phụ lục
        if any(p in text_check for p in ["phụ lục", "phu luc"]) and not any(p in text_check for p in ["quyết định", "tờ trình", "kế hoạch"]):
            return "Phụ lục"

        # 3.5. Kiểm tra mã ký hiệu đặc trưng trên Số ký hiệu (Độ tin cậy cao nhất)
        so_lower = so_ky_hieu.lower()
        if "/bc-" in so_lower or "/bc" in so_lower:
            return "Báo cáo"
        if "/qđ-" in so_lower or "/qd-" in so_lower:
            return "Quyết định"
        if "/ttr-" in so_lower or "/ttr" in so_lower:
            return "Tờ trình"
        if "/tb-" in so_lower or "/tb" in so_lower:
            return "Thông báo"
        if "/kh-" in so_lower or "/kh" in so_lower:
            return "Kế hoạch"
        if "/kl-" in so_lower or "/kl" in so_lower:
            return "Kết luận"
        if "/gm-" in so_lower or "/gm" in so_lower:
            return "Giấy mời"
        if "/bb-" in so_lower or "/bb" in so_lower:
            return "Biên bản"
        if "/nq-" in so_lower or "/nq" in so_lower:
            return "Nghị quyết"
        if "/ct-" in so_lower or "/ct" in so_lower:
            return "Chỉ thị"

        # 3.6. Văn bản bắt đầu bằng 'V/v' hoặc 'Về việc' là Công văn (Chuẩn Nghị định 30/2020/NĐ-CP)
        ty_strip = trich_yeu.strip().lower()
        if ty_strip.startswith("v/v") or ty_strip.startswith("về việc") or ty_strip.startswith("ve viec"):
            return "Công văn"

        # 4. Kiểm tra theo cấu hình yaml
        if self.loai_map:
            for loai_std, info in self.loai_map.items():
                patterns = info.get("patterns", []) if isinstance(info, dict) else info
                for pat in patterns:
                    if pat.lower() in text_check:
                        return loai_std

        # 5. Fallback cứng nếu chưa có yaml
        rules = [
            ("Phiếu trình", ["phiếu trình", "phieu trinh", "/pt-", "/ptr-"]),
            ("Quyết định", ["quyết định", "quyet dinh", "/qđ-", "/qd-"]),
            ("Thông báo", ["thông báo", "thong bao", "/tb-"]),
            ("Tờ trình", ["tờ trình", "to trinh", "/ttr-"]),
            ("Báo cáo", ["báo cáo", "bao cao", "/bc-"]),
            ("Kế hoạch", ["kế hoạch", "ke hoach", "/kh-"]),
            ("Kết luận", ["kết luận", "ket luan", "/kl-"]),
            ("Nghị quyết", ["nghị quyết", "nghi quyet", "/nq-"]),
            ("Chỉ thị", ["chỉ thị", "chi thi", "/ct-"]),
            ("Hướng dẫn", ["hướng dẫn", "huong dan", "/hd-"]),
            ("Biên bản", ["biên bản", "bien ban", "/bb-"]),
            ("Giấy mời", ["giấy mời", "giay moi", "/gm-"]),
            ("Phụ lục", ["phụ lục", "phu luc"]),
            ("Dự thảo", ["dự thảo", "du thao"]),
        ]
        for loai_std, pats in rules:
            if any(p in text_check for p in pats):
                return loai_std

        # 6. Nếu được đánh dấu là dự thảo (thiếu số hiệu hoặc ngày)
        if is_draft:
            return "Dự thảo"

        return self.default_loai

    def normalize_co_quan(self, raw_cq: str) -> str:
        """Rút gọn tên cơ quan ban hành thành từ viết tắt chuẩn."""
        if not raw_cq:
            return "UBND TP"

        cq_clean = re.sub(r"\s+", " ", raw_cq).strip()

        # Tìm trong từ điển
        if self.co_quan_map:
            for full_name, abbr in self.co_quan_map.items():
                if full_name.lower() in cq_clean.lower():
                    return abbr

        # Fallback nếu không có trong từ điển
        cq_lower = cq_clean.lower()
        if "thành phố hà nội" in cq_lower or "tp hà nội" in cq_lower or "ubnd tp" in cq_lower:
            if "văn phòng" in cq_lower:
                return "VP UBND TP"
            return "UBND TP"
        if "kế hoạch và đầu tư" in cq_lower or "kh&đt" in cq_lower:
            return "Sở KH&ĐT"
        if "tài nguyên và môi trường" in cq_lower or "tn&mt" in cq_lower:
            return "Sở TN&MT"
        if "quy hoạch" in cq_lower:
            return "Sở QH-KT"
        if "xây dựng" in cq_lower:
            return "Sở XD"
        if "tài chính" in cq_lower:
            return "Sở TC"
        if "giao thông" in cq_lower:
            return "Sở GTVT"

        # Rút gọn chuỗi quá dài
        cq_short = re.sub(r"^(Ủy ban nhân dân|UBND)\s+", "UBND ", cq_clean, flags=re.IGNORECASE)
        cq_short = re.sub(r"\bquận\s+", "Q.", cq_short, flags=re.IGNORECASE)
        cq_short = re.sub(r"\bhuyện\s+", "H.", cq_short, flags=re.IGNORECASE)
        cq_short = re.sub(r"\bthị xã\s+", "TX.", cq_short, flags=re.IGNORECASE)
        cq_short = re.sub(r"^(Sở)\s+", "Sở ", cq_short, flags=re.IGNORECASE)
        return self.sanitize_string(cq_short)[:30]

    def sanitize_string(self, text: str) -> str:
        """Loại bỏ ký tự cấm của Windows, giữ nguyên dấu tiếng Việt chuẩn hóa NFC."""
        if not text:
            return ""
        text = unicodedata.normalize("NFC", str(text))
        # Ký tự cấm trên Windows: \ / : * ? " < > |
        text = re.sub(r'[\\/*?:"<>|\r\n\t]+', "-", text)
        text = re.sub(r"\s+", " ", text).strip(" .-")
        return text

    def sanitize_so_ky_hieu(self, so_kh: str) -> str:
        """Làm sạch số ký hiệu để đặt vào tên file Windows."""
        if not so_kh:
            return ""
        clean = re.sub(r"[/\\]+", "-", str(so_kh).strip())
        clean = self.sanitize_string(clean)
        return clean[:30]

    def build_file_name(
        self,
        date_str: str,
        loai_vb: str,
        co_quan: str,
        tom_tat: str,
        so_ky_hieu: str = "",
        extension: str = ".pdf",
        appendix_idx: int = 0,
        max_len: int = 110,
        format_pattern: Optional[str] = None,
        trich_yeu: str = "",
        original_filename: str = "",
        file_path: Optional[str] = None
    ) -> str:
        """
        Ghép tên file theo định dạng chuẩn hoặc pattern tùy biến:
        Mặc định: dd.mm.yy_SốKýHiệu_Loại_CơQuan_TómTắt[_PLn].ext
        Hỗ trợ các placeholder tùy biến:
        {ngay}, {so_kh}, {loai_vb}, {co_quan}, {tom_tat}, {trich_yeu}, {ten_goc}
        """
        d_part = self.format_date_short(date_str)
        s_part = self.sanitize_so_ky_hieu(so_ky_hieu)
        l_part = self.sanitize_string(self.normalize_loai_van_ban(loai_vb, so_ky_hieu))
        c_part = self.sanitize_string(self.normalize_co_quan(co_quan))
        t_part = self.sanitize_string(tom_tat or "Văn bản")
        ty_part = self.sanitize_string(trich_yeu or tom_tat or "Văn bản")

        # Xác định nhãn phân loại (Phụ lục, Phiếu trình, Tờ trình, Dự thảo)
        pl_tag = ""
        if appendix_idx > 0:
            orig_lower = (original_filename or "").lower()
            orig_clean = re.sub(r"[_\-]+", " ", orig_lower)

            # Kiểm tra nội dung PDF thực tế nếu có đường dẫn file
            is_pt = False
            target_check_path = file_path if (file_path and os.path.exists(file_path)) else (
                original_filename if (original_filename and os.path.exists(original_filename)) else None
            )
            if target_check_path:
                try:
                    from core.main_file import is_phieu_trinh
                    is_pt = is_phieu_trinh(target_check_path)
                except Exception:
                    pass

            if is_pt or any(k in orig_clean for k in ["phiếu trình", "phieu trinh", "phieutrinh", "phiếu xin ý kiến"]):
                m = re.search(r"(?:phiếu trình|phieu trinh)\s*(\d+)", orig_clean)
                num = int(m.group(1)) if m else (appendix_idx if appendix_idx > 1 else None)
                pl_tag = f"Phiếu trình {num}" if num else "Phiếu trình"
            elif any(k in orig_clean for k in ["tờ trình", "to trinh", "totrinh", "ttr"]):
                m = re.search(r"(?:tờ trình|to trinh|ttr)\s*(\d+)", orig_clean)
                num = int(m.group(1)) if m else (appendix_idx if appendix_idx > 1 else None)
                pl_tag = f"Tờ trình {num}" if num else "Tờ trình"
            elif any(k in orig_clean for k in ["dự thảo", "du thao", "duthao"]):
                m = re.search(r"(?:dự thảo|du thao)\s*(\d+)", orig_clean)
                num = int(m.group(1)) if m else (appendix_idx if appendix_idx > 1 else None)
                pl_tag = f"Dự thảo {num}" if num else "Dự thảo"
            else:
                m = re.search(r"(?:phụ lục|phu luc|pl)\s*(\d+)", orig_clean)
                num = int(m.group(1)) if m else (appendix_idx if appendix_idx > 1 else None)
                pl_tag = f"Phụ lục {num}" if num else "Phụ lục"

        ext = extension if extension.startswith(".") else f".{extension}"

        # 1. Nếu người dùng chọn giữ nguyên tên gốc
        if format_pattern:
            clean_pat = re.sub(r"^\[.*?\]\s*", "", format_pattern.strip())
            if clean_pat and "{ten_goc}" in clean_pat:
                orig_base = os.path.splitext(os.path.basename(original_filename))[0] if original_filename else "van_ban"
                orig_base = self.sanitize_string(orig_base) or "van_ban"
                res_name = clean_pat.replace("{ten_goc}", orig_base)
                if pl_tag:
                    res_name = f"{pl_tag}_{res_name}"
                res_name = f"{res_name}{ext}"
                return res_name[:max_len]

        # 2. Quy tắc cho FILE PHỤ và PHỤ LỤC (phiếu trình, phụ lục, tờ trình, dự thảo kèm theo...)
        # Chỉ cần hiện: ngày_loại văn bản (phiếu trình, phụ lục...)_tóm tắt
        if appendix_idx > 0:
            loai_phu = pl_tag or "Phụ lục"
            if d_part and d_part != "00.00.00":
                prefix = f"{d_part}_{loai_phu}_"
            else:
                prefix = f"{loai_phu}_"

            suffix = ext
            avail_len = max_len - len(prefix) - len(suffix)
            if avail_len < 4:
                base = prefix.rstrip(" _-")
                avail_base = max_len - len(suffix)
                if avail_base > 0:
                    return f"{base[:avail_base].rstrip(' _-')}{suffix}"
                return f"{prefix[:max_len]}"

            if len(t_part) > avail_len:
                t_part = t_part[:avail_len]
                last_space = t_part.rfind(" ")
                if last_space > 4:
                    t_part = t_part[:last_space]

            res = f"{prefix}{t_part}{suffix}"
            if len(res) > max_len:
                avail = max_len - len(suffix)
                if avail > 0:
                    res = f"{res[:avail].rstrip(' _-')}{suffix}"
                else:
                    res = res[:max_len]
            return res

        # 3. File chính theo pattern tùy biến (nếu có)
        if format_pattern:
            clean_pat = re.sub(r"^\[.*?\]\s*", "", format_pattern.strip())
            if clean_pat:
                res_name = clean_pat
                res_name = re.sub(r"\{(ngay|date)\}", d_part if d_part != "00.00.00" else "", res_name, flags=re.IGNORECASE)
                res_name = re.sub(r"\{(so_kh|so_ky_hieu)\}", s_part, res_name, flags=re.IGNORECASE)
                res_name = re.sub(r"\{(loai_vb|loai)\}", l_part, res_name, flags=re.IGNORECASE)
                res_name = re.sub(r"\{(co_quan|cq)\}", c_part, res_name, flags=re.IGNORECASE)

                ty_short = ty_part[:60].strip()
                res_name = re.sub(r"\{(tom_tat|summary)\}", t_part, res_name, flags=re.IGNORECASE)
                res_name = re.sub(r"\{trich_yeu\}", ty_short, res_name, flags=re.IGNORECASE)

                res_name = re.sub(r"_{2,}", "_", res_name)
                res_name = res_name.strip(" _-")
                if not res_name:
                    res_name = f"{l_part}_{c_part}_{t_part}" if l_part else t_part

                avail = max_len - len(ext)
                if len(res_name) > avail:
                    res_name = res_name[:avail].strip(" _-")

                return f"{res_name}{ext}"

        # 4. Định dạng chuẩn mặc định cho file chính: ngày_loại_số_cơquan_tómtắt
        if not s_part and (d_part == "00.00.00" or not d_part):
            # Văn bản dự thảo bỏ trống số hiệu và ngày
            prefix = f"Dự thảo_{c_part}_"
        elif s_part:
            prefix = f"{d_part}_{l_part}_{s_part}_{c_part}_"
        else:
            prefix = f"{d_part}_{l_part}_{c_part}_"

        suffix = ext

        # Giới hạn độ dài, chỉ cắt bớt phần tóm tắt và đảm bảo tuyệt đối len(result) <= max_len
        avail_len = max_len - len(prefix) - len(suffix)
        if avail_len < 4:
            # Ngân sách quá hẹp, bỏ phần tóm tắt thay vì cắt cụt dở dang
            base = prefix.rstrip(" _-")
            avail_base = max_len - len(suffix)
            if avail_base > 0:
                return f"{base[:avail_base].rstrip(' _-')}{suffix}"
            return f"{prefix[:max_len]}"

        if len(t_part) > avail_len:
            # Cắt ở ranh giới từ
            t_part = t_part[:avail_len]
            last_space = t_part.rfind(" ")
            if last_space > 4:
                t_part = t_part[:last_space]

        res = f"{prefix}{t_part}{suffix}"
        if len(res) > max_len:
            avail = max_len - len(suffix)
            if avail > 0:
                res = f"{res[:avail].rstrip(' _-')}{suffix}"
            else:
                res = res[:max_len]
        return res

    @staticmethod
    def shorten_summary(summary: str, max_words: int = 6, max_chars: int = 28) -> str:
        """Rút ngắn tóm tắt để dùng cho tên file bên trong thư mục (ngắn gọn, súc tích)."""
        if not summary:
            return "Văn bản"
        s = re.sub(r"\s+", " ", str(summary)).strip(" ._-")
        words = s.split()
        if len(words) > max_words:
            s = " ".join(words[:max_words])
        if len(s) > max_chars:
            s = s[:max_chars]
            last_space = s.rfind(" ")
            if last_space > 8:
                s = s[:last_space]
        return s.strip(" ._-") or "Văn bản"

    def build_doc_folder_name(
        self,
        date_str: str,
        loai_vb: str,
        co_quan: str,
        tom_tat: str,
        so_ky_hieu: str = "",
        max_len: int = 130,
        format_pattern: Optional[str] = None,
        trich_yeu: str = ""
    ) -> str:
        """
        Tạo tên thư mục riêng cho từng văn bản (ưu tiên tóm tắt dài, chi tiết):
        Mặc định: dd.mm.yy_Loại_SốKýHiệu_CơQuan_TómTắt
        """
        pat = format_pattern
        if pat and "{ten_goc}" in pat:
            pat = "{ngay}_{loai_vb}_{so_kh}_{co_quan}_{tom_tat}"

        name = self.build_file_name(
            date_str=date_str,
            loai_vb=loai_vb,
            co_quan=co_quan,
            tom_tat=tom_tat,
            so_ky_hieu=so_ky_hieu,
            extension="",
            appendix_idx=0,
            max_len=max_len,
            format_pattern=pat,
            trich_yeu=trich_yeu
        )
        clean = self.sanitize_string(name).strip(" ._-")
        return clean or "Van_ban"

    def safe_folder_name(self, name: str, max_len: int = 60) -> str:
        """Tên thư mục dự án an toàn."""
        clean = self.sanitize_string(name)
        clean = re.sub(r"\s+", "_", clean)
        return clean[:max_len]

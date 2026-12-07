import os
import re
import json
from typing import Dict, Any, Optional

try:
    import pymupdf as fitz
    PYMUPDF_AVAILABLE = True
except ImportError:
    try:
        import fitz
        PYMUPDF_AVAILABLE = True
    except ImportError:
        PYMUPDF_AVAILABLE = False


class DocumentSummarizer:
    """Tóm tắt nội dung văn bản: ưu tiên Gemini API (hỗ trợ cả text & PDF scan), dự phòng rule-based."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "gemini-3.8-flash",
        mode: str = "full",  # "full", "metadata_only", "off"
        skip_secret: bool = True
    ):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        self.model_name = model or "gemini-3.8-flash"
        self.mode = mode
        self.skip_secret = skip_secret
        self.client = None

        if self.api_key and self.mode != "off":
            try:
                from google import genai
                from google.genai import types
                http_opts = types.HttpOptions(timeout=15000)
                self.client = genai.Client(api_key=self.api_key, http_options=http_opts)
            except Exception:
                self.client = None

    def is_secret_doc(self, trich_yeu: str, raw_type: str = "") -> bool:
        """Kiểm tra văn bản mật/nội bộ để không gửi lên dịch vụ bên ngoài."""
        text = f"{trich_yeu} {raw_type}".lower()
        secret_keywords = ["mật", "tối mật", "tuyệt mật", "nội bộ", "mã độc", "tài liệu mật"]
        return any(k in text for k in secret_keywords)

    def extract_text_from_pdf(self, pdf_path: str, max_pages: int = 3) -> str:
        """Trích xuất nội dung văn bản từ 2-3 trang đầu của file PDF nếu có text layer."""
        if not PYMUPDF_AVAILABLE or not os.path.exists(pdf_path):
            return ""
        try:
            with fitz.open(pdf_path) as doc:
                pages_text = []
                for p_idx in range(min(max_pages, len(doc))):
                    text = doc[p_idx].get_text()
                    if text.strip():
                        pages_text.append(text.strip())
                return "\n---\n".join(pages_text)
        except Exception:
            return ""

    def extract_first_page_image_bytes(self, pdf_path: str) -> Optional[bytes]:
        """Kết xuất trang đầu của file PDF thành ảnh JPEG (cho tài liệu scan không có text)."""
        if not PYMUPDF_AVAILABLE or not os.path.exists(pdf_path):
            return None
        try:
            with fitz.open(pdf_path) as doc:
                if len(doc) > 0:
                    page = doc[0]
                    pix = page.get_pixmap(dpi=130)
                    return pix.tobytes("jpeg")
        except Exception:
            pass
        return None

    def rule_based_summary(self, trich_yeu: str, max_words: int = 18) -> str:
        """Rút gọn trích yếu theo quy tắc offline, bỏ cụm từ rườm rà hành chính."""
        if not trich_yeu:
            return "Văn bản"

        s = re.sub(r"\s+", " ", trich_yeu).strip()

        # Bỏ các tiền tố thường gặp
        s = re.sub(r"^(v/v|về việc|ve viec|v/v\.|đ/v|đối với)\s+", "", s, flags=re.IGNORECASE)
        s = re.sub(r"^(thông báo|quyết định|công văn|kết luận|tờ trình|báo cáo|kế hoạch)\s+về việc\s+", "", s, flags=re.IGNORECASE)
        s = re.sub(r"Ủy ban nhân dân thành phố Hà Nội", "", s, flags=re.IGNORECASE)
        s = re.sub(r"UBND thành phố Hà Nội", "", s, flags=re.IGNORECASE)
        s = re.sub(r"thành phố Hà Nội", "Hà Nội", s, flags=re.IGNORECASE)

        # Chuẩn hóa khoảng trắng
        s = re.sub(r"\s+", " ", s).strip(" ,.-:;")

        # Cắt theo số lượng từ
        words = s.split()
        if len(words) > max_words:
            s = " ".join(words[:max_words])

        return s if s else "Văn bản"

    def shorten_summary(self, summary: str, max_words: int = 6, max_chars: int = 28) -> str:
        """Rút ngắn tóm tắt cho tên file bên trong thư mục."""
        from core.naming import NameFormatter
        return NameFormatter.shorten_summary(summary, max_words=max_words, max_chars=max_chars)

    def summarize_appendix(
        self,
        appendix_path: str,
        detected_type: str = "",
        original_filename: str = "",
        doc_trich_yeu: str = "",
        main_summary: str = "",
        appendix_idx: int = 1
    ) -> str:
        """
        Tạo tóm tắt nội dung RIÊNG BIỆT cho từng file phụ/phụ lục.
        Không để giống hệt file chính, phản ánh đúng nội dung thực tế của file đính kèm.
        """
        from core.main_file import clean_appendix_filename_title, extract_appendix_content_summary
        from core.naming import NameFormatter

        # 1. Thử trích xuất từ nội dung trang 1 nếu là file PDF
        pdf_content_title = extract_appendix_content_summary(appendix_path, detected_type=detected_type)

        # 2. Thử trích xuất từ tên file gốc
        orig_file_title = clean_appendix_filename_title(original_filename or os.path.basename(appendix_path))

        # 3. Nếu có Gemini AI và mode full -> Gọi Gemini tóm tắt cốt lõi của file đính kèm
        if (self.client or self.api_key) and self.mode != "off":
            pdf_text = ""
            if appendix_path.lower().endswith(".pdf") and os.path.exists(appendix_path):
                pdf_text = self.extract_text_from_pdf(appendix_path, max_pages=2)

            info_parts = []
            if detected_type:
                info_parts.append(f"- Loại tệp: {detected_type}")
            if orig_file_title:
                info_parts.append(f"- Tên gợi ý từ file gốc: {orig_file_title}")
            if pdf_content_title:
                info_parts.append(f"- Nội dung trích xuất từ văn bản: {pdf_content_title}")
            if pdf_text:
                info_parts.append(f"- Trích đoạn text tệp:\n{pdf_text[:800]}")
            if doc_trich_yeu:
                info_parts.append(f"- Hồ sơ văn bản gốc: {doc_trich_yeu[:200]}")

            if pdf_text or orig_file_title or pdf_content_title:
                prompt = f"""Bạn là trợ lý pháp lý xử lý hồ sơ văn bản hành chính của Hà Nội.
Hãy đọc thông tin tệp đính kèm dưới đây và tóm tắt NỘI DUNG RIÊNG CỦA TỆP ĐÍNH KÈM NÀY để đặt vào tên file.

Thông tin tệp:
{chr(10).join(info_parts)}

YÊU CẦU BẮT BUỘC:
1. Độ dài ngắn gọn: từ 3 đến 6 từ tiếng Việt có dấu.
2. TUYỆT ĐỐI KHÔNG lặp lại tên loại tệp như: Phiếu trình, Phụ lục, Tờ trình, Dự thảo.
3. Không để tóm tắt chung chung giống hệt văn bản chính nếu tệp này có nội dung riêng (ví dụ: 'Danh mục thiết bị', 'Bảng tính kinh phí', 'Thẩm định hồ sơ', 'Ý kiến trình ký').
4. Trả về đúng định dạng JSON: {{"tom_tat": "string"}}
"""
                if self.client:
                    try:
                        from google.genai import types
                        call_model = self.model_name or "gemini-flash-lite-latest"
                        resp = self.client.models.generate_content(
                            model=call_model,
                            contents=[prompt],
                            config=types.GenerateContentConfig(response_mime_type="application/json")
                        )
                        if resp and resp.text:
                            data = json.loads(resp.text)
                            ai_summary = data.get("tom_tat", "").strip()
                            if ai_summary and len(ai_summary) >= 3:
                                return NameFormatter.shorten_summary(ai_summary, max_words=6, max_chars=28)
                    except Exception:
                        pass

                if self.api_key:
                    try:
                        import requests
                        headers = {"Content-Type": "application/json", "x-goog-api-key": self.api_key}
                        payload = {
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"response_mime_type": "application/json"}
                        }
                        for trial_m in [self.model_name, "gemini-flash-lite-latest", "gemini-2.5-flash", "gemini-2.0-flash"]:
                            clean_m = (trial_m or "").replace("models/", "").strip()
                            if not clean_m:
                                continue
                            url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_m}:generateContent?key={self.api_key}"
                            r_ap = requests.post(url, headers=headers, json=payload, timeout=12)
                            if r_ap.status_code == 200:
                                cands = r_ap.json().get("candidates", [])
                                if cands:
                                    p_out = cands[0].get("content", {}).get("parts", [])
                                    if p_out:
                                        raw_t = p_out[0].get("text", "").strip()
                                        raw_t = re.sub(r"^```(json)?\s*|\s*```$", "", raw_t).strip()
                                        ai_summary = json.loads(raw_t).get("tom_tat", "").strip()
                                        if ai_summary and len(ai_summary) >= 3:
                                            return NameFormatter.shorten_summary(ai_summary, max_words=6, max_chars=28)
                    except Exception:
                        pass

        # 4. Rule-based offline: Ưu tiên nội dung đọc được từ PDF hoặc tên file gốc
        candidate = ""
        if pdf_content_title:
            candidate = pdf_content_title
        elif orig_file_title:
            candidate = orig_file_title

        if candidate:
            cleaned = self.rule_based_summary(candidate, max_words=6)
            res = NameFormatter.shorten_summary(cleaned, max_words=6, max_chars=28)
            if res and res != "Văn bản":
                return res

        # 5. Fallback thông minh theo loại văn bản phụ (nếu không có text hay tên file có nghĩa)
        ext = os.path.splitext(appendix_path)[1].lower()
        short_main = NameFormatter.shorten_summary(main_summary, max_words=4, max_chars=20)
        suffix_ctx = f" {short_main}" if (short_main and short_main != "Văn bản") else ""

        if detected_type == "Phiếu trình":
            return f"Ý kiến trình{suffix_ctx}" if suffix_ctx else "Ý kiến trình ký"
        elif detected_type == "Tờ trình":
            return f"Đề xuất{suffix_ctx}" if suffix_ctx else "Nội dung đề xuất"
        elif detected_type == "Dự thảo":
            return f"Dự thảo{suffix_ctx}" if suffix_ctx else "Dự thảo kèm theo"
        else:
            # Phụ lục
            if ext in [".xlsx", ".xls", ".csv"]:
                return f"Bảng số liệu {appendix_idx}" if appendix_idx > 1 else "Bảng tính số liệu chi tiết"
            return f"Biểu mẫu chi tiết {appendix_idx}" if appendix_idx > 1 else "Nội dung chi tiết kèm theo"

    def summarize(
        self,
        trich_yeu: str,
        so_ky_hieu: str = "",
        co_quan: str = "",
        loai_vb: str = "",
        pdf_path: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Tóm tắt văn bản. Trả về dict:
        {
            "tom_tat": "...",
            "confidence": float,
            "method": "gemini" | "gemini_vision" | "rule_based"
        }
        """
        # Kiểm tra văn bản mật
        if self.skip_secret and self.is_secret_doc(trich_yeu, loai_vb):
            return {
                "tom_tat": self.rule_based_summary(trich_yeu),
                "confidence": 1.0,
                "method": "rule_based (secret_skipped)"
            }

        # Nếu không có client/api_key hoặc mode off -> dùng rule-based
        if (not self.client and not self.api_key) or self.mode == "off":
            return {
                "tom_tat": self.rule_based_summary(trich_yeu),
                "confidence": 0.8,
                "method": "rule_based"
            }

        # Trích văn bản PDF nếu mode full
        doc_content = ""
        is_vision = False
        img_bytes = None

        if self.mode == "full" and pdf_path and os.path.exists(pdf_path):
            doc_content = self.extract_text_from_pdf(pdf_path, max_pages=3)
            # Nếu PDF scan không có text layer, thử lấy ảnh trang 1
            if not doc_content.strip():
                img_bytes = self.extract_first_page_image_bytes(pdf_path)
                if img_bytes:
                    is_vision = True

        prompt = f"""Bạn là trợ lý pháp lý xử lý hồ sơ văn bản hành chính và dự án đầu tư của thành phố Hà Nội.
Hãy đọc thông tin văn bản dưới đây và tóm tắt CỐT LÕI VĂN BẢN VỀ VIỆC GÌ để đặt vào tên file.

Thông tin văn bản:
- Số ký hiệu: {so_ky_hieu}
- Cơ quan ban hành: {co_quan}
- Loại văn bản: {loai_vb}
- Trích yếu gốc: {trich_yeu}
{f"- Trích đoạn nội dung PDF:\n{doc_content[:1500]}" if doc_content else ""}
{f"- (Lưu ý: Kèm ảnh trang đầu tiên của văn bản scan đính kèm bên dưới)" if is_vision else ""}

YÊU CẦU BẮT BUỘC:
1. Viết cụm từ tóm tắt cốt lõi đầy đủ nội dung, độ dài từ 8 đến 16 từ tiếng Việt có dấu.
2. Bắt đầu bằng động từ hoặc danh từ hành động (ví dụ: "Chấp thuận chủ trương đầu tư KĐT Tây Hồ Tây", "Đề nghị bổ sung hồ sơ điều chỉnh tiến độ", "Giao đất thực hiện dự án").
3. TUYỆT ĐỐI KHÔNG lặp lại tên loại văn bản (Quyết định, Công văn...), KHÔNG lặp lại tên cơ quan (UBND TP, Sở KH&ĐT...).
4. Trả về đúng định dạng JSON:
{{"tom_tat": "string", "confidence": float}}
"""

        # 1. Thử gọi qua Google GenAI SDK
        if self.client:
            try:
                from google.genai import types

                contents = [prompt]
                if is_vision and img_bytes:
                    contents.append(types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"))

                call_model = self.model_name or "gemini-3.8-flash"
                try:
                    response = self.client.models.generate_content(
                        model=call_model,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json"
                        )
                    )
                except Exception as model_err:
                    # Nếu model được chọn gặp lỗi, thử lần lượt các model chuẩn khác
                    fallback_models = ["gemini-3.8-flash", "gemini-3.8-flash-lite", "gemini-3.8-pro", "gemini-2.5-flash", "gemini-2.0-flash"]
                    response = None
                    for fb in fallback_models:
                        if fb != call_model:
                            try:
                                response = self.client.models.generate_content(
                                    model=fb,
                                    contents=contents,
                                    config=types.GenerateContentConfig(
                                        response_mime_type="application/json"
                                    )
                                )
                                self.model_name = fb
                                break
                            except Exception:
                                pass
                    if response is None:
                        raise model_err

                raw_text = response.text or ""
                if raw_text.startswith("```"):
                    raw_text = re.sub(r"^```(json)?\s*", "", raw_text)
                    raw_text = re.sub(r"\s*```$", "", raw_text).strip()
                data = json.loads(raw_text)
                tom_tat = data.get("tom_tat", "").strip()
                conf = float(data.get("confidence", 0.9))

                if tom_tat:
                    return {
                        "tom_tat": tom_tat,
                        "confidence": conf,
                        "method": "gemini_vision" if is_vision else "gemini"
                    }
            except Exception:
                pass

        # 2. Dự phòng trực tiếp qua REST API (chuẩn Google AI Studio như dự án chấm điểm bài viết)
        if self.api_key and self.mode != "off":
            try:
                import requests
                import base64

                parts = [{"text": prompt}]
                if is_vision and img_bytes:
                    b64_data = base64.b64encode(img_bytes).decode("utf-8")
                    parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64_data}})

                headers = {
                    "Content-Type": "application/json",
                    "x-goog-api-key": self.api_key
                }
                payload = {
                    "contents": [{"parts": parts}],
                    "generationConfig": {"response_mime_type": "application/json"}
                }

                # Chuỗi model ứng viên để thử nghiệm
                trial_models = []
                for m in [self.model_name, "gemini-flash-lite-latest", "gemini-3.8-flash", "gemini-3.8-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"]:
                    clean_m = (m or "").replace("models/", "").strip()
                    if clean_m and clean_m not in trial_models:
                        trial_models.append(clean_m)

                for trial_m in trial_models:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{trial_m}:generateContent?key={self.api_key}"
                    resp = requests.post(url, headers=headers, json=payload, timeout=15)
                    if resp.status_code == 200:
                        resp_data = resp.json()
                        candidates = resp_data.get("candidates", [])
                        if candidates:
                            parts_out = candidates[0].get("content", {}).get("parts", [])
                            if parts_out:
                                raw_text = parts_out[0].get("text", "").strip()
                                if raw_text.startswith("```"):
                                    raw_text = re.sub(r"^```(json)?\s*", "", raw_text)
                                    raw_text = re.sub(r"\s*```$", "", raw_text).strip()
                                data = json.loads(raw_text)
                                tom_tat = data.get("tom_tat", "").strip()
                                conf = float(data.get("confidence", 0.9))
                                if tom_tat:
                                    self.model_name = trial_m
                                    return {
                                        "tom_tat": tom_tat,
                                        "confidence": conf,
                                        "method": "gemini_rest"
                                    }
            except Exception:
                pass

        # Fallback về rule-based nếu Gemini gọi lỗi
        return {
            "tom_tat": self.rule_based_summary(trich_yeu),
            "confidence": 0.7,
            "method": "rule_based (gemini_fallback)"
        }

import time
import re
from typing import List, Dict, Any, Optional

IS_DATA_ROW_JS = """
const vis = c => !!(c.offsetWidth || c.offsetHeight || c.getClientRects().length);
const txt = c => (c.innerText || '').replace(/\\s+/g, ' ').trim();
const isData = tr => {
    const cells = Array.from(tr.cells || []).filter(vis);
    if (cells.length < 3) return false;
    if (/^\\d+[.)]?$/.test(txt(cells[0]))) return true;
    return cells.some(c => txt(c).length >= 12);
};
"""

ROW_VISIBLE_CELLS_JS = """
tr => Array.from(tr.cells || []).map((c, i) => ({
    i: i,
    v: !!(c.offsetWidth || c.offsetHeight || c.getClientRects().length),
    t: (c.innerText || '').trim()
})).filter(x => x.v)
"""

HEADER_VISIBLE_JS = """
table => {
    const vis = c => !!(c.offsetWidth || c.offsetHeight || c.getClientRects().length);
    let cells = Array.from(table.querySelectorAll('thead th, thead td')).filter(vis);
    if (!cells.length) { 
        const tr = table.querySelector('tr'); 
        if (tr) cells = Array.from(tr.cells).filter(vis); 
    }
    return cells.map(c => (c.innerText || '').replace(/\\s+/g, ' ').trim());
}
"""

ROW_DIRECT_DOCID_JS = """
tr => {
    let docid = null;
    const allAttr = (tr.getAttribute('onclick') || '') + ' ' + (tr.getAttribute('data-id') || '') + ' ' + (tr.getAttribute('id') || '');
    let m = allAttr.match(/showDocDetail\\s*\\(\\s*'?(\\d+)'?/i) ||
            allAttr.match(/allFileDownload\\s*\\(\\s*'?(\\d+)'?/i) ||
            allAttr.match(/zipfileDownload_\\([^,)]*,\\s*'?(\\d+)'?\\)/i) || 
            allAttr.match(/docid[=:]\\s*'?(\\d+)'?/i) || 
            allAttr.match(/dsmore[=:]\\s*'?(\\d+)'?/i);
    if (m) return m[1];
    
    const links = Array.from(tr.querySelectorAll('a, [onclick]'));
    for (const l of links) {
        const h = (l.getAttribute('href') || '') + ' ' + (l.getAttribute('onclick') || '');
        const lm = h.match(/allFileDownload\\s*\\(\\s*'?(\\d+)'?/i) ||
                   h.match(/showDocDetail\\s*\\(\\s*'?(\\d+)'?/i) ||
                   h.match(/zipfileDownload_\\([^,)]*,\\s*'?(\\d+)'?\\)/i) || 
                   h.match(/dsmore=(\\d+)/i) || 
                   h.match(/docid=(\\d+)/i) || 
                   h.match(/detail\\s*\\(\\s*'?(\\d+)'?\\)/i);
        if (lm) return lm[1];
    }
    return null;
}
"""

GET_ZIP_PARAMS_JS = """
() => {
    const vis = e => e.offsetWidth > 0 && e.offsetHeight > 0 && e.getClientRects().length > 0;
    const els = Array.from(document.querySelectorAll('[onclick*="zipfileDownload_"]')).filter(vis);
    return els.length ? els[0].getAttribute('onclick') : null;
}
"""


def parse_row_record(headers: List[str], texts: List[str]) -> Dict[str, Any]:
    """Phân tích các ô dữ liệu của một dòng văn bản trong bảng kết quả."""
    rec = {}
    for idx, tx in enumerate(texts):
        h = headers[idx] if idx < len(headers) and headers[idx] else f"Cột_{idx+1}"
        rec[h] = tx

    # Tìm cột Trích yếu (thường là cột dài nhất)
    title_cell_idx = max(range(len(texts)), key=lambda i: len(texts[i])) if texts else 0
    title = texts[title_cell_idx] if texts else ""

    # Trích xuất Ngày văn bản
    date_vb_keywords = ["ngày văn bản", "ngày vb", "ngày ban hành", "ngày phát hành", "ngày ký"]
    exclude_keywords = [
        "ngày đến", "ngày nhận", "ngày gửi", "ngày vào sổ",
        "ngày nhập", "ngày tạo", "ngày cập nhật", "hạn xử lý",
        "hạn giải quyết", "hạn trả lời", "hạn"
    ]

    ngay = ""
    found_date_col = False

    for h, val in rec.items():
        h_lower = h.lower()
        if any(k in h_lower for k in date_vb_keywords):
            if not any(ex in h_lower for ex in ["ngày đến", "ngày nhận", "ngày gửi", "ngày vào sổ", "ngày nhập"]):
                found_date_col = True
                m = re.search(r"\b(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{4})\b", val)
                if m:
                    ngay = m.group(1).replace("-", "/").replace(".", "/")
                break

    if not found_date_col:
        for h, val in rec.items():
            h_lower = h.lower()
            if "ngày" in h_lower and not any(ex in h_lower for ex in exclude_keywords):
                found_date_col = True
                m = re.search(r"\b(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{4})\b", val)
                if m:
                    ngay = m.group(1).replace("-", "/").replace(".", "/")
                break

    if not found_date_col:
        for tx in texts:
            m = re.search(r"\b(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{4})\b", tx)
            if m:
                ngay = m.group(1).replace("-", "/").replace(".", "/")
                break

    if ngay:
        dm_match = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", ngay)
        if dm_match:
            d, mth, y = int(dm_match.group(1)), int(dm_match.group(2)), int(dm_match.group(3))
            if 1 <= d <= 31 and 1 <= mth <= 12 and 1900 <= y <= 2100:
                ngay = f"{d:02d}/{mth:02d}/{y}"
            else:
                ngay = ""
        else:
            ngay = ""

    # Tìm số ký hiệu
    so_kh = ""
    for tx in texts:
        if "/" in tx and len(tx) < 35 and not re.search(r"^\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{4}$", tx):
            so_kh = tx
            break

    # Tìm cơ quan ban hành
    cq = ""
    for h, val in rec.items():
        if any(k in h.lower() for k in ["cơ quan", "đơn vị ban hành", "ban hành"]):
            cq = val
            break

    # Tìm loại văn bản
    loai_vb = ""
    for h, val in rec.items():
        if "loại" in h.lower() and "văn bản" in h.lower():
            loai_vb = val
            break

    return {
        "title_cell_idx": title_cell_idx,
        "trich_yeu": title,
        "ngay": ngay,
        "has_ngay": bool(ngay),
        "found_date_col": found_date_col,
        "so_ky_hieu": so_kh,
        "co_quan": cq,
        "loai_van_ban": loai_vb,
        "record": rec
    }


AGENCY_SEARCH_ALIASES = [
    # Sở Xây dựng
    (r"^(sxd|sở\s*xd|so\s*xd|so\s*xay\s*dung|sở\s*xây\s*dựng)$", "Sở Xây dựng"),
    # Sở Tài chính
    (r"^(stc|sở\s*tc|so\s*tc|so\s*tai\s*chinh|sở\s*tài\s*chính)$", "Sở Tài chính"),
    # UBND TP Hà Nội
    (r"^(ubnd\s*tp(\s*hà\s*nội|\s*hn)?|ủy\s*ban\s*nhân\s*dân\s*thành\s*phố(\s*hà\s*nội)?|uy\s*ban\s*nhan\s*dan\s*thanh\s*pho.*)$", "UBND thành phố Hà Nội"),
    # Văn phòng UBND
    (r"^(vp\s*ubnd(\s*tp)?|văn\s*phòng\s*ubnd.*|van\s*phong\s*ubnd.*)$", "Văn phòng UBND thành phố Hà Nội"),
    # Sở Quy hoạch - Kiến trúc
    (r"^(sqhkt|sở\s*qh-?kt|so\s*qh-?kt|quy\s*hoạch\s*kiến\s*trúc|so\s*quy\s*hoach.*)$", "Sở Quy hoạch - Kiến trúc"),
    # Sở Kế hoạch và Đầu tư
    (r"^(skhđt|skhdt|sở\s*kh&?đt|sở\s*kh&?dt|so\s*kh&?dt|kế\s*hoạch\s*(và|\&)\s*đầu\s*tư|so\s*ke\s*hoach.*)$", "Sở Kế hoạch và Đầu tư"),
    # Sở Tài nguyên và Môi trường
    (r"^(stnmt|sở\s*tn&?mt|so\s*tn&?mt|tài\s*nguyên\s*(và|\&)\s*môi\s*trường|so\s*tai\s*nguyen.*)$", "Sở Tài nguyên và Môi trường"),
    # Sở Giao thông vận tải
    (r"^(sgtvt|sở\s*gtvt|so\s*gtvt|giao\s*thông\s*vận\s*tải|so\s*giao\s*thong.*)$", "Sở Giao thông vận tải"),
    # Sở Nông nghiệp và Môi trường
    (r"^(snnptnt|snn&ptnt|snnmt|sở\s*nn&?ptnt|sở\s*nn&?mt|nông\s*nghiệp.*)$", "Sở Nông nghiệp và Môi trường"),
    # Sở Công Thương
    (r"^(sct|sở\s*ct|so\s*ct|công\s*thương|so\s*cong\s*thuong)$", "Sở Công Thương"),
    # Sở Thông tin và Truyền thông
    (r"^(stttt|stt&?tt|sở\s*tt&?tt|sở\s*tttt|thông\s*tin\s*truyền\s*thông)$", "Sở Thông tin và Truyền thông"),
    # Sở Giáo dục và Đào tạo
    (r"^(sgdđt|sgd&đt|sở\s*gd&?đt|giáo\s*dục\s*(và|\&)\s*đào\s*tạo)$", "Sở Giáo dục và Đào tạo"),
    # Sở Y tế
    (r"^(syt|sở\s*y\s*tế|so\s*y\s*te)$", "Sở Y tế"),
    # Sở Tư pháp
    (r"^(stp|sở\s*tư\s*pháp|so\s*tu\s*phap)$", "Sở Tư pháp"),
    # Sở Khoa học và Công nghệ
    (r"^(skhcn|skh&cn|sở\s*kh&?cn|khoa\s*học\s*(và|\&)\s*công\s*nghệ)$", "Sở Khoa học và Công nghệ"),
    # Cục Thuế
    (r"^(cục\s*thuế.*|cuc\s*thue.*)$", "Cục Thuế thành phố Hà Nội"),
    # HĐND TP
    (r"^(hđnd(\s*tp)?|hdnd(\s*tp)?|hội\s*đồng\s*nhân\s*dân.*)$", "Hội đồng nhân dân thành phố Hà Nội"),
]


def resolve_agency_for_search(agency_input: str) -> str:
    """Tự động chuyển từ viết tắt / tên thông dụng sang tên chính thức trên hệ thống QLVB."""
    if not agency_input:
        return ""
    raw = agency_input.strip()
    norm = re.sub(r"\s+", " ", raw.lower())

    for pat, official in AGENCY_SEARCH_ALIASES:
        if re.search(pat, norm, flags=re.IGNORECASE):
            return official

    return raw


def normalize_date_input(d_str: str) -> str:
    """Chuẩn hóa chuỗi ngày nhập từ người dùng thành định dạng chuẩn dd/mm/yyyy."""
    if not d_str:
        return ""
    d_str = d_str.strip()
    # Khớp yyyy-mm-dd hoặc yyyy/mm/dd
    m_iso = re.match(r"^(\d{4})[-/\.](\d{1,2})[-/\.](\d{1,2})$", d_str)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 1 <= d <= 31 and 1 <= m <= 12 and 1900 <= y <= 2100:
            return f"{d:02d}/{m:02d}/{y:04d}"
    # Khớp d/m/yyyy hoặc dd/mm/yyyy
    m_vn = re.match(r"^(\d{1,2})[-/\.](\d{1,2})[-/\.](\d{4})$", d_str)
    if m_vn:
        d, m, y = int(m_vn.group(1)), int(m_vn.group(2)), int(m_vn.group(3))
        if 1 <= d <= 31 and 1 <= m <= 12 and 1900 <= y <= 2100:
            return f"{d:02d}/{m:02d}/{y:04d}"
    return d_str


class SearchEngine:
    """Xử lý tự động chuyển vào mục Tra cứu văn bản, điền form, phân trang và bóc tách bảng."""

    def __init__(self, page):
        self.page = page

    def get_target_frame(self):
        """Tìm frame (trang chính hoặc iframe) đang chứa form tra cứu văn bản."""
        if not self.page:
            return self.page

        # 1. Kiểm tra trên trang chính
        try:
            if self.page.locator("#txt_trichyeu, input[name='txt_trichyeu']").count() > 0:
                return self.page
        except Exception:
            pass

        # 2. Kiểm tra trong tất cả các iframes con
        try:
            for frame in self.page.frames:
                try:
                    if frame.locator("#txt_trichyeu, input[name='txt_trichyeu']").count() > 0:
                        return frame
                except Exception:
                    continue
        except Exception:
            pass

        return self.page

    def is_in_tra_cuu_page(self) -> bool:
        """Kiểm tra xem form tra cứu đã hiển thị sẵn sàng chưa."""
        if not self.page:
            return False

        # 1. Kiểm tra tiêu đề trang
        try:
            if "tra cứu" in (self.page.title() or "").lower():
                return True
        except Exception:
            pass

        # 2. Kiểm tra URL
        try:
            url = (self.page.url or "").lower()
            if "tfbm5b5x" in url or "m4708" in url or "tracuu" in url:
                return True
        except Exception:
            pass

        # 3. Kiểm tra các phần tử form đặc trưng trên frame hoặc page
        frame = self.get_target_frame()
        try:
            loc = frame.locator("#txt_trichyeu, #txt_so_kyhieu, #btnClickLoading, #dt_basic, input[name='txt_trichyeu']").first
            if loc.is_visible(timeout=1000):
                return True
        except Exception:
            pass

        return False

    def navigate_to_tra_cuu(self, force_reload: bool = False) -> bool:
        """
        Tự động tìm và bấm vào menu 'Tra cứu văn bản' trên giao diện QLVB Hà Nội.
        Hỗ trợ tìm trên trang chính, sidebar, menu điều hướng và trong các frames.
        """
        if not force_reload and self.is_in_tra_cuu_page():
            return True

        # 1. Thử gọi trực tiếp JavaScript link menu m4708 của hệ thống
        try:
            has_link_fn = self.page.evaluate("typeof window.link === 'function'")
            if has_link_fn:
                self.page.evaluate('link("m4708","DBny4Y9wDctV4zAxJybk5EA0",""," ",0,0,"&4c9lTFLwDctm=2&TFbm5B5xCcLw6B9k=0")')
                time.sleep(2.0)
                if self.is_in_tra_cuu_page():
                    return True
        except Exception:
            pass

        # 2. Thử mở menu/sidebar nếu đang thu gọn
        try:
            toggle_btn = self.page.locator("#hide-menu :first-child, .btn-header [title*='menu'], .header-dropdown-toggle").first
            if toggle_btn.is_visible(timeout=500):
                toggle_btn.click()
                time.sleep(0.5)
        except Exception:
            pass

        # 3. Click link menu m4708 hoặc text 'Tra cứu văn bản'
        menu_selectors = [
            "a[href*='m4708']",
            "#m4708",
            "a:has(#m4708)",
            ".menu-item-parent#m4708",
            "a:has-text('Tra cứu văn bản')",
            "span:has-text('Tra cứu văn bản')",
            "li:has-text('Tra cứu văn bản')",
            "[title*='Tra cứu văn bản']",
            "a[href*='tracuu']",
            "a[href*='tra_cuu']",
            "a:has-text('Tra cứu')",
            "span:has-text('Tra cứu')",
            "li:has-text('Tra cứu')",
            "[title*='Tra cứu']"
        ]

        # Tìm và click trên trang chính
        for sel in menu_selectors:
            try:
                loc = self.page.locator(sel).first
                if loc.is_visible(timeout=500):
                    loc.click()
                    time.sleep(1.5)
                    if self.is_in_tra_cuu_page():
                        return True
            except Exception:
                continue

        # Tìm và click bên trong các frames
        try:
            for f in self.page.frames:
                for sel in menu_selectors:
                    try:
                        loc = f.locator(sel).first
                        if loc.is_visible(timeout=500):
                            loc.click()
                            time.sleep(1.5)
                            if self.is_in_tra_cuu_page():
                                return True
                    except Exception:
                        continue
        except Exception:
            pass

        # Chờ tối đa 4 giây để form xuất hiện
        for _ in range(8):
            if self.is_in_tra_cuu_page():
                return True
            time.sleep(0.5)

        return self.is_in_tra_cuu_page()

    def fill_input(self, selector: str, value: str = "", is_date: bool = False) -> bool:
        """
        Điền giá trị trực tiếp vào ô input bằng JS + Playwright force fill (không click chặn 30s).
        Nếu value rỗng thì xóa trắng ô input. Trả về True nếu điền/xóa thành công.
        """
        val_str = "" if value is None else str(value)
        targets = []
        seen_ids = set()
        for t in [self.get_target_frame(), self.page] + list(getattr(self.page, "frames", []) or []):
            if t is not None and id(t) not in seen_ids:
                seen_ids.add(id(t))
                targets.append(t)

        def _find_locator():
            for t in targets:
                try:
                    raw_loc = t.locator(selector)
                    try:
                        total_cnt = raw_loc.count()
                        if isinstance(total_cnt, int) and total_cnt > 1:
                            for idx in range(total_cnt):
                                cand = raw_loc.nth(idx)
                                try:
                                    if cand.is_visible(timeout=200):
                                        return cand, t
                                except Exception:
                                    continue
                    except Exception:
                        pass
                    loc = raw_loc.first
                    if loc.count() > 0:
                        return loc, t
                except Exception:
                    continue
            return None, None

        target_loc = None
        target_frame = None
        deadline = time.time() + (5.0 if val_str else 1.5)
        while time.time() <= deadline:
            target_loc, target_frame = _find_locator()
            if target_loc is not None:
                break
            time.sleep(0.25)

        if target_loc is None:
            return not bool(val_str)

        def _sync_all_in_frame(frame_obj, sel: str, text_val: str):
            if frame_obj is None:
                return
            try:
                frame_obj.evaluate(
                    """({sel, val}) => {
                        const els = Array.from(document.querySelectorAll(sel));
                        for (const el of els) {
                            try {
                                el.value = val;
                                if (typeof window.jQuery === 'function') {
                                    try { window.jQuery(el).val(val); } catch (e) {}
                                }
                                el.dispatchEvent(new Event('input', { bubbles: true }));
                                el.dispatchEvent(new Event('change', { bubbles: true }));
                                el.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }));
                            } catch (e) {}
                        }
                    }""",
                    {"sel": sel, "val": text_val}
                )
            except Exception:
                pass

        def _set_js(el_loc, text_val: str):
            el_loc.evaluate("""(el, val) => {
                el.value = val;
                if (typeof window.jQuery === 'function') {
                    try { window.jQuery(el).val(val); } catch (e) {}
                }
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
                el.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }));
            }""", text_val)

        if val_str:
            try:
                _set_js(target_loc, val_str)
            except Exception:
                pass
            try:
                target_loc.fill(val_str, timeout=1500, force=True)
            except Exception:
                pass
            actual = ""
            try:
                actual = str(target_loc.evaluate("el => el.value || ''") or "")
            except Exception:
                actual = ""
            if actual.strip() != val_str.strip():
                try:
                    _set_js(target_loc, val_str)
                    actual = str(target_loc.evaluate("el => el.value || ''") or "")
                except Exception:
                    pass
            _sync_all_in_frame(target_frame, selector, val_str)
            if is_date:
                try:
                    target_loc.press("Escape", timeout=500)
                except Exception:
                    pass
                try:
                    target_loc.evaluate("el => { try { el.blur(); } catch(e) {} }")
                except Exception:
                    pass
            return actual.strip() == val_str.strip()

        try:
            target_loc.evaluate("""el => {
                if (el.value) {
                    el.value = '';
                    if (typeof window.jQuery === 'function') {
                        try { window.jQuery(el).val(''); } catch (e) {}
                    }
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                }
            }""")
        except Exception:
            pass
        _sync_all_in_frame(target_frame, selector, "")
        return True

    def fill_search_form(
        self,
        keyword: str = "",
        so_ky_hieu: str = "",
        co_quan: str = "",
        from_date: str = "",
        to_date: str = "",
        exact: bool = False
    ):
        """Đảm bảo đang ở trang Tra cứu văn bản rồi điền các trường tìm kiếm nâng cao."""
        # 1. Tự động chuyển vào mục Tra cứu văn bản nếu chưa có form
        self.navigate_to_tra_cuu()

        try:
            self.close_detail_modal()
        except Exception:
            pass

        frame = self.get_target_frame()
        try:
            frame.evaluate("""() => {
                if (typeof window.page !== 'undefined' && window.page !== null) {
                    try { window.page.curr_page = 1; } catch (e) {}
                }
                const quickSels = ['#txtname', '#txt_search', '#menusearch', "input[name='txtname']"];
                for (const sel of quickSels) {
                    document.querySelectorAll(sel).forEach(el => {
                        if (el && el.value) {
                            el.value = '';
                            if (typeof window.jQuery === 'function') {
                                try { window.jQuery(el).val(''); } catch (e) {}
                            }
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                            el.dispatchEvent(new Event('change', { bubbles: true }));
                        }
                    });
                }
            }""")
        except Exception:
            pass

        # 2. Điền Trích yếu
        ok_kw = self.fill_input("#txt_trichyeu, input[name='txt_trichyeu'], input[name='TFXw3zPu6BLeUBAx']", keyword)

        # 3. Điền Số ký hiệu (id chuẩn là txt_so_kyhieu)
        ok_so = self.fill_input("#txt_so_kyhieu, #txt_sokyhieu, #txt_sohieu, input[name='txt_so_kyhieu'], input[name='TFXw3zLl3yj16EbbTO..']", so_ky_hieu)

        # 4. Điền Cơ quan / Đơn vị ban hành (tự động chuẩn hóa alias và id chuẩn là txt_coquan_banhanh)
        norm_cq = resolve_agency_for_search(co_quan)
        ok_cq = self.fill_input("#txt_coquan_banhanh, input[name='TFXw3yLlD3AXCb9Y4B1e4B1e'], #txt_donvi_banhanh, #txt_cqbanhanh, input[placeholder*='ban hành']", norm_cq)

        # 5. Điền Từ ngày / Đến ngày (chuẩn hóa dd/mm/yyyy và id chuẩn txt_start_date_theoky, txt_end_date_theoky)
        norm_from = normalize_date_input(from_date)
        norm_to = normalize_date_input(to_date)
        ok_from = self.fill_input("#txt_start_date_theoky, input[name='TFXw3zLw43Hw3yPXTEAVTEXbCyj1'], input[placeholder*='Từ ngày'], input[placeholder*='Tu ngay'], #txt_tungay, #tungay", norm_from, is_date=True)
        ok_to = self.fill_input("#txt_end_date_theoky, input[name='TFXw3yAk5t9a43Pb3zPe5B9hUO..'], input[placeholder*='Đến ngày'], input[placeholder*='Den ngay'], #txt_denngay, #denngay", norm_to, is_date=True)

        failed_fields = []
        if keyword and ok_kw is False:
            failed_fields.append("Trích yếu")
        if so_ky_hieu and ok_so is False:
            failed_fields.append("Số ký hiệu")
        if norm_cq and ok_cq is False:
            failed_fields.append("Cơ quan ban hành")
        if norm_from and ok_from is False:
            failed_fields.append("Từ ngày")
        if norm_to and ok_to is False:
            failed_fields.append("Đến ngày")
        if failed_fields:
            raise RuntimeError(
                f"Không điền được trường tìm kiếm ({', '.join(failed_fields)}) trên giao diện QLVB; đã hủy tìm kiếm để tránh tải nhầm toàn bộ kho văn bản."
            )

        # 6. Checkbox Tìm chính xác
        try:
            chk = frame.locator("#chk_search_chinhxac, #chk_chinhxac, input[name='IyLe6x9v5Btu4yXV4yXfCcX04BK.']").first
            if chk.is_visible(timeout=500):
                if exact and not chk.is_checked():
                    chk.check()
                elif not exact and chk.is_checked():
                    chk.uncheck()
        except Exception:
            pass

    def trigger_search(self, prefer_click: bool = False) -> bool:
        """Bấm nút Tìm kiếm (tìm trên frame phù hợp)."""
        frame = self.get_target_frame()

        def _try_click_btn() -> bool:
            try:
                btn = frame.locator("#btnClickLoading, #btn_timkiem, button:has-text('Tìm kiếm'), input[value='Tìm kiếm']").first
                if btn.is_visible(timeout=2500):
                    btn.click()
                    return True
            except Exception:
                pass
            return False

        def _try_js_search() -> bool:
            try:
                has_fn = frame.evaluate("typeof window.btnSearchAdvanceClick === 'function'")
                if has_fn:
                    frame.evaluate("if (typeof check_button_click === 'function') check_button_click(); btnSearchAdvanceClick();")
                    return True
            except Exception:
                pass
            return False

        if prefer_click:
            if _try_click_btn():
                return True
            if _try_js_search():
                return True
        else:
            if _try_js_search():
                return True
            if _try_click_btn():
                return True

        # 3. Thử nút có text "Tìm kiếm"
        try:
            btn = frame.get_by_role("button", name="Tìm kiếm").first
            if btn.is_visible(timeout=2000):
                btn.click()
                return True
        except Exception:
            pass

        # 4. Fallback: Nhấn phím Enter trong ô trích yếu
        try:
            frame.locator("#txt_trichyeu, input[name='txt_trichyeu']").first.press("Enter")
            return True
        except Exception:
            return False

    def ensure_page_size_100(self):
        """Chọn hiển thị 100 bản ghi/trang để tối ưu phân trang."""
        frame = self.get_target_frame()
        try:
            sel = frame.locator("#selectPageRec").first
            if sel.is_visible(timeout=2000):
                cur_val = sel.input_value(timeout=2000)
                if cur_val != "100":
                    snap = self.capture_search_snapshot()
                    sel.select_option("100", timeout=2000)
                    self.wait_for_search_results(snap, timeout_sec=10.0)
                    return
                return
        except Exception:
            pass

        try:
            selects = frame.locator("select").all()
            for s in selects:
                options = s.evaluate("el => Array.from(el.options).map(o => o.value)")
                if "100" in options:
                    if s.input_value(timeout=2000) != "100":
                        snap = self.capture_search_snapshot()
                        s.select_option("100", timeout=2000)
                        self.wait_for_search_results(snap, timeout_sec=10.0)
                    break
        except Exception:
            pass

    def extract_all_doc_types(self) -> List[str]:
        """Tự động quét và trích xuất danh mục tất cả Loại văn bản từ form Tra cứu văn bản trên web."""
        try:
            self.navigate_to_tra_cuu()
        except Exception:
            pass

        frame = self.get_target_frame()
        js_code = """
        () => {
            const results = [];
            const frames = [window];
            try {
                for (let i = 0; i < window.frames.length; i++) {
                    frames.push(window.frames[i]);
                }
            } catch (e) {}

            for (const win of frames) {
                try {
                    const doc = win.document;
                    if (!doc) continue;
                    const allSelects = Array.from(doc.querySelectorAll('select'));
                    for (const sel of allSelects) {
                        const idName = ((sel.id || '') + ' ' + (sel.name || '')).toLowerCase();
                        let labelText = '';
                        if (sel.id) {
                            const lbl = doc.querySelector(`label[for="${sel.id}"]`);
                            if (lbl) labelText = lbl.innerText.toLowerCase();
                        }
                        if (!labelText) {
                            const container = sel.closest('.form-group, tr, td, div');
                            if (container) {
                                const lbl = container.querySelector('label, .control-label, td:first-child');
                                if (lbl) labelText = lbl.innerText.toLowerCase();
                            }
                        }

                        const opts = Array.from(sel.options || []).map(o => (o.text || '').trim()).filter(Boolean);
                        const isLoaiVbSelect = idName.includes('loai') || idName.includes('type') || labelText.includes('loại văn bản') || labelText.includes('loại vb');
                        const hasKnownTypes = opts.some(t => {
                            const tl = t.toLowerCase();
                            return tl.includes('quyết định') || tl.includes('công văn') || tl.includes('báo cáo') || tl.includes('thông báo') || tl.includes('tờ trình');
                        });

                        if (isLoaiVbSelect || hasKnownTypes) {
                            for (const o of opts) {
                                const clean = o.trim();
                                if (clean && !clean.startsWith('---') && !clean.toLowerCase().includes('tất cả') && !clean.toLowerCase().includes('chọn') && clean.length > 1) {
                                    results.push(clean);
                                }
                            }
                        }
                    }

                    // Kiểm tra cả input có datalist autocomplete
                    const inputs = Array.from(doc.querySelectorAll("input[list], input[id*='loai'], input[name*='loai']"));
                    for (const inp of inputs) {
                        const listId = inp.getAttribute('list');
                        if (listId) {
                            const dl = doc.getElementById(listId);
                            if (dl) {
                                const dlOpts = Array.from(dl.querySelectorAll('option')).map(o => (o.value || o.text || '').trim()).filter(Boolean);
                                results.push(...dlOpts);
                            }
                        }
                    }
                } catch (e) {}
            }
            return Array.from(new Set(results));
        }
        """
        try:
            types = frame.evaluate(js_code)
            if types:
                return [str(t).strip() for t in types if str(t).strip()]
        except Exception:
            pass

        try:
            types = self.page.evaluate(js_code)
            if types:
                return [str(t).strip() for t in types if str(t).strip()]
        except Exception:
            pass

        return []

    def is_session_expired(self) -> bool:
        """Kiểm tra xem phiên làm việc có bị đăng xuất hay không."""
        try:
            url = self.page.url.lower()
            if "login" in url or "dangnhap" in url or "sso" in url or "auth" in url:
                return True
            has_pw = self.page.locator("input[type='password']:visible").count() > 0
            if has_pw:
                return True
            has_expired = self.page.evaluate("""() => {
                const text = document.body ? document.body.innerText.toLowerCase() : '';
                return text.includes('hết hạn phiên') || text.includes('phiên làm việc đã kết thúc') || text.includes('vui lòng đăng nhập lại') || text.includes('hết thời gian làm việc');
            }""")
            return bool(has_expired)
        except Exception:
            return False

    def get_search_results_count(self) -> int:
        """Đọc tổng số kết quả tìm thấy hiển thị trên giao diện."""
        frame = self.get_target_frame()
        try:
            cnt = frame.evaluate(f"""() => {{
                // 0. Nếu bảng #dt_basic hiển thị rõ không có dữ liệu thì trả về 0 ngay (tránh dùng totalRecManual cũ)
                const tblCheck = document.querySelector('#dt_basic');
                const listWrap = document.querySelector('#div_data_list');
                {IS_DATA_ROW_JS}
                if (tblCheck) {{
                    const dataRows = Array.from(tblCheck.querySelectorAll('tbody tr')).filter(isData);
                    const tblTxt = (tblCheck.innerText || '').toLowerCase();
                    const wrapTxt = (listWrap ? listWrap.innerText : '').toLowerCase();
                    if (dataRows.length === 0 && (
                        tblTxt.includes('không tìm thấy') || tblTxt.includes('không có dữ liệu') || tblTxt.includes('no data available') ||
                        wrapTxt.includes('không tìm thấy') || wrapTxt.includes('không có dữ liệu')
                    )) {{
                        return 0;
                    }}
                }}

                // 1. Kiểm tra biến kết quả động chính xác nhất trên hệ thống QLVB Hà Nội
                if (typeof window.totalRecManual !== 'undefined' && window.totalRecManual !== null && window.totalRecManual >= 0) {{
                    return parseInt(window.totalRecManual, 10);
                }}

                // 2. Kiểm tra phần tử chuẩn #page_comment_text hoặc .total_rec
                const commentEl = document.querySelector('#page_comment_text, .total_rec');
                if (commentEl) {{
                    const t = (commentEl.innerText || '').trim();
                    const m = t.match(/Tổng\\s*số\\s*bản\\s*ghi\\s*:?\\s*(\\d+)/i) || t.match(/(\\d+)/);
                    if (m) return parseInt(m[1], 10);
                }}

                // 3. Tìm trong các nhãn hiển thị số lượng
                const els = Array.from(document.querySelectorAll('span, div, b, td, label'));
                for (const el of els) {{
                    if (el.offsetWidth <= 0 && el.offsetHeight <= 0) continue;
                    const t = (el.innerText || '').trim();
                    const m = t.match(/tổng\\s*số\\s*(?:bản\\s*ghi)?\\s*:?\\s*(\\d+)/i) ||
                              t.match(/tìm\\s*thấy\\s*:?\\s*(\\d+)/i);
                    if (m) return parseInt(m[1], 10);
                }}

                // 4. Fallback: đếm số hàng dữ liệu thực tế trong bảng #dt_basic
                const tbl = document.querySelector('#dt_basic');
                if (tbl) {{
                    const trs = Array.from(tbl.querySelectorAll('tbody tr')).filter(tr => {{
                        const txt = (tr.innerText || '').trim();
                        return txt && !txt.includes('Không tìm thấy') && !txt.includes('Không có dữ liệu');
                    }});
                    return trs.length;
                }}

                return 0;
            }}""")
            if cnt is not None:
                return cnt
        except Exception:
            pass
        rows = self.parse_current_table_rows()
        return len(rows)

    def capture_search_snapshot(self) -> Dict[str, Any]:
        """Đánh dấu trạng thái bảng kết quả trước khi tìm kiếm để phân biệt kết quả mới với dữ liệu cũ."""
        frame = self.get_target_frame()
        try:
            snap = frame.evaluate(f"""() => {{
                document.querySelectorAll('[data-qlvb-stale]').forEach(el => el.removeAttribute('data-qlvb-stale'));

                const tbl = document.querySelector('#dt_basic') || document.querySelector('table');
                const tbody = tbl ? tbl.querySelector('tbody') : null;

                let prevTotal = null;
                if (typeof window.totalRecManual !== 'undefined' && window.totalRecManual !== null) {{
                    const parsed = parseInt(window.totalRecManual, 10);
                    if (!isNaN(parsed)) prevTotal = parsed;
                }}
                if (prevTotal === null) {{
                    const commentEl = document.querySelector('#page_comment_text, .total_rec');
                    if (commentEl) {{
                        const m = (commentEl.innerText || '').match(/(\\d+)/);
                        if (m) prevTotal = parseInt(m[1], 10);
                    }}
                }}

                // Reset biến tổng của QLVB để tránh giữ nhầm tổng số bản ghi của dự án trước
                try {{ window.totalRecManual = null; }} catch (e) {{}}

                if (tbody) {{
                    const allRows = Array.from(tbody.querySelectorAll('tr'));
                    if (allRows.length > 0) {{
                        allRows.forEach(tr => tr.setAttribute('data-qlvb-stale', '1'));
                    }} else {{
                        tbody.setAttribute('data-qlvb-stale', '1');
                    }}
                }} else if (tbl) {{
                    tbl.setAttribute('data-qlvb-stale', '1');
                }}

                {IS_DATA_ROW_JS}
                const trs = tbody ? Array.from(tbody.querySelectorAll('tr')).filter(isData) : [];
                const sigRows = trs.slice(0, 3).map(tr => (tr.innerText || '').trim().slice(0, 80)).join('||');
                return {{
                    prev_total: prevTotal,
                    prev_sig: `${{trs.length}}|${{sigRows}}`,
                    had_rows: trs.length > 0
                }};
            }}""")
            return snap if isinstance(snap, dict) else {}
        except Exception:
            return {}

    def wait_for_search_results(
        self,
        prev_snapshot: Optional[Dict[str, Any]] = None,
        timeout_sec: float = 15.0
    ) -> bool:
        """Chờ phản hồi AJAX sau khi bấm Tìm kiếm, không bị nhầm với bảng dữ liệu cũ trước đó."""
        time.sleep(0.8)
        start = time.time()
        frame = self.get_target_frame()
        prev_total = prev_snapshot.get("prev_total") if isinstance(prev_snapshot, dict) else None
        prev_sig = prev_snapshot.get("prev_sig") if isinstance(prev_snapshot, dict) else None
        had_rows = bool(prev_snapshot.get("had_rows")) if isinstance(prev_snapshot, dict) else False
        last_state: Dict[str, Any] = {}

        while time.time() - start < timeout_sec:
            try:
                state = frame.evaluate(f"""() => {{
                    const spinnerEls = Array.from(document.querySelectorAll('.fa-spinner, .loading, #loading'));
                    const visibleSpinner = spinnerEls.some(el => el.offsetWidth > 0 || el.offsetHeight > 0);
                    const btnLoading = document.querySelector('#btnClickLoading');
                    const btnDisabled = Boolean(btnLoading && btnLoading.disabled);
                    const listWrap = document.querySelector('#div_data_list');
                    const listText = (listWrap ? listWrap.innerText : '').toLowerCase();
                    const loadingText = listText.includes('đang tải') || listText.includes('loading');

                    const stillStale = Boolean(document.querySelector('[data-qlvb-stale="1"]'));

                    const tbl = document.querySelector('#dt_basic') || document.querySelector('table');
                    {IS_DATA_ROW_JS}
                    const trs = tbl ? Array.from(tbl.querySelectorAll('tbody tr')).filter(isData) : [];
                    const sigRows = trs.slice(0, 3).map(tr => (tr.innerText || '').trim().slice(0, 80)).join('||');
                    const curSig = `${{trs.length}}|${{sigRows}}`;

                    const tblText = (tbl ? tbl.innerText : '').toLowerCase();
                    const bodyText = (document.body ? document.body.innerText : '').toLowerCase();
                    const hasNoData = trs.length === 0 && (
                        tblText.includes('không tìm thấy') || tblText.includes('không có dữ liệu') || tblText.includes('no data available') ||
                        listText.includes('không tìm thấy') || listText.includes('không có dữ liệu') ||
                        bodyText.includes('không tìm thấy') || bodyText.includes('không có dữ liệu') || bodyText.includes('no data available')
                    );

                    let curTotal = null;
                    if (typeof window.totalRecManual !== 'undefined' && window.totalRecManual !== null) {{
                        const parsed = parseInt(window.totalRecManual, 10);
                        if (!isNaN(parsed)) curTotal = parsed;
                    }}
                    if (curTotal === null) {{
                        const commentEl = document.querySelector('#page_comment_text, .total_rec');
                        if (commentEl) {{
                            const m = (commentEl.innerText || '').match(/(\\d+)/);
                            if (m) curTotal = parseInt(m[1], 10);
                        }}
                    }}

                    return {{
                        loading: visibleSpinner || btnDisabled || loadingText,
                        stillStale: stillStale,
                        rowCount: trs.length,
                        hasNoData: hasNoData,
                        curTotal: curTotal,
                        curSig: curSig
                    }};
                }}""")
                if isinstance(state, dict):
                    last_state = state
                    if not state.get("loading"):
                        sig_changed = prev_sig is not None and state.get("curSig") != prev_sig
                        total_changed = (
                            prev_total is not None
                            and state.get("curTotal") is not None
                            and state.get("curTotal") != prev_total
                        )
                        if not state.get("stillStale") or state.get("hasNoData") or sig_changed or total_changed:
                            time.sleep(0.5)
                            return True
            except Exception:
                pass
            time.sleep(0.4)

        if last_state and (prev_sig is not None or had_rows):
            if last_state.get("stillStale") and last_state.get("curSig") == prev_sig and not last_state.get("hasNoData"):
                return False

        return bool(last_state and (last_state.get("rowCount", 0) > 0 or last_state.get("hasNoData")))

    def wait_for_table_loaded(self, timeout_sec: float = 6.0) -> bool:
        """Chờ cho đến khi bảng kết quả #dt_basic nạp xong dữ liệu."""
        start = time.time()
        frame = self.get_target_frame()
        while time.time() - start < timeout_sec:
            try:
                cnt = frame.evaluate(f"""() => {{
                    const tbl = document.querySelector('#dt_basic') || document.querySelector('table');
                    if (!tbl) return 0;
                    {IS_DATA_ROW_JS}
                    const trs = Array.from(tbl.querySelectorAll('tbody tr'));
                    return trs.filter(isData).length;
                }}""")
                if cnt > 0:
                    return True

                has_no_data = frame.evaluate("""() => {
                    const text = (document.body ? document.body.innerText : '').toLowerCase();
                    return text.includes('không tìm thấy') || text.includes('không có dữ liệu') || text.includes('no data available');
                }""")
                if has_no_data:
                    return True
            except Exception:
                pass
            time.sleep(0.4)
        return False

    def execute_search(
        self,
        keyword: str = "",
        so_ky_hieu: str = "",
        co_quan: str = "",
        from_date: str = "",
        to_date: str = "",
        exact: bool = False,
        timeout_sec: float = 15.0
    ) -> bool:
        """Điền tiêu chí, kích hoạt tìm kiếm và đảm bảo bảng DOM đã cập nhật kết quả mới (không giữ kết quả dự án cũ)."""
        self.fill_search_form(
            keyword=keyword,
            so_ky_hieu=so_ky_hieu,
            co_quan=co_quan,
            from_date=from_date,
            to_date=to_date,
            exact=exact
        )
        snap = self.capture_search_snapshot()
        self.trigger_search()
        ok = self.wait_for_search_results(snap, timeout_sec=timeout_sec)
        if ok:
            return True

        # Thử nạp lại trang Tra cứu sạch sẽ nếu DOM cũ vẫn bị treo sau lần tìm thứ nhất
        self.navigate_to_tra_cuu(force_reload=True)
        self.fill_search_form(
            keyword=keyword,
            so_ky_hieu=so_ky_hieu,
            co_quan=co_quan,
            from_date=from_date,
            to_date=to_date,
            exact=exact
        )
        snap2 = self.capture_search_snapshot()
        self.trigger_search(prefer_click=True)
        ok2 = self.wait_for_search_results(snap2, timeout_sec=timeout_sec)
        if not ok2 and snap2.get("had_rows"):
            raise RuntimeError(
                "Hệ thống QLVB chưa cập nhật kết quả tìm kiếm mới (vẫn giữ bảng kết quả của dự án trước). Vui lòng thử lại."
            )
        return ok2

    def parse_current_table_rows(self) -> List[Dict[str, Any]]:
        """Bóc tách các dòng văn bản hiển thị trên bảng hiện tại."""
        results = []
        frame = self.get_target_frame()
        try:
            # 1. Ưu tiên trực tiếp bảng #dt_basic của hệ thống QLVB Hà Nội
            dt_basic = frame.locator("#dt_basic").first
            if dt_basic.is_visible(timeout=1500):
                headers = dt_basic.evaluate(HEADER_VISIBLE_JS)
                rows = dt_basic.locator("tbody tr").all()

                for r_idx, row in enumerate(rows):
                    is_data = row.evaluate(f"tr => {{ {IS_DATA_ROW_JS} return isData(tr); }}")
                    if not is_data:
                        continue

                    cells = row.evaluate(ROW_VISIBLE_CELLS_JS)
                    texts = [re.sub(r"\\s+", " ", c.get("t", "")).strip() for c in cells]

                    parsed_row = parse_row_record(headers, texts)
                    direct_docid = row.evaluate(ROW_DIRECT_DOCID_JS)

                    results.append({
                        "row_index": r_idx,
                        "title_cell_idx": parsed_row["title_cell_idx"],
                        "trich_yeu": parsed_row["trich_yeu"],
                        "ngay": parsed_row["ngay"],
                        "has_ngay": parsed_row["has_ngay"],
                        "found_date_col": parsed_row["found_date_col"],
                        "so_ky_hieu": parsed_row["so_ky_hieu"],
                        "co_quan": parsed_row["co_quan"],
                        "loai_van_ban": parsed_row["loai_van_ban"],
                        "direct_docid": direct_docid,
                        "record": parsed_row["record"]
                    })
                return results

            # 2. Fallback duyệt tất cả các bảng
            tables = frame.locator("table:visible").all()
            best_table = None
            max_rows = 0

            for t in tables:
                cnt = t.evaluate(f"el => {{ {IS_DATA_ROW_JS} return Array.from(el.querySelectorAll('tbody tr')).filter(isData).length; }}")
                if cnt > max_rows:
                    max_rows = cnt
                    best_table = t

            if not best_table:
                return []

            headers = best_table.evaluate(HEADER_VISIBLE_JS)
            rows = best_table.locator("tbody tr").all()

            for r_idx, row in enumerate(rows):
                is_data = row.evaluate(f"tr => {{ {IS_DATA_ROW_JS} return isData(tr); }}")
                if not is_data:
                    continue

                cells = row.evaluate(ROW_VISIBLE_CELLS_JS)
                texts = [re.sub(r"\\s+", " ", c.get("t", "")).strip() for c in cells]

                parsed_row = parse_row_record(headers, texts)
                direct_docid = row.evaluate(ROW_DIRECT_DOCID_JS)

                results.append({
                    "row_index": r_idx,
                    "title_cell_idx": parsed_row["title_cell_idx"],
                    "trich_yeu": parsed_row["trich_yeu"],
                    "ngay": parsed_row["ngay"],
                    "has_ngay": parsed_row["has_ngay"],
                    "found_date_col": parsed_row["found_date_col"],
                    "so_ky_hieu": parsed_row["so_ky_hieu"],
                    "co_quan": parsed_row["co_quan"],
                    "loai_van_ban": parsed_row["loai_van_ban"],
                    "direct_docid": direct_docid,
                    "record": parsed_row["record"]
                })
        except Exception:
            pass

        return results

    def extract_docid_from_detail(self) -> Optional[str]:
        """Lấy docid từ nút 'Nén và tải tất cả' trong phần chi tiết."""
        frame = self.get_target_frame()
        try:
            onclick = frame.evaluate(GET_ZIP_PARAMS_JS)
            if onclick:
                m = re.search(r"zipfileDownload_\\(\\s*'?([^',)]*)'?\\s*,\\s*'?(\\d+)'?", onclick)
                if m:
                    return m.group(2)
        except Exception:
            pass
        return None

    def close_detail_modal(self):
        """Đóng modal/popup chi tiết an toàn bằng Esc hoặc click nút đóng."""
        frame = self.get_target_frame()
        try:
            close_btn = frame.locator("button.close, .modal-header .close, .ui-dialog-titlebar-close, [data-dismiss='modal'], a.btn-close, [title='Đóng']:visible").first
            if close_btn.is_visible(timeout=500):
                close_btn.click()
                time.sleep(0.4)
                return
        except Exception:
            pass

        try:
            self.page.keyboard.press("Escape")
            time.sleep(0.3)
        except Exception:
            pass

    def go_to_next_page(self) -> bool:
        """Chuyển sang trang kết quả kế tiếp (nếu có)."""
        frame = self.get_target_frame()
        # 1. Thử gọi hàm page.gotoPage() của QLVB
        try:
            curr_and_next = frame.evaluate("""() => {
                const activeLi = document.querySelector('ul.pagination li.active');
                if (!activeLi) return null;
                const currPage = parseInt((activeLi.innerText || '').trim(), 10);
                if (isNaN(currPage)) return null;
                return { current: currPage, next: currPage + 1 };
            }""")
            if curr_and_next and curr_and_next.get("next"):
                next_p = curr_and_next["next"]
                has_goto = frame.evaluate("typeof window.page !== 'undefined' && typeof window.page.gotoPage === 'function'")
                if has_goto:
                    frame.evaluate(f"page.gotoPage({next_p})")
                    time.sleep(2.5)
                    return True
        except Exception:
            pass

        # 2. Click các nút chuyển trang
        next_selectors = [
            "ul.pagination li a:has(i.fa-forward):visible",
            "ul.pagination li:not(.active):not(.disabled) a:visible",
            "a[title='Trang sau']:visible",
            "li.next:not(.disabled) a:visible",
            "a.next:visible",
            "a:has-text('»'):visible",
            "a:has-text('Tiếp'):visible",
        ]
        for sel in next_selectors:
            try:
                btn = frame.locator(sel).first
                if btn.is_visible(timeout=1000):
                    btn.click()
                    time.sleep(2.5)
                    return True
            except Exception:
                continue
        return False

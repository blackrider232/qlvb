import io
import os
import re
import sys
import time
import shutil
import zipfile
import urllib.parse
from pathlib import Path
from typing import List, Dict, Any, Optional, Callable

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False


def _to_win_long_path(path: str) -> str:
    """Chuyển sang đường dẫn mở rộng \\\\?\\ trên Windows khi thao tác file dài."""
    if not path:
        return path
    abs_p = os.path.abspath(path)
    if sys.platform.startswith("win") and not abs_p.startswith("\\\\?\\"):
        if abs_p.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_p[2:]
        return "\\\\?\\" + abs_p
    return abs_p


def _build_safe_dest_path(dest_folder: str, filename: str, max_path_len: int = 235) -> str:
    """
    Tạo đường dẫn lưu file an toàn:
    - Làm sạch ký tự cấm trong tên file.
    - Giữ nguyên phần mở rộng và cắt bớt phần tên nếu tổng đường dẫn vượt max_path_len.
    - Tự đánh số _1, _2... nếu trùng tên mà không vượt ngưỡng độ dài.
    """
    abs_dir = os.path.abspath(dest_folder)
    clean_name = re.sub(r'[\\/*?:"<>|\r\n\t]+', "-", (filename or "").strip()).strip(" .")
    if not clean_name:
        clean_name = "attachment"

    stem, ext = os.path.splitext(clean_name)
    stem = stem.strip(" .") or "attachment"

    dedup_reserve = 4  # Dự phòng hậu tố _999
    avail_for_fname = max_path_len - len(abs_dir) - 1
    if avail_for_fname < len(ext) + dedup_reserve + 4:
        avail_for_fname = max(len(ext) + dedup_reserve + 4, 250 - len(abs_dir) - 1)
    max_stem_len = max(4, avail_for_fname - len(ext) - dedup_reserve)

    if len(stem) > max_stem_len:
        stem = stem[:max_stem_len].rstrip(" ._-") or stem[:max_stem_len]

    candidate = os.path.join(abs_dir, f"{stem}{ext}")
    counter = 1
    while os.path.exists(_to_win_long_path(candidate)):
        suffix = f"_{counter}"
        allowed_stem = max(1, avail_for_fname - len(ext) - len(suffix))
        trimmed_stem = stem[:allowed_stem].rstrip(" ._-") or stem[:allowed_stem]
        candidate = os.path.join(abs_dir, f"{trimmed_stem}{suffix}{ext}")
        counter += 1

    return candidate


def classify_download_bytes(data: bytes) -> str:
    """Nhận biết loại file bằng magic bytes đầu file."""
    if not data:
        return "unknown"
    if data.startswith(b"%PDF"):
        return ".pdf"
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        return ".doc"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG"):
        return ".png"
    if data.startswith(b"GIF8"):
        return ".gif"
    if data.startswith(b"Rar!"):
        return ".rar"
    if data.startswith(b"7z\xbc\xaf"):
        return ".7z"
    if data.startswith(b"PK\x03\x04"):
        # Có thể là zip, docx, xlsx, pptx
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                if any(n.startswith("word/") for n in names):
                    return ".docx"
                if any(n.startswith("xl/") for n in names):
                    return ".xlsx"
                if any(n.startswith("ppt/") for n in names):
                    return ".pptx"
        except Exception:
            pass
        return ".zip"
    return "other"


def fix_zip_filename(info: zipfile.ZipInfo) -> str:
    """Sửa lỗi font tiếng Việt khi giải nén ZIP (CP437 -> UTF-8)."""
    name = info.filename
    # Nếu cờ UTF-8 không được set (bit 11)
    if not (info.flag_bits & 0x800):
        try:
            name = name.encode("cp437").decode("utf-8")
        except Exception:
            pass
    return name


def extract_all_from_zip(zip_path: str, dest_folder: str) -> List[str]:
    """Giải nén an toàn toàn bộ file từ ZIP, sửa lỗi tiếng Việt và chống ghi ra ngoài thư mục."""
    extracted_paths = []
    os.makedirs(_to_win_long_path(dest_folder), exist_ok=True)
    dest_path_obj = Path(os.path.abspath(dest_folder)).resolve()

    with zipfile.ZipFile(zip_path, "r") as z:
        for member in z.infolist():
            if member.is_dir():
                continue

            fixed_name = fix_zip_filename(member)
            # Chỉ lấy phần tên file, bỏ cấu trúc thư mục con bên trong zip
            base_name = os.path.basename(fixed_name.replace("\\", "/"))
            if not base_name or base_name.startswith("~"):
                continue

            raw_target = (dest_path_obj / base_name).resolve()
            # Chống zip-slip (ghi ra ngoài thư mục)
            if not str(raw_target).startswith(str(dest_path_obj)):
                continue

            target_file = _build_safe_dest_path(dest_folder, base_name)

            with z.open(member) as source, open(_to_win_long_path(target_file), "wb") as target:
                shutil.copyfileobj(source, target)

            extracted_paths.append(target_file)

    return extracted_paths


class Downloader:
    """Quản lý tải file từ hệ thống QLVB với cơ chế đa tầng (Browser API + ZIP trực tiếp + Fallback quét từng file)."""

    def __init__(self, context=None, log_callback: Optional[Callable[[str], None]] = None):
        self.context = context
        self.log_callback = log_callback
        self.last_error = ""

    def _log(self, msg: str):
        if self.log_callback:
            try:
                self.log_callback(msg)
            except Exception:
                pass

    @staticmethod
    def _parse_cd_filename(content_disposition: str) -> str:
        if "filename=" in (content_disposition or ""):
            m = re.search(r'filename\*?=(?:UTF-8\'\')?["\']?([^"\';\r\n]+)', content_disposition)
            if m:
                return urllib.parse.unquote(m.group(1)).strip()
        return ""

    def download_zip_direct(self, docid: str, dest_folder: str, page_url: str) -> Optional[List[str]]:
        """
        Tầng 2: Tải file zip (hoặc file đơn lẻ) qua link trực tiếp của hệ thống:
        smartoffice/jbm/download_all.jsp?5E1XCBS.=download&5FpXTEW.=&5E9Z6BO.=&5E9Z6BOn=&dsmore=<docid>
        """
        if not docid or not self.context or not REQUESTS_AVAILABLE:
            return None

        parsed = urllib.parse.urlparse(page_url)
        domain = parsed.netloc or "quanlyvanban.hanoi.gov.vn"
        cookies_list = self.context.cookies([f"https://{domain}"])
        cookie_dict = {c["name"]: c["value"] for c in cookies_list}

        zip_url = (
            f"https://{domain}/qlvbdh/smartoffice/jbm/download_all.jsp"
            f"?5E1XCBS.=download&5FpXTEW.=&5E9Z6BO.=&5E9Z6BOn=&dsmore={docid}"
        )

        headers = {
            "Referer": page_url,
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }

        try:
            resp = requests.get(zip_url, cookies=cookie_dict, headers=headers, timeout=120)
            if resp.status_code == 200 and len(resp.content) > 100:
                kind = classify_download_bytes(resp.content[:128])
                if kind == ".zip":
                    extracted = extract_all_from_zip(io.BytesIO(resp.content), dest_folder)
                    return extracted
                if kind in [".pdf", ".docx", ".doc", ".xlsx", ".pptx", ".jpg", ".png", ".rar", ".7z"]:
                    os.makedirs(_to_win_long_path(dest_folder), exist_ok=True)
                    fname = self._parse_cd_filename(resp.headers.get("content-disposition", "")) or f"doc_{docid}{kind}"
                    if not os.path.splitext(fname)[1]:
                        fname += kind
                    dest_file = _build_safe_dest_path(dest_folder, fname)
                    with open(_to_win_long_path(dest_file), "wb") as f_out:
                        f_out.write(resp.content)
                    return [dest_file]
        except Exception as e:
            self.last_error = f"ZIP direct error: {e}"
            self._log(f"        [!] Lỗi tải ZIP trực tiếp: {e}")

        return None

    def download_fallback_individual_files(self, page, dest_folder: str) -> List[str]:
        """
        Tầng 2: Quét tất cả liên kết/file đính kèm trên giao diện chi tiết để tải từng file đơn lẻ.
        """
        if not page or not self.context or not REQUESTS_AVAILABLE:
            return []

        downloaded_paths = []
        os.makedirs(dest_folder, exist_ok=True)

        try:
            domain = urllib.parse.urlparse(page.url).netloc or "quanlyvanban.hanoi.gov.vn"
            cookies_list = self.context.cookies([f"https://{domain}"])
            cookie_dict = {c["name"]: c["value"] for c in cookies_list}
            headers = {
                "Referer": page.url,
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            }

            file_links = page.evaluate("""() => {
                const links = Array.from(document.querySelectorAll('a, button, [onclick]'));
                const results = [];
                for (const el of links) {
                    const href = el.getAttribute('href') || '';
                    const onclick = el.getAttribute('onclick') || '';
                    const text = (el.innerText || '').trim();
                    const title = el.getAttribute('title') || '';
                    
                    const isFileHref = /\\.(pdf|docx?|xlsx?|rar|zip|7z)(\\?|$)/i.test(href);
                    const isDownloadHref = /download|dsmore|fileid|attach/i.test(href);
                    const isDownloadClick = /download|dsmore|fileid|tailieu/i.test(onclick);
                    const isFileText = /\\.(pdf|docx?|xlsx?|rar|zip|7z)$/i.test(text);

                    if (isFileHref || isDownloadHref || isDownloadClick || isFileText) {
                        results.push({
                            href: el.href || href,
                            onclick: onclick,
                            text: text || title || 'attachment'
                        });
                    }
                }
                return results;
            }""")

            seen_urls = set()
            for fl in file_links:
                url = fl.get("href")
                if not url or url in seen_urls or url.startswith("javascript:") or url == "#":
                    continue
                seen_urls.add(url)

                try:
                    resp = requests.get(url, cookies=cookie_dict, headers=headers, timeout=60)
                    if resp.status_code == 200 and len(resp.content) > 100:
                        kind = classify_download_bytes(resp.content[:128])
                        if kind in [".pdf", ".docx", ".doc", ".xlsx", ".zip", ".rar", ".7z"]:
                            fname = ""
                            cd = resp.headers.get("content-disposition", "")
                            if "filename=" in cd:
                                m = re.search(r'filename\*?=(?:UTF-8\'\')?["\']?([^"\';\r\n]+)', cd)
                                if m:
                                    fname = urllib.parse.unquote(m.group(1))
                            if not fname:
                                fname = fl.get("text", "")
                            if not fname or len(fname) < 4:
                                fname = f"attachment_{len(downloaded_paths)+1}{kind}"
                            if not os.path.splitext(fname)[1]:
                                fname += kind

                            clean_name = re.sub(r'[\\/*?:"<>|\r\n\t]+', "-", fname).strip()
                            dest_file = os.path.join(dest_folder, clean_name)
                            counter = 1
                            base_part, ext_part = os.path.splitext(dest_file)
                            while os.path.exists(dest_file):
                                dest_file = f"{base_part}_{counter}{ext_part}"
                                counter += 1

                            with open(dest_file, "wb") as f_out:
                                f_out.write(resp.content)
                            downloaded_paths.append(dest_file)
                except Exception:
                    continue
        except Exception:
            pass

        return downloaded_paths

    def download_via_browser(self, docid: str, dest_folder: str, page) -> List[str]:
        """
        Tải file đính kèm trực tiếp thông qua hàm allFileDownload(docid) của trang web,
        Playwright lắng nghe sự kiện 'download' và lưu file về dest_folder.
        """
        if not page or not docid:
            return []

        self.last_error = ""
        os.makedirs(_to_win_long_path(dest_folder), exist_ok=True)
        downloaded = []
        download_errors = []
        pending_downloads = 0
        active = True
        attached_pages = []
        new_popup_pages = []

        def _list_completed_files() -> List[str]:
            try:
                return [
                    os.path.join(dest_folder, f)
                    for f in os.listdir(_to_win_long_path(dest_folder))
                    if not f.endswith(".tmp") and not f.endswith(".crdownload")
                ]
            except Exception:
                return []

        def _save_dl(dl):
            nonlocal pending_downloads
            if not active:
                return
            pending_downloads += 1
            try:
                fn = getattr(dl, "suggested_filename", None) or f"doc_{docid}.pdf"
                target_path = _build_safe_dest_path(dest_folder, fn, max_path_len=235)
                saved_path = None
                try:
                    dl.save_as(target_path)
                    saved_path = target_path
                except Exception as save_err:
                    self._log(f"        [!] Lỗi lưu file tạm '{fn}': {save_err} -> thử tên ngắn dự phòng...")
                    ext = os.path.splitext(fn)[1] or ".pdf"
                    fallback_fn = f"att_{len(downloaded) + 1}_{int(time.time() * 1000) % 10000}{ext}"
                    fallback_path = _build_safe_dest_path(dest_folder, fallback_fn, max_path_len=235)
                    try:
                        dl.save_as(fallback_path)
                        saved_path = fallback_path
                    except Exception as retry_err:
                        err_msg = f"save_as({fn}): {retry_err}"
                        download_errors.append(err_msg)
                        self._log(f"        [!] Lỗi lưu file '{fn}' kể cả tên ngắn: {retry_err}")

                try:
                    dl.delete()
                except Exception:
                    pass

                if saved_path:
                    long_saved = _to_win_long_path(saved_path)
                    if os.path.exists(long_saved) and os.path.getsize(long_saved) > 0:
                        downloaded.append(saved_path)
            except Exception as e:
                download_errors.append(str(e))
                self._log(f"        [!] Lỗi xử lý sự kiện tải file: {e}")
            finally:
                pending_downloads = max(0, pending_downloads - 1)

        def _on_new_page(p):
            if not active:
                return
            new_popup_pages.append(p)
            try:
                p.on("download", _save_dl)
                attached_pages.append(p)
            except Exception:
                pass

        def _wait_for_downloads(
            initial_timeout: float,
            settle_polls: int = 6,
            max_total_timeout: float = 180.0,
            expected_min: int = 0
        ):
            start_t = time.time()
            prev_count = max(len(downloaded), len(_list_completed_files()))
            quiet_polls = 0
            while True:
                try:
                    page.wait_for_timeout(500)
                except Exception:
                    time.sleep(0.5)

                cur_count = max(len(downloaded), len(_list_completed_files()))
                elapsed = time.time() - start_t

                if cur_count == 0 and pending_downloads == 0:
                    if elapsed >= initial_timeout:
                        break
                    continue

                if elapsed >= max_total_timeout:
                    break

                if pending_downloads > 0 or cur_count > prev_count:
                    quiet_polls = 0
                    prev_count = cur_count
                else:
                    quiet_polls += 1

                needed_quiet = max(settle_polls, 12) if (expected_min > 0 and cur_count < expected_min) else settle_polls
                if pending_downloads == 0 and quiet_polls >= needed_quiet:
                    break

        # Lắng nghe sự kiện download trên page và toàn bộ các tab con trong context
        ctx = getattr(page, "context", None) or self.context
        if ctx:
            for p in ctx.pages:
                try:
                    p.on("download", _save_dl)
                    attached_pages.append(p)
                except Exception:
                    pass
            try:
                ctx.on("page", _on_new_page)
            except Exception:
                pass
        else:
            page.on("download", _save_dl)
            attached_pages.append(page)

        try:
            # 1. Thử click trực tiếp vào nút tải file trên bảng nếu tìm thấy
            triggered = False
            try:
                for target in [page] + list(getattr(page, "frames", []) or []):
                    try:
                        loc = target.locator(f"a.btnDownloadAllFileVBTraCuu[href*='{docid}'], [href*='allFileDownload({docid})'], [onclick*='{docid}']").first
                        if loc.is_visible(timeout=500):
                            loc.click()
                            triggered = True
                            break
                    except Exception:
                        continue
            except Exception:
                pass

            # 2. Nếu chưa trigger được, gọi hàm JavaScript allFileDownload(docid)
            if not triggered:
                for target in [page] + list(getattr(page, "frames", []) or []):
                    try:
                        has_fn = target.evaluate("typeof window.allFileDownload === 'function'")
                        if has_fn:
                            target.evaluate(f'allFileDownload("{docid}")')
                            triggered = True
                            break
                    except Exception:
                        continue

            if not triggered:
                try:
                    has_root_fn = page.evaluate('typeof allFileDownload === "function"')
                    if has_root_fn:
                        page.evaluate(f'allFileDownload("{docid}");')
                        triggered = True
                except Exception:
                    pass

            if triggered:
                _wait_for_downloads(initial_timeout=15.0, settle_polls=6, max_total_timeout=180.0)

            # 3. Fallback: Nếu vẫn chưa có file, thử lấy danh sách file qua getFileAttachLst và gọi filedownload()
            final_files = _list_completed_files()
            if not final_files and not downloaded:
                try:
                    all_targets = [page] + list(getattr(page, "frames", []) or [])
                    neo_target = page
                    for target in all_targets:
                        try:
                            if target.evaluate("typeof NEORemoting !== 'undefined'"):
                                neo_target = target
                                break
                        except Exception:
                            continue

                    files_json = neo_target.evaluate("""(docid) => {
                        return new Promise((resolve) => {
                            try {
                                if (typeof NEORemoting !== 'undefined') {
                                    const safeId = String(docid).replace(/["'\\\\]/g, '');
                                    NEORemoting.getRSet('qlvb.van_ban_den.getFileAttachLst("' + safeId + '",0)', function(data) {
                                        resolve(data);
                                    });
                                } else {
                                    resolve(null);
                                }
                            } catch(e) {
                                resolve(null);
                            }
                        });
                    }""", str(docid))

                    if files_json and files_json != "[]":
                        import json
                        if isinstance(files_json, str):
                            try:
                                attach_list = json.loads(files_json)
                            except Exception:
                                attach_list = []
                        else:
                            attach_list = files_json

                        if isinstance(attach_list, list):
                            dict_items = [it for it in attach_list if isinstance(it, dict)]
                            selected_items = [
                                it for it in dict_items
                                if str(it.get("is_phieu_trinh", "0")).strip() in ("0", "", "None")
                            ]
                            if not selected_items:
                                selected_items = [it for it in dict_items if it.get("hdd_file") or it.get("file_id")]

                            fd_target = neo_target
                            for target in all_targets:
                                try:
                                    if target.evaluate("typeof filedownload === 'function'"):
                                        fd_target = target
                                        break
                                except Exception:
                                    continue

                            expected_count = 0
                            for item in selected_items:
                                hdd = str(item.get("hdd_file", "") or "")
                                nm = str(item.get("name", "") or "")
                                fid = str(item.get("file_id", "") or "")
                                fd_target.evaluate(
                                    "([hdd, nm, fid]) => { if (typeof filedownload === 'function') filedownload(hdd, nm, 'vb', fid); }",
                                    [hdd, nm, fid]
                                )
                                expected_count += 1
                                try:
                                    page.wait_for_timeout(600)
                                except Exception:
                                    time.sleep(0.6)

                            if expected_count > 0:
                                _wait_for_downloads(
                                    initial_timeout=20.0,
                                    settle_polls=8,
                                    max_total_timeout=180.0,
                                    expected_min=expected_count
                                )
                except Exception as fb_err:
                    download_errors.append(f"fallback: {fb_err}")
                    self._log(f"        [!] Lỗi fallback getFileAttachLst: {fb_err}")
        finally:
            active = False
            if ctx:
                try:
                    ctx.remove_listener("page", _on_new_page)
                except Exception:
                    pass
            for p in attached_pages:
                try:
                    p.remove_listener("download", _save_dl)
                except Exception:
                    pass
            for p in new_popup_pages:
                if p is not page:
                    try:
                        if not getattr(p, "is_closed", lambda: False)():
                            p.close()
                    except Exception:
                        pass

        if download_errors:
            self.last_error = "; ".join(download_errors[:3])

        final_files = _list_completed_files()
        return final_files or downloaded

    def download_document_files(self, docid: str, dest_folder: str, page) -> List[str]:
        """
        Thực hiện tải theo cơ chế đa tầng:
        1. Gọi hàm allFileDownload(docid) trực tiếp của hệ thống qua phiên trình duyệt.
        2. Thử tải file nén ZIP trực tiếp qua download_all.jsp.
        3. Quét tải từng file đơn lẻ từ giao diện chi tiết.
        """
        # Tầng 1: Tải trực tiếp qua trình duyệt bằng API chuẩn của hệ thống
        if page and docid:
            browser_files = self.download_via_browser(docid=docid, dest_folder=dest_folder, page=page)
            if browser_files:
                return browser_files

        # Tầng 2: Thử tải ZIP trực tiếp
        page_url = page.url if page else ""
        extracted = self.download_zip_direct(docid=docid, dest_folder=dest_folder, page_url=page_url)
        if extracted and len(extracted) > 0:
            return extracted

        # Tầng 3: Quét tải file đơn lẻ
        if page:
            fallback_files = self.download_fallback_individual_files(page=page, dest_folder=dest_folder)
            if fallback_files:
                return fallback_files

        return []

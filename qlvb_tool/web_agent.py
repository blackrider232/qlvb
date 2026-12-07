import os
import sys
import json
import time
import base64
import shutil
import queue
import threading
import traceback
import webbrowser
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from typing import Dict, Any, List, Optional
import yaml

# Đảm bảo console Windows in tiếng Việt UTF-8 không lỗi
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = APP_DIR

ROOT_DIR = os.path.dirname(APP_DIR) if os.path.basename(APP_DIR).lower() == "qlvb_tool" else APP_DIR

for p in [BUNDLE_DIR, APP_DIR, ROOT_DIR]:
    if p not in sys.path:
        sys.path.insert(0, p)

from core.projects import load_projects_from_excel, create_sample_projects_excel, Project
from core.db import Database
from core.naming import NameFormatter
from core.summarizer import DocumentSummarizer
from core.downloader import Downloader
from core.browser import BrowserController
from core.search import SearchEngine, resolve_agency_for_search
from core.orchestrator import QLVBOrchestrator, cleanup_stale_temp_files
from core.crosscheck import cross_check_documents
from core.platform_utils import (
    open_path_in_os,
    get_app_data_dir,
    get_default_downloads_dir,
    get_ui_font_family,
    is_macos,
)

UI_FONT = get_ui_font_family()


DEFAULT_WEB_APP_URL = "https://blackrider232.github.io/qlvb/"


def _set_windows_app_id(app_id: str = "SCE.HaNoi.QLVB.WebAgent.2"):
    """Đặt AppUserModelID riêng trên Windows để Taskbar gom nhóm và hiện đúng icon SCE."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def apply_window_icon(win, ico_path: str = "", png_path: str = ""):
    """Áp dụng icon SCE đa độ phân giải cho cửa sổ Agent và thanh Taskbar/Dock."""
    has_ico = bool(ico_path and os.path.exists(ico_path))
    if has_ico and sys.platform.startswith("win"):
        try:
            win.iconbitmap(default=ico_path)
        except Exception:
            try:
                win.iconbitmap(ico_path)
            except Exception:
                pass

        def _apply_win32_icons():
            try:
                import ctypes
                from ctypes import wintypes
                if not win.winfo_exists():
                    return
                user32 = ctypes.windll.user32
                IMAGE_ICON = 1
                LR_LOADFROMFILE = 0x0010
                WM_SETICON = 0x0080
                ICON_SMALL = 0
                ICON_BIG = 1
                SM_CXICON = 11
                SM_CYICON = 12
                SM_CXSMICON = 49
                SM_CYSMICON = 50

                user32.LoadImageW.argtypes = [
                    wintypes.HINSTANCE,
                    wintypes.LPCWSTR,
                    wintypes.UINT,
                    ctypes.c_int,
                    ctypes.c_int,
                    wintypes.UINT,
                ]
                user32.LoadImageW.restype = wintypes.HANDLE
                user32.SendMessageW.argtypes = [
                    wintypes.HWND,
                    wintypes.UINT,
                    wintypes.WPARAM,
                    wintypes.LPARAM,
                ]
                user32.SendMessageW.restype = ctypes.c_ssize_t

                sm_w = user32.GetSystemMetrics(SM_CXSMICON) or 16
                sm_h = user32.GetSystemMetrics(SM_CYSMICON) or 16
                big_w = max(48, user32.GetSystemMetrics(SM_CXICON) or 48)
                big_h = max(48, user32.GetSystemMetrics(SM_CYICON) or 48)

                hicon_small = user32.LoadImageW(None, ico_path, IMAGE_ICON, sm_w, sm_h, LR_LOADFROMFILE)
                hicon_big = user32.LoadImageW(None, ico_path, IMAGE_ICON, big_w, big_h, LR_LOADFROMFILE)
                win._win_hicons = (hicon_small, hicon_big)

                hwnd_inner = win.winfo_id()
                hwnd_outer = user32.GetParent(hwnd_inner)
                for hwnd in (hwnd_outer, hwnd_inner):
                    if hwnd:
                        if hicon_small:
                            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
                        if hicon_big:
                            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
            except Exception:
                pass

        try:
            win.update_idletasks()
        except Exception:
            pass
        _apply_win32_icons()
        try:
            win.after(150, _apply_win32_icons)
        except Exception:
            pass
        return

    if png_path and os.path.exists(png_path):
        try:
            import tkinter as tk
            photo = tk.PhotoImage(file=png_path)
            win._photo_icon = photo
            win.iconphoto(True, photo)
        except Exception:
            pass


class NativeDialogHelper:
    """Chạy hộp thoại chọn thư mục / chọn file Windows an toàn trên luồng giao diện hoặc luồng riêng."""

    def __init__(self):
        self._q = queue.Queue()
        self._bound_root = None
        self._thread = None

    def bind_root(self, root):
        """Gắn với cửa sổ Tkinter chính trên main thread để mở hộp thoại không xung đột Tcl/Tk."""
        self._bound_root = root
        self._schedule_poll()

    def _schedule_poll(self):
        if not self._bound_root:
            return
        try:
            while not self._q.empty():
                task = self._q.get_nowait()
                if task:
                    self._execute_dialog_task(task, parent_root=self._bound_root)
        except Exception:
            pass
        try:
            self._bound_root.after(120, self._schedule_poll)
        except Exception:
            pass

    def _ensure_bg_thread(self):
        if self._bound_root is None and self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def _execute_dialog_task(self, task, parent_root=None):
        import tkinter as tk
        from tkinter import filedialog
        kind, kwargs, reply_q = task
        top = None
        try:
            top = tk.Toplevel(parent_root) if parent_root else tk.Tk()
            top.withdraw()
            top.attributes("-topmost", True)
            top.update()
            if kind == "folder":
                res = filedialog.askdirectory(parent=top, **kwargs)
            elif kind == "openfile":
                res = filedialog.askopenfilename(parent=top, **kwargs)
            else:
                res = ""
            reply_q.put(res or "")
        except Exception:
            reply_q.put("")
        finally:
            if top is not None:
                try:
                    top.destroy()
                except Exception:
                    pass

    def _loop(self):
        import tkinter as tk
        root = None
        while True:
            task = self._q.get()
            if task is None:
                break
            if root is None:
                try:
                    root = tk.Tk()
                    root.withdraw()
                except Exception:
                    root = None
            self._execute_dialog_task(task, parent_root=root)

    def choose_folder(self, initialdir: str = "") -> str:
        self._ensure_bg_thread()
        reply_q = queue.Queue()
        kw = {"title": "Chọn thư mục lưu văn bản QLVB trên máy tính"}
        if initialdir and os.path.isdir(initialdir):
            kw["initialdir"] = initialdir
        self._q.put(("folder", kw, reply_q))
        return reply_q.get(timeout=300)

    def choose_excel(self, initialdir: str = "") -> str:
        self._ensure_bg_thread()
        reply_q = queue.Queue()
        kw = {
            "title": "Chọn file Excel danh mục dự án",
            "filetypes": [("Excel Files", "*.xlsx *.xls"), ("All Files", "*.*")]
        }
        if initialdir and os.path.isdir(initialdir):
            kw["initialdir"] = initialdir
        self._q.put(("openfile", kw, reply_q))
        return reply_q.get(timeout=300)


class QLVBWebAgentState:
    """Quản lý toàn bộ trạng thái Backend Local Agent cho QLVB Web App."""

    def __init__(self):
        self.app_dir = APP_DIR
        self.root_dir = ROOT_DIR
        self.bundle_dir = BUNDLE_DIR
        self.data_dir = get_app_data_dir("QLVB_SCE_WebAgent", self.app_dir)
        self.config_dir = os.path.join(self.data_dir, "config")
        self.bundle_config_dir = os.path.join(BUNDLE_DIR, "config")
        os.makedirs(self.config_dir, exist_ok=True)
        self._ensure_config_files()

        self.settings_file = os.path.join(self.config_dir, "settings.yaml")
        self.settings = self._load_settings()

        configured_out = (self.settings.get("output", {}).get("base_dir") or "").strip()
        if not configured_out or ("\\Users\\Hoang\\" in configured_out and not os.path.exists("C:\\Users\\Hoang")):
            default_out = get_default_downloads_dir(os.path.join(self.root_dir, "downloads"))
        else:
            default_out = configured_out

        self.settings.setdefault("output", {})["base_dir"] = default_out
        try:
            os.makedirs(default_out, exist_ok=True)
        except Exception:
            default_out = os.path.join(os.path.expanduser("~"), "Downloads", "QLVB_Downloads")
            os.makedirs(default_out, exist_ok=True)
            self.settings["output"]["base_dir"] = default_out

        ai_cfg = self.settings.setdefault("ai", {})
        if (ai_cfg.get("api_key") or "").strip().startswith("AQ.Ab8RN6"):
            ai_cfg["api_key"] = ""
            self.save_settings()
        if not (ai_cfg.get("model") or "").strip():
            ai_cfg["model"] = "gemini-3.8-flash"
        if not (ai_cfg.get("mode") or "").strip():
            ai_cfg["mode"] = "full"
        ai_cfg["enabled"] = True

        excel_base_dir = self.data_dir if (is_macos() and getattr(sys, "frozen", False)) else self.root_dir
        default_excel = os.path.join(excel_base_dir, "danh_sach_du_an_mau.xlsx")
        if not os.path.exists(default_excel):
            for alt in [
                os.path.join(self.app_dir, "danh_sach_du_an_mau.xlsx"),
                os.path.join(self.bundle_dir, "danh_sach_du_an_mau.xlsx")
            ]:
                if os.path.exists(alt):
                    try:
                        shutil.copy2(alt, default_excel)
                    except Exception:
                        default_excel = alt
                    break
            else:
                try:
                    create_sample_projects_excel(default_excel)
                except Exception:
                    pass
        self.excel_path = default_excel

        self.projects: List[Project] = []
        self.browser_ctrl: Optional[BrowserController] = None
        self._browser_launching: bool = False
        self._browser_action_lock = threading.Lock()
        self.orchestrator: Optional[QLVBOrchestrator] = None
        self.worker_thread: Optional[threading.Thread] = None
        self.is_running: bool = False

        self.status_text: str = "Sẵn sàng thực hiện thao tác."
        self.status_state: str = "ready"  # ready | processing | done | warning | error | stopped
        self.progress_cur: int = 0
        self.progress_total: int = 100

        self.single_step: Any = 1
        self.single_count: int = 0
        self.single_crosscheck: Optional[Dict[str, Any]] = None
        self.single_criteria: Optional[Dict[str, str]] = None
        self._single_check_seq: int = 0
        self.batch_step: Any = 2 if os.path.exists(self.excel_path) else 1
        self.batch_count: int = 0

        self.ai_badge_state: str = "unconfigured"
        self.ai_badge_text: str = "⚪ AI: Chưa kết nối"

        self._log_lock = threading.Lock()
        self._log_seq: int = 0
        self.logs: List[Dict[str, Any]] = []

        self.dialog_helper = NativeDialogHelper()

        self.log("Khởi động QLVB Local Agent thành công. Dữ liệu được lưu trữ trực tiếp trên máy tính này.", "success")
        self.check_ai_connection_async()
        threading.Thread(
            target=lambda: cleanup_stale_temp_files(self.settings.get("output", {}).get("base_dir")),
            daemon=True
        ).start()

    def _ensure_config_files(self):
        for filename in ["co_quan_viet_tat.yaml", "loai_van_ban.yaml", "settings.yaml"]:
            dest = os.path.join(self.config_dir, filename)
            src = os.path.join(self.bundle_config_dir, filename)
            if not os.path.exists(dest) and os.path.exists(src):
                try:
                    shutil.copy2(src, dest)
                except Exception:
                    pass

    def _load_settings(self) -> dict:
        for path in [self.settings_file, os.path.join(self.bundle_config_dir, "settings.yaml")]:
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        return yaml.safe_load(f) or {}
                except Exception:
                    pass
        return {
            "browser": {"channel": "chrome", "headless": False},
            "output": {"base_dir": os.path.join(self.root_dir, "downloads")},
            "ai": {
                "enabled": True,
                "mode": "full",
                "model": "gemini-3.8-flash",
                "api_key": ""
            },
            "download": {"require_doc_date": True}
        }

    def save_settings(self):
        try:
            os.makedirs(self.config_dir, exist_ok=True)
            with open(self.settings_file, "w", encoding="utf-8") as f:
                yaml.safe_dump(self.settings, f, allow_unicode=True, sort_keys=False)
        except Exception as e:
            self.log(f"[!] Lỗi lưu file cấu hình: {e}", "error")

    def log(self, text: str, tag: str = "info"):
        clean = str(text).strip("\n")
        if not clean:
            return
        if tag == "info":
            low = clean.lower()
            if "[lỗi" in low or "[!]" in low or "error" in low:
                tag = "error"
            elif "[cảnh báo" in low or ">>>" in low:
                tag = "warning"
            elif "[ok]" in low or "[hoàn tất]" in low or "[thành công]" in low or "[+]" in low:
                tag = "success"
            elif "===" in low:
                tag = "header"

        ts = time.strftime("%H:%M:%S")
        with self._log_lock:
            self._log_seq += 1
            self.logs.append({
                "id": self._log_seq,
                "ts": ts,
                "msg": clean,
                "tag": tag
            })
            if len(self.logs) > 2000:
                self.logs = self.logs[-1500:]

        try:
            log_base_dir = self.data_dir if (is_macos() and getattr(sys, "frozen", False)) else self.root_dir
            log_file = os.path.join(log_base_dir, "qlvb_debug.log")
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(f"[{ts}] {clean}\n")
        except Exception:
            pass

    def set_status(self, text: str, state: str = "ready"):
        self.status_text = text
        self.status_state = state

    def _safe_is_logged_in(self) -> bool:
        if not self.browser_ctrl or not self.browser_ctrl.is_alive():
            return False
        try:
            return bool(self.browser_ctrl.is_logged_in())
        except Exception:
            return False

    def _ensure_browser_started(
        self,
        target_url: str = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi",
        start_hidden: bool = True
    ):
        if not self.browser_ctrl:
            ch = self.settings.get("browser", {}).get("channel", "chrome")
            self.browser_ctrl = BrowserController(channel=ch)
        if not self.browser_ctrl.is_alive():
            self.browser_ctrl.start(target_url=target_url, start_hidden=start_hidden)

    def get_browser_info(self) -> Dict[str, Any]:
        started = bool(
            self.browser_ctrl
            and self.browser_ctrl.context
            and not getattr(self.browser_ctrl, "_context_closed", False)
        )
        is_hidden = bool(getattr(self.browser_ctrl, "is_hidden", False)) if started else False
        if not started and not self.is_running and not self._browser_launching and self.single_step in [2, 3]:
            self.single_step = 1
        logged_in = bool(started and self.single_step in [2, "2_checking", 3, "3_downloading", "3_done"])
        return {
            "started": started,
            "logged_in": logged_in,
            "is_hidden": is_hidden
        }

    def check_ai_connection_async(self, api_key: str = "", model: str = ""):
        ai_cfg = self.settings.get("ai", {})
        key = api_key or ai_cfg.get("api_key", "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
        m = model or ai_cfg.get("model", "gemini-3.8-flash")
        mode = ai_cfg.get("mode", "full")

        if mode == "off":
            self.ai_badge_state = "disabled"
            self.ai_badge_text = "⚪ AI: Đang tắt"
            return

        if not key:
            self.ai_badge_state = "unconfigured"
            self.ai_badge_text = "⚪ AI: Chưa kết nối"
            return

        self.ai_badge_state = "connecting"
        self.ai_badge_text = "⏳ AI: Đang kết nối"

        def _ping():
            import requests
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
                resp = requests.get(url, timeout=6)
                if resp.status_code == 200:
                    self.ai_badge_state = "connected"
                    self.ai_badge_text = "🤖 AI: Đã kết nối"
                else:
                    self.ai_badge_state = "error"
                    self.ai_badge_text = "🔴 AI: Lỗi kết nối"
            except Exception:
                self.ai_badge_state = "error"
                self.ai_badge_text = "🔴 AI: Lỗi kết nối"

        threading.Thread(target=_ping, daemon=True).start()

    def serialize_projects(self) -> List[Dict[str, Any]]:
        return [
            {
                "project_id": p.project_id,
                "name": p.name,
                "keywords": p.keywords,
                "from_date": p.from_date or "",
                "to_date": p.to_date or "",
                "active": bool(p.active)
            }
            for p in self.projects
        ]

    def get_status_snapshot(self, since_log_id: int = 0) -> Dict[str, Any]:
        with self._log_lock:
            new_logs = [item for item in self.logs if item["id"] > since_log_id]
            total_logs = len(self.logs)

        ai_cfg = self.settings.get("ai", {})
        return {
            "ok": True,
            "agent_online": True,
            "version": "2.3.1-web",
            "browser": self.get_browser_info(),
            "ai_badge": {
                "state": self.ai_badge_state,
                "text": self.ai_badge_text,
                "model": ai_cfg.get("model", "gemini-3.8-flash")
            },
            "state": {
                "status_text": self.status_text,
                "status_state": self.status_state,
                "progress_cur": self.progress_cur,
                "progress_total": self.progress_total,
                "single_step": self.single_step,
                "single_count": self.single_count,
                "single_crosscheck": self.single_crosscheck,
                "single_criteria": self.single_criteria,
                "batch_step": self.batch_step,
                "batch_count": len(self.projects),
                "is_running": self.is_running,
                "total_logs": total_logs
            },
            "settings": {
                "base_dir": self.settings.get("output", {}).get("base_dir", ""),
                "excel_path": self.excel_path,
                "api_key": ai_cfg.get("api_key", ""),
                "model": ai_cfg.get("model", "gemini-3.8-flash"),
                "mode": ai_cfg.get("mode", "full")
            },
            "logs": new_logs
        }

    # -------------------------------------------------------------------------
    # CÁC HÀNH ĐỘNG NGHIỆP VỤ
    # -------------------------------------------------------------------------
    def open_or_toggle_browser(self):
        if getattr(self, "_browser_launching", False):
            self.log("[!] Trình duyệt đang khởi động, vui lòng chờ...", "warning")
            return

        target_url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"

        def _on_login_ok():
            self.single_step = 2
            self.log("[OK] ĐĂNG NHẬP THÀNH CÔNG! Trình duyệt đã tự động ẩn vào chạy ngầm.", "success")
            self.set_status("🟢 Đã đăng nhập QLVB thành công (Trình duyệt chạy ngầm)", "done")

        def _on_login_closed():
            self.single_step = 1
            self.log("[!] Cửa sổ đăng nhập Chrome đã bị đóng trước khi hoàn tất. Bấm lại Bước 1 để mở lại.", "warning")
            self.set_status("Đã đóng cửa sổ đăng nhập — Bấm Bước 1 để mở lại", "ready")

        if not self.browser_ctrl or not self.browser_ctrl.is_alive():
            self._browser_launching = True
            self.set_status("Đang mở Pop-up đăng nhập QLVB Hà Nội...", "processing")
            self.log("[+] Đang mở cửa sổ Pop-up đăng nhập: https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi ...", "info")
            self.log("💡 Sau khi bạn đăng nhập thành công, cửa sổ sẽ tự động ẩn vào chạy ngầm an toàn.", "info")

            def _init_and_watch():
                try:
                    with self._browser_action_lock:
                        self._ensure_browser_started(target_url=target_url, start_hidden=True)

                        if self.browser_ctrl.is_logged_in():
                            self.browser_ctrl.hide_browser()
                            self.single_step = 2
                            self.log("[OK] Đã nhận diện phiên đăng nhập từ trước! Trình duyệt đã chuyển sang chạy ngầm.", "success")
                            self.set_status("🟢 Đã đăng nhập QLVB (Trình duyệt chạy ngầm)", "done")
                        else:
                            self.set_status("🟡 Vui lòng đăng nhập trên cửa sổ Pop-up...", "processing")
                            self.log(">>> Vui lòng đăng nhập tài khoản QLVB trên cửa sổ Pop-up vừa hiện lên...", "warning")
                            self.browser_ctrl.start_login_watcher(on_success=_on_login_ok, on_closed=_on_login_closed)
                except Exception as e:
                    self.log(f"[!] Lỗi mở trình duyệt: {e}", "error")
                    self.set_status(f"Lỗi mở trình duyệt: {e}", "error")
                finally:
                    self._browser_launching = False

            threading.Thread(target=_init_and_watch, daemon=True).start()
        else:
            def _toggle():
                if not self._browser_action_lock.acquire(blocking=False):
                    return
                try:
                    if not self.browser_ctrl.is_alive():
                        self.set_status("Đang mở lại Pop-up đăng nhập QLVB...", "processing")
                        self._ensure_browser_started(target_url=target_url, start_hidden=True)

                    if not self.browser_ctrl.is_logged_in():
                        self.set_status("🟡 Vui lòng đăng nhập trên cửa sổ Pop-up...", "processing")
                        self.log(">>> Đang mở lại cửa sổ Pop-up để bạn đăng nhập...", "warning")
                        self.browser_ctrl.start_login_watcher(on_success=_on_login_ok, on_closed=_on_login_closed)
                    else:
                        is_now_hidden = self.browser_ctrl.toggle_browser()
                        if is_now_hidden:
                            self.log("[+] Đã ẩn cửa sổ trình duyệt vào chạy ngầm.", "info")
                            self.set_status("🔒 Trình duyệt đã ẩn vào chạy ngầm", "done")
                        else:
                            self.log("[+] Đã hiện cửa sổ trình duyệt Pop-up.", "info")
                            self.set_status("👁️ Trình duyệt đang hiển thị", "done")
                        if self.single_step == 1:
                            self.single_step = 2
                except Exception as e:
                    if "closed" in str(e).lower():
                        try:
                            self.browser_ctrl._reset_dead_context()
                            self.set_status("Đang mở lại Pop-up đăng nhập QLVB...", "processing")
                            self._ensure_browser_started(target_url=target_url, start_hidden=True)
                            if self.browser_ctrl.is_logged_in():
                                self.browser_ctrl.hide_browser()
                                _on_login_ok()
                            else:
                                self.browser_ctrl.start_login_watcher(on_success=_on_login_ok, on_closed=_on_login_closed)
                            return
                        except Exception as inner_e:
                            e = inner_e
                    self.log(f"[!] Lỗi thao tác trình duyệt: {e}", "error")
                    self.set_status(f"Lỗi thao tác trình duyệt: {e}", "error")
                finally:
                    self._browser_action_lock.release()

            threading.Thread(target=_toggle, daemon=True).start()

    def check_single_count(self, kw: str, so_kh: str, agency: str, from_d: str, to_d: str, out_dir: str = ""):
        resolved_agency = resolve_agency_for_search(agency)
        target_out_dir = (out_dir or "").strip() or self.settings.get("output", {}).get("base_dir", "")
        if target_out_dir:
            target_out_dir = os.path.normpath(target_out_dir)
            self.settings.setdefault("output", {})["base_dir"] = target_out_dir
            self.save_settings()
        require_doc_date = self.settings.get("download", {}).get("require_doc_date", True)

        req_criteria = {
            "keyword": (kw or "").strip(),
            "number": (so_kh or "").strip(),
            "agency": (agency or "").strip(),
            "from_date": (from_d or "").strip(),
            "to_date": (to_d or "").strip()
        }
        self._single_check_seq += 1
        req_seq = self._single_check_seq

        self.set_status("Đang kiểm tra và đối chiếu với thư mục tải...", "processing")
        self.single_step = "2_checking"
        self.single_count = 0
        self.single_crosscheck = None
        self.single_criteria = req_criteria
        criteria_msg = []
        if kw: criteria_msg.append(f"Trích yếu='{kw}'")
        if so_kh: criteria_msg.append(f"Số='{so_kh}'")
        if resolved_agency: criteria_msg.append(f"Cơ quan='{resolved_agency}'")
        if from_d or to_d: criteria_msg.append(f"Thời gian='{from_d} -> {to_d}'")
        criteria_summary = ", ".join(criteria_msg)
        self.log(f"[+] Đang tra cứu & đối chiếu: {criteria_summary} | Thư mục='{target_out_dir}'...", "info")

        def _check_bg():
            try:
                self._ensure_browser_started(start_hidden=True)
                if not self.browser_ctrl.is_logged_in():
                    self.log(">>> Vui lòng đăng nhập trên cửa sổ Pop-up QLVB...", "warning")
                    self.set_status("Chờ đăng nhập trên Pop-up...", "processing")
                    logged_in = self.browser_ctrl.wait_for_login(timeout=180)
                    if not logged_in:
                        self.log("[!] Chưa đăng nhập hoặc quá thời gian chờ.", "error")
                        self.set_status("Chưa đăng nhập QLVB", "error")
                        if req_seq == self._single_check_seq:
                            self.single_step = 1
                        return
                    self.log("[OK] Đã đăng nhập QLVB! Trình duyệt đã tự động ẩn vào chạy ngầm.", "success")
                else:
                    self.browser_ctrl.hide_browser()

                self.log("[+] Đang lấy danh sách văn bản trên QLVB và đối chiếu với thư mục...", "info")
                in_tra_cuu, cnt, rows, truncated = self.browser_ctrl.check_tra_cuu_and_collect_rows(
                    kw=kw, so_kh=so_kh, co_quan=resolved_agency, from_d=from_d, to_d=to_d
                )
                if req_seq != self._single_check_seq:
                    return
                if not in_tra_cuu:
                    self.log("[!] CẢNH BÁO: Chưa tìm thấy form tra cứu văn bản. Đang mở lại Pop-up để kiểm tra.", "warning")
                    self.browser_ctrl.show_browser(as_popup=True)
                    self.single_step = 2
                    self.set_status("Chưa vào được trang Tra cứu văn bản trên web.", "warning")
                    return

                report = cross_check_documents(
                    rows=rows,
                    out_dir=target_out_dir,
                    require_doc_date=require_doc_date,
                    total_reported=cnt,
                    truncated=truncated
                )
                report["checked_at"] = time.strftime("%H:%M:%S")
                report["criteria"] = req_criteria
                report["criteria_summary"] = criteria_summary
                self.single_crosscheck = report
                self.single_count = report["total_reported"]
                self.single_step = 3

                existing_cnt = report["existing_count"]
                new_cnt = report["new_count"]
                draft_cnt = report["skipped_draft_count"]
                self.log(
                    f"[OK] Đối chiếu xong ({cnt} VB trên QLVB): {existing_cnt} đã có (không tải lại), "
                    f"{new_cnt} mới chưa có" + (f", {draft_cnt} dự thảo bỏ qua" if draft_cnt else "") + ".",
                    "success"
                )
                for item in report["existing"]:
                    self.log(
                        f"    [Đã có] {item.get('so_ky_hieu') or '(Chưa rõ số)'} ({item.get('ngay')}) -> {item.get('matched_name')}",
                        "info"
                    )
                for item in report["new"]:
                    self.log(
                        f"    [Mới]   {item.get('so_ky_hieu') or '(Chưa rõ số)'} ({item.get('ngay')}) - {item.get('trich_yeu', '')[:65]}",
                        "warning"
                    )
                self.set_status(
                    f"Đối chiếu xong: {new_cnt} văn bản mới chưa có | {existing_cnt} đã có trong thư mục.",
                    "done"
                )
            except Exception as e:
                if req_seq != self._single_check_seq:
                    return
                self.log(f"[!] Lỗi khi đối chiếu văn bản: {e}", "error")
                self.set_status(f"Lỗi đối chiếu văn bản: {e}", "error")
                self.single_step = 2

        threading.Thread(target=_check_bg, daemon=True).start()

    def start_single_download(self, kw: str, so_kh: str, agency: str, from_d: str, to_d: str, out_dir: str, naming_fmt: str, use_ai: bool):
        if self.is_running:
            return False, "Hệ thống đang chạy một tiến trình khác. Vui lòng đợi hoặc bấm Dừng."

        out_dir = out_dir.strip() or self.settings.get("output", {}).get("base_dir", "")
        os.makedirs(out_dir, exist_ok=True)
        self.settings.setdefault("output", {})["base_dir"] = out_dir
        self.save_settings()

        req_criteria = {
            "keyword": (kw or "").strip(),
            "number": (so_kh or "").strip(),
            "agency": (agency or "").strip(),
            "from_date": (from_d or "").strip(),
            "to_date": (to_d or "").strip()
        }
        if self.single_criteria != req_criteria:
            self.single_crosscheck = None
            self.single_criteria = req_criteria

        self.is_running = True
        self.single_step = "3_downloading"
        self.progress_cur = 0
        self.progress_total = 100

        def _worker():
            db = None
            try:
                self.set_status("Đang chuẩn bị phiên làm việc...", "processing")
                self._ensure_browser_started(start_hidden=True)

                db_path = os.path.join(out_dir, "index.db")
                db = Database(db_path)
                formatter = NameFormatter(config_dir=self.config_dir)

                ai_cfg = self.settings.get("ai", {})
                api_key = ai_cfg.get("api_key") or os.environ.get("GEMINI_API_KEY", "")
                if use_ai:
                    summarizer = DocumentSummarizer(
                        api_key=api_key,
                        model=ai_cfg.get("model", "gemini-3.8-flash"),
                        mode=ai_cfg.get("mode", "full")
                    )
                else:
                    summarizer = DocumentSummarizer(mode="off")

                if not self.browser_ctrl.is_logged_in():
                    self.log(">>> Vui lòng đăng nhập trên cửa sổ Pop-up QLVB...", "warning")
                    self.set_status("Chờ đăng nhập trên Pop-up...", "processing")
                    logged_in = self.browser_ctrl.wait_for_login(timeout=300)
                    if not logged_in:
                        self.log("[!] Quá thời gian chờ đăng nhập.", "error")
                        self.set_status("Chưa đăng nhập QLVB", "error")
                        self.single_step = 1
                        return
                    self.log("[OK] Đã nhận diện phiên đăng nhập thành công! Trình duyệt chuyển sang chạy ngầm.", "success")
                else:
                    self.browser_ctrl.hide_browser()

                resolved_agency = resolve_agency_for_search(agency)

                def _progress_cb(cur, total, msg):
                    self.progress_cur = cur
                    self.progress_total = max(1, total)
                    st = "processing" if "đang" in msg.lower() else "done"
                    self.set_status(msg, st)

                def _session_timeout_cb():
                    self.log("[!] CẢNH BÁO: Phiên đăng nhập đã hết hạn! Đang mở Pop-up đăng nhập lại...", "warning")
                    self.set_status("⚠️ Phiên hết hạn. Vui lòng đăng nhập lại trên Pop-up...", "warning")
                    self.browser_ctrl.show_browser(as_popup=True)
                    ok = self.browser_ctrl.wait_for_login(timeout=300)
                    if ok:
                        self.log("[+] Đã đăng nhập lại thành công! Trình duyệt tiếp tục chạy ngầm.", "success")
                        self.set_status("🟢 Đã kết nối lại phiên làm việc", "processing")
                    return ok

                def _execute_single():
                    page = self.browser_ctrl._get_current_page_impl()
                    search_engine = SearchEngine(page=page)
                    search_engine.navigate_to_tra_cuu()
                    downloader = Downloader(context=self.browser_ctrl.context)
                    worker_db = Database(db_path)

                    dl_cfg = self.settings.get("download", {})
                    require_doc_date = dl_cfg.get("require_doc_date", True)

                    self.orchestrator = QLVBOrchestrator(
                        db=worker_db,
                        search_engine=search_engine,
                        downloader=downloader,
                        summarizer=summarizer,
                        formatter=formatter,
                        base_dir=out_dir,
                        require_doc_date=require_doc_date,
                        naming_format=naming_fmt,
                        log_callback=self.log,
                        progress_callback=_progress_cb,
                        session_timeout_callback=_session_timeout_cb
                    )
                    try:
                        return self.orchestrator.run_single_search(
                            keyword=kw,
                            so_ky_hieu=so_kh,
                            co_quan=resolved_agency,
                            from_date=from_d,
                            to_date=to_d,
                            target_dir=out_dir,
                            naming_format=naming_fmt
                        )
                    finally:
                        worker_db.close()

                self.set_status("Đang tự động chuyển vào mục 'Tra cứu văn bản'...", "processing")
                res = self.browser_ctrl.run_task(_execute_single, timeout=7200)
                total_dl = res.get("total_downloaded", 0) if isinstance(res, dict) else 0
                if self.orchestrator and self.orchestrator.is_stopped:
                    self.set_status("⏹ Đã dừng tiến trình theo yêu cầu.", "stopped")
                    self.single_step = 3
                else:
                    self.progress_cur = 100
                    self.progress_total = 100
                    self.single_step = "3_done"
                    self.set_status(f"Đã tải xong toàn bộ {total_dl} văn bản mới về máy tính!", "done")
            except Exception as e:
                tb = traceback.format_exc()
                self.log(f"[LỖI XỬ LÝ] {e}\n{tb}", "error")
                self.set_status(f"Lỗi xử lý: {e}", "error")
                self.single_step = 3
            finally:
                if db:
                    db.close()
                self.is_running = False

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()
        return True, "Đã bắt đầu tải văn bản."

    def create_sample_excel(self) -> Dict[str, Any]:
        path = os.path.join(self.root_dir, "danh_sach_du_an_mau.xlsx")
        create_sample_projects_excel(path)
        self.excel_path = path
        self.projects = load_projects_from_excel(path)
        self.batch_step = 3 if len(self.projects) > 0 else 2
        self.batch_count = len(self.projects)
        self.log(f"[OK] Đã tạo và nạp file Excel mẫu tại: {path}", "success")
        self.set_status(f"Đã tạo và nạp {len(self.projects)} dự án mẫu.", "done")
        return {
            "ok": True,
            "excel_path": path,
            "projects": self.serialize_projects()
        }

    def load_projects_excel(self, excel_path: str = "", file_base64: str = "", filename: str = "") -> Dict[str, Any]:
        if file_base64 and filename:
            upload_dir = os.path.join(self.config_dir, "uploads")
            os.makedirs(upload_dir, exist_ok=True)
            safe_name = os.path.basename(filename)
            target_path = os.path.join(upload_dir, safe_name)
            raw_bytes = base64.b64decode(file_base64)
            with open(target_path, "wb") as f:
                f.write(raw_bytes)
            excel_path = target_path

        excel_path = excel_path.strip() or self.excel_path
        if not os.path.exists(excel_path):
            self.batch_step = 1
            return {"ok": False, "error": f"Không tìm thấy file Excel tại: {excel_path}"}

        self.batch_step = "2_loading"
        self.excel_path = excel_path
        self.projects = load_projects_from_excel(excel_path)
        self.batch_count = len(self.projects)
        self.batch_step = 3 if len(self.projects) > 0 else 2
        self.log(f"[OK] Đã nạp thành công {len(self.projects)} dự án từ {os.path.basename(excel_path)}.", "success")
        self.set_status(f"Đã nạp thành công {len(self.projects)} dự án từ Excel.", "done")
        return {
            "ok": True,
            "excel_path": excel_path,
            "projects": self.serialize_projects()
        }

    def start_batch_scan(self, out_dir: str):
        if self.is_running:
            return False, "Hệ thống đang chạy một tiến trình khác."
        if not self.projects:
            res = self.load_projects_excel(self.excel_path)
            if not res.get("ok") or not self.projects:
                return False, "Chưa có dự án nào trong danh sách."

        out_dir = out_dir.strip() or self.settings.get("output", {}).get("base_dir", "")
        os.makedirs(out_dir, exist_ok=True)
        self.settings.setdefault("output", {})["base_dir"] = out_dir
        self.save_settings()

        self.is_running = True
        self.batch_step = "3_scanning"
        self.progress_cur = 0
        self.progress_total = 100

        def _worker():
            db = None
            try:
                self.set_status("Đang khởi động trình duyệt quét dự án...", "processing")
                self._ensure_browser_started(start_hidden=True)

                db_path = os.path.join(out_dir, "index.db")
                db = Database(db_path)
                formatter = NameFormatter(config_dir=self.config_dir)

                ai_cfg = self.settings.get("ai", {})
                api_key = ai_cfg.get("api_key") or os.environ.get("GEMINI_API_KEY", "")
                summarizer = DocumentSummarizer(
                    api_key=api_key,
                    model=ai_cfg.get("model", "gemini-3.8-flash"),
                    mode=ai_cfg.get("mode", "full")
                )

                def _progress_cb(cur, total, msg):
                    self.progress_cur = cur
                    self.progress_total = max(1, total)
                    st = "processing" if "đang" in msg.lower() else "done"
                    self.set_status(msg, st)

                if not self.browser_ctrl.is_logged_in():
                    self.set_status("▶ Vui lòng ĐĂNG NHẬP trên Pop-up Chrome.", "processing")
                    self.log(">>> ĐÃ MỞ CỬA SỔ POP-UP. Vui lòng đăng nhập trên cửa sổ Chrome...", "warning")
                    logged_in = self.browser_ctrl.wait_for_login(timeout=300)
                    if not logged_in:
                        self.log("[!] Quá thời gian chờ đăng nhập.", "error")
                        self.set_status("Chưa đăng nhập QLVB", "error")
                        self.batch_step = 3
                        return
                    self.log("[OK] Đã nhận diện phiên đăng nhập thành công! Trình duyệt chuyển sang chạy ngầm.", "success")
                else:
                    self.browser_ctrl.hide_browser()

                def _session_timeout_cb():
                    self.log("[!] CẢNH BÁO: Phiên đăng nhập đã hết hạn! Đang mở Pop-up đăng nhập lại...", "warning")
                    self.set_status("⚠️ Phiên hết hạn. Vui lòng đăng nhập lại trên Pop-up...", "warning")
                    self.browser_ctrl.show_browser(as_popup=True)
                    ok = self.browser_ctrl.wait_for_login(timeout=300)
                    if ok:
                        self.log("[+] Đã đăng nhập lại thành công! Trình duyệt tiếp tục chạy ngầm.", "success")
                        self.set_status("🟢 Đã kết nối lại phiên làm việc", "processing")
                    return ok

                def _execute_batch():
                    page = self.browser_ctrl._get_current_page_impl()
                    search_engine = SearchEngine(page=page)
                    search_engine.navigate_to_tra_cuu()
                    downloader = Downloader(context=self.browser_ctrl.context)
                    worker_db = Database(db_path)

                    dl_cfg = self.settings.get("download", {})
                    require_doc_date = dl_cfg.get("require_doc_date", True)

                    self.orchestrator = QLVBOrchestrator(
                        db=worker_db,
                        search_engine=search_engine,
                        downloader=downloader,
                        summarizer=summarizer,
                        formatter=formatter,
                        base_dir=out_dir,
                        require_doc_date=require_doc_date,
                        log_callback=self.log,
                        progress_callback=_progress_cb,
                        session_timeout_callback=_session_timeout_cb
                    )
                    try:
                        return self.orchestrator.run_projects(projects=self.projects)
                    finally:
                        worker_db.close()

                self.set_status("Đang chuyển vào mục 'Tra cứu văn bản'...", "processing")
                self.browser_ctrl.run_task(_execute_batch, timeout=86400)
                if self.orchestrator and self.orchestrator.is_stopped:
                    self.set_status("⏹ Đã dừng quét dự án theo yêu cầu.", "stopped")
                    self.batch_step = 3
                else:
                    self.progress_cur = 100
                    self.progress_total = 100
                    self.batch_step = "3_done"
                    self.set_status("Đã xử lý xong toàn bộ danh sách dự án!", "done")
            except Exception as e:
                self.log(f"[LỖI XỬ LÝ HÀNG LOẠT] {e}", "error")
                self.set_status(f"Lỗi xử lý hàng loạt: {e}", "error")
                self.batch_step = 3
            finally:
                if db:
                    db.close()
                self.is_running = False

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()
        return True, "Đã bắt đầu quét dự án hàng loạt."

    def stop_current_task(self):
        if self.orchestrator:
            self.orchestrator.stop()
            self.log("[!] Đã gửi lệnh dừng tiến trình...", "warning")
            self.set_status("Đang dừng tiến trình...", "stopped")

    def query_history(self, out_dir: str = "", keyword: str = "", limit: int = 500) -> Dict[str, Any]:
        target_dir = (out_dir or "").strip() or self.settings.get("output", {}).get("base_dir", "")
        db_path = os.path.join(target_dir, "index.db")
        if not os.path.exists(db_path):
            return {"ok": True, "records": [], "db_exists": False, "base_dir": target_dir}

        db = Database(db_path)
        try:
            records = db.get_history_documents(keyword=keyword.strip(), limit=limit)
            for r in records:
                mp = r.get("main_file_path") or ""
                r["main_file_name"] = os.path.basename(mp) if mp else ""
            return {"ok": True, "records": records, "db_exists": True, "base_dir": target_dir}
        finally:
            db.close()

    def test_gemini_api(self, key: str, model: str) -> Dict[str, Any]:
        import requests
        ai_cfg = self.settings.get("ai", {})
        key = (key or "").strip() or (ai_cfg.get("api_key") or "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
        model = (model or "").strip() or (ai_cfg.get("model") or "").strip() or "gemini-3.8-flash"
        if not key:
            self.ai_badge_state = "unconfigured"
            self.ai_badge_text = "⚪ AI: Chưa kết nối"
            return {"ok": False, "error": "Vui lòng nhập Gemini API Key để kiểm tra kết nối."}

        preferred_order = [
            "gemini-2.5-flash", "gemini-flash-lite-latest", "gemini-2.0-flash",
            "gemini-3-flash-preview", "gemini-3.8-flash", "gemini-1.5-flash"
        ]
        available_models = []
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}
        list_models_url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"

        try:
            res_models = requests.get(list_models_url, headers=headers, timeout=12)
        except Exception as net_err:
            self.ai_badge_state = "error"
            self.ai_badge_text = "🔴 AI: Lỗi kết nối"
            return {"ok": False, "error": f"Không thể kết nối đến máy chủ Google Gemini: {net_err}"}

        if res_models.status_code != 200:
            self.ai_badge_state = "error"
            self.ai_badge_text = "🔴 AI: Lỗi kết nối"
            try:
                err_json = res_models.json().get("error", {})
                g_msg = err_json.get("message", res_models.text[:200])
            except Exception:
                g_msg = res_models.text[:200]
            return {"ok": False, "error": f"API Key không hợp lệ hoặc bị từ chối (HTTP {res_models.status_code}): {g_msg}"}

        models_data = res_models.json().get("models", [])
        for m in models_data:
            if "generateContent" in m.get("supportedGenerationMethods", []):
                m_name = m.get("name", "").replace("models/", "").strip()
                if m_name and m_name.startswith("gemini-") and m_name not in available_models:
                    available_models.append(m_name)

        trial_models = [p for p in preferred_order if p in available_models]
        if model and model.startswith("gemini-") and model in available_models and model not in trial_models:
            trial_models.insert(0, model)
        for m in available_models:
            if m not in trial_models:
                trial_models.append(m)

        chosen_model = trial_models[0] if trial_models else "gemini-2.5-flash"

        self.settings.setdefault("ai", {})["api_key"] = key
        self.settings["ai"]["model"] = chosen_model
        self.save_settings()
        self.ai_badge_state = "connected"
        self.ai_badge_text = "🤖 AI: Đã kết nối"
        self.log(f"[OK] Kết nối Gemini AI ({chosen_model}) thành công!", "success")
        return {
            "ok": True,
            "chosen_model": chosen_model,
            "sample_output": "OK",
            "available_models": available_models
        }

    def sync_doc_types(self):
        def _do_sync():
            try:
                self._ensure_browser_started(start_hidden=True)
                if not self.browser_ctrl.is_logged_in():
                    self.log(">>> Vui lòng đăng nhập trên cửa sổ Pop-up QLVB...", "warning")
                    self.set_status("Chờ đăng nhập trên Pop-up...", "processing")
                    if not self.browser_ctrl.wait_for_login(timeout=180):
                        self.set_status("Chưa đăng nhập QLVB", "error")
                        return
                else:
                    self.browser_ctrl.hide_browser()

                self.set_status("Đang quét loại văn bản từ hệ thống QLVB trên web...", "processing")
                page = self.browser_ctrl.get_current_page()
                search = SearchEngine(page)
                web_types = search.extract_all_doc_types()
                if not web_types:
                    self.browser_ctrl.show_browser(as_popup=True)
                    self.set_status("Chưa quét được loại văn bản (cần mở form Tra cứu)", "warning")
                    return

                lvb_file = os.path.join(self.config_dir, "loai_van_ban.yaml")
                existing_data = {}
                if os.path.exists(lvb_file):
                    try:
                        with open(lvb_file, "r", encoding="utf-8") as f:
                            existing_data = yaml.safe_load(f) or {}
                    except Exception:
                        pass

                current_types = existing_data.get("types", {})
                new_added = 0
                for wt in web_types:
                    wt_clean = wt.strip()
                    if not wt_clean or wt_clean in current_types:
                        continue
                    current_types[wt_clean] = {
                        "description": f"Văn bản thể loại {wt_clean}",
                        "pdf_headers": [wt_clean.upper()],
                        "patterns": [wt_clean.lower()],
                        "is_attachment": False
                    }
                    new_added += 1

                existing_data["types"] = current_types
                with open(lvb_file, "w", encoding="utf-8") as f:
                    yaml.dump(existing_data, f, allow_unicode=True, sort_keys=False)

                self.browser_ctrl.hide_browser()
                self.log(f"[THÀNH CÔNG] Đã đồng bộ {len(web_types)} thể loại văn bản (Thêm mới: {new_added})!", "success")
                self.set_status(f"Đã đồng bộ {len(web_types)} loại văn bản từ Web!", "done")
            except Exception as e:
                self.log(f"[!] Lỗi khi quét loại văn bản: {e}", "error")
                self.set_status(f"Lỗi quét: {e}", "error")

        threading.Thread(target=_do_sync, daemon=True).start()


AGENT_STATE: Optional[QLVBWebAgentState] = None


class QLVBRequestHandler(BaseHTTPRequestHandler):
    """HTTP Request Handler phục vụ cả Web App UI và REST API cho Cloud Web UI (với CORS & Private Network Access)."""

    def log_message(self, format, *args):
        # Tắt log HTTP mặc định để console gọn sạch
        pass

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, Access-Control-Request-Private-Network")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")

    def _send_json(self, data: Dict[str, Any], status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/status":
            since_id = int(qs.get("since_id", ["0"])[0] or 0)
            self._send_json(AGENT_STATE.get_status_snapshot(since_log_id=since_id))
            return

        if path == "/api/projects":
            self._send_json({
                "ok": True,
                "excel_path": AGENT_STATE.excel_path,
                "projects": AGENT_STATE.serialize_projects()
            })
            return

        # Phục vụ các file tĩnh của Web App (index.html, logo-192.png, manifest.json, sw.js...)
        if path in ["/", "/index.html"]:
            for base in [AGENT_STATE.root_dir, AGENT_STATE.bundle_dir]:
                idx_file = os.path.join(base, "index.html")
                if os.path.isfile(idx_file):
                    self._serve_static_file(idx_file, "text/html; charset=utf-8")
                    return
            self._send_json({"ok": True, "agent": "QLVB Web Agent is running", "web_url": DEFAULT_WEB_APP_URL})
            return

        if path == "/QLVB_Web_Agent.exe":
            for exe_cand in [
                os.path.join(AGENT_STATE.root_dir, "QLVB_Web_Agent.exe"),
                sys.executable if getattr(sys, "frozen", False) else ""
            ]:
                if exe_cand and os.path.isfile(exe_cand):
                    self._serve_static_file(exe_cand, "application/octet-stream", download_name="QLVB_Web_Agent.exe")
                    return

        safe_rel = path.lstrip("/").replace("..", "")
        for base in [AGENT_STATE.root_dir, AGENT_STATE.bundle_dir]:
            candidate = os.path.join(base, safe_rel)
            if os.path.isfile(candidate):
                ext = os.path.splitext(candidate)[1].lower()
                mime_map = {
                    ".html": "text/html; charset=utf-8",
                    ".js": "application/javascript; charset=utf-8",
                    ".json": "application/json; charset=utf-8",
                    ".png": "image/png",
                    ".ico": "image/x-icon",
                    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ".css": "text/css; charset=utf-8"
                }
                self._serve_static_file(candidate, mime_map.get(ext, "application/octet-stream"))
                return

        self._send_json({"ok": False, "error": "Not found"}, status=404)

    def _serve_static_file(self, file_path: str, content_type: str, download_name: str = ""):
        if not os.path.exists(file_path):
            self._send_json({"ok": False, "error": f"File not found: {os.path.basename(file_path)}"}, status=404)
            return
        with open(file_path, "rb") as f:
            content = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        if download_name:
            self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.send_header("Content-Length", str(len(content)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw_body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            payload = {}

        try:
            if path == "/api/browser/open":
                AGENT_STATE.open_or_toggle_browser()
                self._send_json({"ok": True})
                return

            if path == "/api/single/check":
                AGENT_STATE.check_single_count(
                    kw=payload.get("keyword", ""),
                    so_kh=payload.get("number", ""),
                    agency=payload.get("agency", ""),
                    from_d=payload.get("from_date", ""),
                    to_d=payload.get("to_date", ""),
                    out_dir=payload.get("out_dir", "")
                )
                self._send_json({"ok": True})
                return

            if path == "/api/single/download":
                ok, msg = AGENT_STATE.start_single_download(
                    kw=payload.get("keyword", ""),
                    so_kh=payload.get("number", ""),
                    agency=payload.get("agency", ""),
                    from_d=payload.get("from_date", ""),
                    to_d=payload.get("to_date", ""),
                    out_dir=payload.get("out_dir", ""),
                    naming_fmt=payload.get("naming_format", ""),
                    use_ai=bool(payload.get("use_ai", True))
                )
                self._send_json({"ok": ok, "message": msg})
                return

            if path == "/api/single/reset":
                logged = AGENT_STATE._safe_is_logged_in()
                AGENT_STATE._single_check_seq += 1
                AGENT_STATE.single_step = 2 if logged else 1
                AGENT_STATE.single_count = 0
                AGENT_STATE.single_crosscheck = None
                AGENT_STATE.single_criteria = None
                if not payload.get("silent"):
                    AGENT_STATE.set_status("Đã làm mới form tra cứu.", "done")
                self._send_json({"ok": True, "single_step": AGENT_STATE.single_step})
                return

            if path == "/api/batch/sample":
                self._send_json(AGENT_STATE.create_sample_excel())
                return

            if path == "/api/batch/load":
                self._send_json(AGENT_STATE.load_projects_excel(
                    excel_path=payload.get("excel_path", ""),
                    file_base64=payload.get("file_base64", ""),
                    filename=payload.get("filename", "")
                ))
                return

            if path == "/api/batch/start":
                ok, msg = AGENT_STATE.start_batch_scan(out_dir=payload.get("out_dir", ""))
                self._send_json({"ok": ok, "message": msg})
                return

            if path == "/api/batch/reset":
                AGENT_STATE.projects = []
                AGENT_STATE.batch_count = 0
                AGENT_STATE.batch_step = 2 if os.path.exists(AGENT_STATE.excel_path) else 1
                AGENT_STATE.set_status("Đã làm mới danh mục dự án.", "done")
                self._send_json({"ok": True})
                return

            if path == "/api/task/stop":
                AGENT_STATE.stop_current_task()
                self._send_json({"ok": True})
                return

            if path == "/api/history/list":
                self._send_json(AGENT_STATE.query_history(
                    out_dir=payload.get("out_dir", ""),
                    keyword=payload.get("keyword", ""),
                    limit=int(payload.get("limit", 500))
                ))
                return

            if path == "/api/local/choose-folder":
                cur_dir = payload.get("current_dir", "") or AGENT_STATE.settings.get("output", {}).get("base_dir", "")
                chosen = AGENT_STATE.dialog_helper.choose_folder(initialdir=cur_dir)
                if chosen:
                    chosen = os.path.normpath(chosen)
                    AGENT_STATE.settings.setdefault("output", {})["base_dir"] = chosen
                    AGENT_STATE.save_settings()
                    AGENT_STATE.set_status(f"Đã chọn thư mục lưu local: {chosen}", "done")
                self._send_json({"ok": bool(chosen), "path": chosen})
                return

            if path == "/api/local/choose-excel":
                chosen = AGENT_STATE.dialog_helper.choose_excel(initialdir=AGENT_STATE.root_dir)
                if chosen:
                    chosen = os.path.normpath(chosen)
                    res = AGENT_STATE.load_projects_excel(excel_path=chosen)
                    self._send_json(res)
                else:
                    self._send_json({"ok": False, "path": ""})
                return

            if path == "/api/local/open-path":
                target = (payload.get("path") or "").strip()
                mode = payload.get("mode", "file")
                if mode == "report":
                    base_d = target or AGENT_STATE.settings.get("output", {}).get("base_dir", "")
                    target = os.path.join(base_d, "Tong_hop_van_ban.xlsx")
                elif mode == "parent" and target:
                    target = os.path.dirname(target)
                elif mode == "folder" and not target:
                    target = AGENT_STATE.settings.get("output", {}).get("base_dir", "")

                if target and os.path.exists(target):
                    open_path_in_os(target)
                    AGENT_STATE.set_status(f"Đã mở trên máy tính: {os.path.basename(target) or target}", "done")
                    self._send_json({"ok": True, "opened": target})
                else:
                    self._send_json({"ok": False, "error": f"Đường dẫn chưa tồn tại trên ổ đĩa:\n{target}"})
                return

            if path == "/api/settings/save":
                AGENT_STATE.settings.setdefault("ai", {})
                if "api_key" in payload:
                    AGENT_STATE.settings["ai"]["api_key"] = payload["api_key"].strip()
                if "model" in payload:
                    AGENT_STATE.settings["ai"]["model"] = payload["model"].strip()
                if "mode" in payload:
                    AGENT_STATE.settings["ai"]["mode"] = payload["mode"].strip()

                AGENT_STATE.settings.setdefault("browser", {})
                if "channel" in payload:
                    AGENT_STATE.settings["browser"]["channel"] = payload["channel"].strip()

                AGENT_STATE.settings.setdefault("download", {})
                if "require_doc_date" in payload:
                    AGENT_STATE.settings["download"]["require_doc_date"] = bool(payload["require_doc_date"])

                if "base_dir" in payload and payload["base_dir"].strip():
                    AGENT_STATE.settings.setdefault("output", {})["base_dir"] = payload["base_dir"].strip()
                    os.makedirs(payload["base_dir"].strip(), exist_ok=True)

                AGENT_STATE.save_settings()
                AGENT_STATE.set_status("Đã lưu cài đặt cấu hình thành công!", "done")
                AGENT_STATE.check_ai_connection_async()
                self._send_json({"ok": True})
                return

            if path == "/api/settings/test-gemini":
                res = AGENT_STATE.test_gemini_api(
                    key=payload.get("api_key", ""),
                    model=payload.get("model", "gemini-3.8-flash")
                )
                self._send_json(res)
                return

            if path == "/api/settings/sync-doctypes":
                AGENT_STATE.sync_doc_types()
                self._send_json({"ok": True})
                return

            if path == "/api/logs/clear":
                with AGENT_STATE._log_lock:
                    AGENT_STATE.logs.clear()
                self._send_json({"ok": True})
                return

            if path == "/api/agent/show-window":
                cb = getattr(AGENT_STATE, "show_window_callback", None)
                if callable(cb):
                    cb()
                self._send_json({"ok": True})
                return

            self._send_json({"ok": False, "error": f"Unknown API endpoint: {path}"}, status=404)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, status=500)


class WindowsSystemTray:
    """Biểu tượng khay hệ thống Windows (System Tray) thuần Win32 API (không cần thư viện ngoài)."""

    NIM_ADD = 0x00000000
    NIM_MODIFY = 0x00000001
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004
    NIF_INFO = 0x00000010
    NIIF_INFO = 0x00000001

    WM_DESTROY = 0x0002
    WM_USER = 0x0400
    WM_TRAYICON = WM_USER + 20
    WM_LBUTTONUP = 0x0202
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205

    TPM_LEFTALIGN = 0x0000
    TPM_BOTTOMALIGN = 0x0020
    TPM_RETURNCMD = 0x0100
    TPM_NONOTIFY = 0x0080
    MF_STRING = 0x00000000
    MF_SEPARATOR = 0x00000800

    def __init__(self, icon_path: str, tooltip: str, on_show, on_open_web, on_open_folder, on_quit):
        self.icon_path = icon_path
        self.tooltip = tooltip
        self.on_show = on_show
        self.on_open_web = on_open_web
        self.on_open_folder = on_open_folder
        self.on_quit = on_quit
        self.hwnd = None
        self._nid = None
        self.active = False
        self._ready_event = threading.Event()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._ready_event.wait(timeout=2.5)

    def _run_loop(self):
        if not sys.platform.startswith("win"):
            self._ready_event.set()
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32
            kernel32 = ctypes.windll.kernel32

            LRESULT = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

            kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wintypes.HMODULE
            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = LRESULT
            user32.CreateWindowExW.argtypes = [
                wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID
            ]
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
            user32.LoadIconW.restype = wintypes.HICON
            user32.CreatePopupMenu.argtypes = []
            user32.CreatePopupMenu.restype = wintypes.HMENU
            user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
            user32.AppendMenuW.restype = wintypes.BOOL
            user32.TrackPopupMenu.argtypes = [
                wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, wintypes.HWND, wintypes.LPVOID
            ]
            user32.TrackPopupMenu.restype = wintypes.BOOL
            user32.DestroyMenu.argtypes = [wintypes.HMENU]
            user32.DestroyMenu.restype = wintypes.BOOL

            class GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", wintypes.BYTE * 8),
                ]

            class NOTIFYICONDATAW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("hWnd", wintypes.HWND),
                    ("uID", wintypes.UINT),
                    ("uFlags", wintypes.UINT),
                    ("uCallbackMessage", wintypes.UINT),
                    ("hIcon", wintypes.HICON),
                    ("szTip", wintypes.WCHAR * 128),
                    ("dwState", wintypes.DWORD),
                    ("dwStateMask", wintypes.DWORD),
                    ("szInfo", wintypes.WCHAR * 256),
                    ("uVersion", wintypes.UINT),
                    ("szInfoTitle", wintypes.WCHAR * 64),
                    ("dwInfoFlags", wintypes.DWORD),
                    ("guidItem", GUID),
                    ("hBalloonIcon", wintypes.HICON),
                ]

            class WNDCLASSW(ctypes.Structure):
                _fields_ = [
                    ("style", wintypes.UINT),
                    ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR),
                ]

            def _show_context_menu(hwnd):
                menu = user32.CreatePopupMenu()
                user32.AppendMenuW(menu, self.MF_STRING, 1, "🖥 Hiện Bảng điều khiển Agent")
                user32.AppendMenuW(menu, self.MF_STRING, 2, "🌐 Mở Giao diện Web App")
                user32.AppendMenuW(menu, self.MF_STRING, 3, "📂 Mở thư mục Tải về")
                user32.AppendMenuW(menu, self.MF_SEPARATOR, 0, None)
                user32.AppendMenuW(menu, self.MF_STRING, 4, "✖ Tắt hoàn toàn QLVB Agent")

                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd)
                cmd = user32.TrackPopupMenu(
                    menu,
                    self.TPM_LEFTALIGN | self.TPM_BOTTOMALIGN | self.TPM_RETURNCMD | self.TPM_NONOTIFY,
                    pt.x,
                    pt.y,
                    0,
                    hwnd,
                    None
                )
                user32.PostMessageW(hwnd, 0, 0, 0)
                user32.DestroyMenu(menu)
                if cmd == 1 and callable(self.on_show):
                    self.on_show()
                elif cmd == 2 and callable(self.on_open_web):
                    self.on_open_web()
                elif cmd == 3 and callable(self.on_open_folder):
                    self.on_open_folder()
                elif cmd == 4 and callable(self.on_quit):
                    self.on_quit()

            @WNDPROC
            def _wnd_proc(hwnd, msg, wparam, lparam):
                if msg == self.WM_TRAYICON:
                    event = lparam & 0xFFFF
                    if event in (self.WM_LBUTTONUP, self.WM_LBUTTONDBLCLK):
                        if callable(self.on_show):
                            self.on_show()
                    elif event == self.WM_RBUTTONUP:
                        _show_context_menu(hwnd)
                    return 0
                elif msg == self.WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wnd_proc_ref = _wnd_proc
            hinst = kernel32.GetModuleHandleW(None)
            cls_name = f"QLVBTrayWnd_{os.getpid()}"
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._wnd_proc_ref
            wc.hInstance = hinst
            wc.lpszClassName = cls_name
            user32.RegisterClassW(ctypes.byref(wc))

            self.hwnd = user32.CreateWindowExW(0, cls_name, "QLVBTrayWindow", 0, 0, 0, 0, 0, None, None, hinst, None)

            hicon = None
            if self.icon_path and os.path.exists(self.icon_path):
                hicon = user32.LoadImageW(None, os.path.abspath(self.icon_path), 1, 0, 0, 0x00000010 | 0x00000040)
            if not hicon:
                hicon = user32.LoadIconW(None, ctypes.cast(32512, wintypes.LPCWSTR))

            shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
            shell32.Shell_NotifyIconW.restype = wintypes.BOOL

            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP | self.NIF_INFO
            nid.uCallbackMessage = self.WM_TRAYICON
            nid.hIcon = hicon
            nid.szTip = self.tooltip[:120]
            nid.szInfoTitle = "QLVB Local Agent (SCE)"
            nid.szInfo = "Đang chạy ngầm dưới thanh công cụ. Nhấn vào biểu tượng để hiện bảng điều khiển."
            nid.dwInfoFlags = self.NIIF_INFO

            self._nid = nid
            self._shell32 = shell32
            self._user32 = user32
            added = bool(shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self._nid)))
            self.active = added
            self._ready_event.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            self._ready_event.set()

    def notify(self, title: str, message: str):
        if not self.active or not self._nid:
            return
        try:
            import ctypes
            self._nid.uFlags = self.NIF_INFO
            self._nid.szInfoTitle = title[:60]
            self._nid.szInfo = message[:250]
            self._nid.dwInfoFlags = self.NIIF_INFO
            self._shell32.Shell_NotifyIconW(self.NIM_MODIFY, ctypes.byref(self._nid))
        except Exception:
            pass

    def stop(self):
        if self._nid and self.active:
            try:
                import ctypes
                self._shell32.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(self._nid))
                self.active = False
            except Exception:
                pass
        if self.hwnd:
            try:
                self._user32.PostMessageW(self.hwnd, self.WM_DESTROY, 0, 0)
            except Exception:
                pass


def _is_agent_already_running(port: int = 8765) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.6):
            return True
    except Exception:
        return False


def launch_web_agent(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False, use_gui: bool = True):
    global AGENT_STATE

    if _is_agent_already_running(port):
        if use_gui:
            try:
                import urllib.request
                req = urllib.request.Request(f"http://127.0.0.1:{port}/api/agent/show-window", data=b"{}", method="POST")
                urllib.request.urlopen(req, timeout=1.5)
            except Exception:
                pass
        else:
            print(f"[OK] QLVB Local Agent đã đang chạy sẵn tại cổng {port}.")
        return

    AGENT_STATE = QLVBWebAgentState()
    server = ThreadingHTTPServer((host, port), QLVBRequestHandler)
    local_url = f"http://localhost:{port}"

    if not use_gui:
        print("=" * 72)
        print("  HỆ THỐNG QUẢN LÝ & TẢI VĂN BẢN ĐIỀU HÀNH HÀ NỘI (QLVB WEB AGENT)")
        print("  Trung tâm Xúc tiến Đầu tư và Hỗ trợ Doanh nghiệp Hà Nội (SCE)")
        print("=" * 72)
        print(f"  [+] Local Agent Bridge đang chạy tại : http://127.0.0.1:{port}")
        print(f"  [+] Giao diện Web App Cloud          : {DEFAULT_WEB_APP_URL}")
        print(f"  [+] Giao diện Web App Local          : {local_url}")
        print(f"  [+] Thư mục lưu dữ liệu Local        : {AGENT_STATE.settings.get('output', {}).get('base_dir')}")
        print("  [*] Giữ cửa sổ này hoạt động để Web App điều khiển trình duyệt & lưu file local.")
        print("=" * 72)

        if open_browser:
            threading.Timer(0.8, lambda: webbrowser.open(DEFAULT_WEB_APP_URL)).start()

        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n[+] Đang đóng QLVB Local Agent...")
        finally:
            if AGENT_STATE and AGENT_STATE.browser_ctrl:
                AGENT_STATE.browser_ctrl.close()
            try:
                if AGENT_STATE:
                    cleanup_stale_temp_files(AGENT_STATE.settings.get("output", {}).get("base_dir"))
            except Exception:
                pass
            server.server_close()
        return

    # Chạy HTTP Server trên luồng nền và khởi tạo System Tray + Bảng điều khiển Agent
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(DEFAULT_WEB_APP_URL)).start()

    try:
        _set_windows_app_id()
        import tkinter as tk
        root = tk.Tk()
        # Khởi động ở chế độ ẩn ngay lập tức để chạy ngầm dưới thanh công cụ (System Tray)
        root.withdraw()
        root.title("QLVB Local Agent — Máy trạm kết nối Web App (SCE)")
        w, h = 520, 295
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        x = max(20, (sw - w) // 2)
        y = max(20, (sh - h) // 2)
        root.geometry(f"{w}x{h}+{x}+{y}")
        root.resizable(False, False)
        root.configure(bg="#f8fafc")

        resolved_ico = ""
        for ico_cand in [
            os.path.join(BUNDLE_DIR, "app_icon.ico"),
            os.path.join(APP_DIR, "app_icon.ico"),
            os.path.join(ROOT_DIR, "app_icon.ico")
        ]:
            if os.path.exists(ico_cand):
                resolved_ico = ico_cand
                break

        resolved_png = ""
        for png_cand in [
            os.path.join(BUNDLE_DIR, "app-icon-192.png"),
            os.path.join(APP_DIR, "app-icon-192.png"),
            os.path.join(ROOT_DIR, "app-icon-192.png"),
            os.path.join(BUNDLE_DIR, "assets", "app-icon-512.png"),
            os.path.join(APP_DIR, "assets", "app-icon-512.png"),
            os.path.join(BUNDLE_DIR, "logo-192.png"),
            os.path.join(APP_DIR, "logo-192.png"),
            os.path.join(ROOT_DIR, "logo-192.png"),
        ]:
            if os.path.exists(png_cand):
                resolved_png = png_cand
                break

        apply_window_icon(root, resolved_ico, resolved_png)

        AGENT_STATE.dialog_helper.bind_root(root)

        # Header
        hdr = tk.Frame(root, bg="#1e3a8a", padx=16, pady=12)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text="🔌 QLVB LOCAL AGENT ĐANG HOẠT ĐỘNG",
            font=(UI_FONT, 11, "bold"),
            fg="#ffffff",
            bg="#1e3a8a",
            anchor="w"
        ).pack(fill="x")
        tk.Label(
            hdr,
            text="Trung tâm Xúc tiến Đầu tư và Hỗ trợ Doanh nghiệp Hà Nội (SCE)",
            font=(UI_FONT, 8),
            fg="#bfdbfe",
            bg="#1e3a8a",
            anchor="w"
        ).pack(fill="x", pady=(2, 0))

        # Body Card
        card = tk.Frame(root, bg="#ffffff", padx=14, pady=12, highlightbackground="#cbd5e1", highlightthickness=1)
        card.pack(fill="both", expand=True, padx=14, pady=10)

        lbl_conn = tk.Label(
            card,
            text=f"🟢 Trạng thái: ĐÃ SẴN SÀNG KẾT NỐI VỚI WEB APP (Cổng {port})",
            font=(UI_FONT, 9, "bold"),
            fg="#047857",
            bg="#ffffff",
            anchor="w"
        )
        lbl_conn.pack(fill="x")

        lbl_dir = tk.Label(
            card,
            text=f"📁 Thư mục lưu văn bản: {AGENT_STATE.settings.get('output', {}).get('base_dir', '')}",
            font=(UI_FONT, 8),
            fg="#334155",
            bg="#ffffff",
            anchor="w"
        )
        lbl_dir.pack(fill="x", pady=(6, 0))

        lbl_task = tk.Label(
            card,
            text="📌 Tiến trình: Sẵn sàng nhận lệnh từ giao diện Web App.",
            font=(UI_FONT, 8, "italic"),
            fg="#1e40af",
            bg="#ffffff",
            anchor="w"
        )
        lbl_task.pack(fill="x", pady=(4, 0))

        tip_text = (
            "💡 Thu gọn hoặc đóng cửa sổ sẽ giữ Agent chạy ngầm trên Dock; bấm 'Tắt Agent' hoặc Cmd+Q để dừng Agent."
            if is_macos()
            else "💡 Bấm nút Thu nhỏ (_) để ẩn cửa sổ xuống khay hệ thống góc phải màn hình."
        )
        tk.Label(
            card,
            text=tip_text,
            font=(UI_FONT, 8),
            fg="#64748b",
            bg="#ffffff",
            anchor="w"
        ).pack(fill="x", pady=(8, 0))

        def _refresh_ui():
            try:
                cur_d = AGENT_STATE.settings.get("output", {}).get("base_dir", "")
                lbl_dir.config(text=f"📁 Thư mục lưu văn bản: {cur_d}")
                st_txt = AGENT_STATE.status_text or "Sẵn sàng."
                lbl_task.config(text=f"📌 Tiến trình: {st_txt[:68]}")
            except Exception:
                pass
            root.after(1000, _refresh_ui)

        root.after(1000, _refresh_ui)

        # Footer Buttons
        btn_bar = tk.Frame(root, bg="#f8fafc", padx=14, pady=4)
        btn_bar.pack(fill="x", pady=(0, 10))

        def _open_webapp():
            webbrowser.open(DEFAULT_WEB_APP_URL)

        def _open_folder():
            d = AGENT_STATE.settings.get("output", {}).get("base_dir", "")
            if d and os.path.exists(d):
                open_path_in_os(d)

        tray_ref = {"tray": None}

        def _show_from_tray():
            def _do_show():
                try:
                    root.deiconify()
                    root.state("normal")
                    root.lift()
                    root.attributes("-topmost", True)
                    root.focus_force()
                    root.after(200, lambda: root.attributes("-topmost", False))
                except Exception:
                    pass
            root.after(0, _do_show)

        def _hide_to_tray():
            try:
                if tray_ref["tray"] and tray_ref["tray"].active:
                    root.withdraw()
                else:
                    root.iconify()
            except Exception:
                pass

        def _on_window_unmap(event):
            if event.widget is root:
                try:
                    if root.state() == "iconic":
                        root.after(10, _hide_to_tray)
                except Exception:
                    pass

        root.bind("<Unmap>", _on_window_unmap)
        AGENT_STATE.show_window_callback = _show_from_tray

        def _quit_agent():
            def _do_quit():
                try:
                    if tray_ref["tray"]:
                        tray_ref["tray"].stop()
                except Exception:
                    pass
                try:
                    if AGENT_STATE and AGENT_STATE.browser_ctrl:
                        AGENT_STATE.browser_ctrl.close()
                except Exception:
                    pass
                try:
                    if AGENT_STATE:
                        cleanup_stale_temp_files(AGENT_STATE.settings.get("output", {}).get("base_dir"))
                except Exception:
                    pass
                try:
                    server.shutdown()
                    server.server_close()
                except Exception:
                    pass
                try:
                    root.destroy()
                except Exception:
                    pass
                os._exit(0)
            root.after(0, _do_quit)

        # Khi bấm nút X góc trên hoặc nút Minimize (_) đều thu nhỏ xuống khay hệ thống (System Tray) hoặc Dock
        root.protocol("WM_DELETE_WINDOW", _hide_to_tray)

        if is_macos():
            try:
                root.createcommand("tk::mac::ReopenApplication", _show_from_tray)
                root.createcommand("tk::mac::Quit", _quit_agent)
            except Exception:
                pass

        tray_ref["tray"] = WindowsSystemTray(
            icon_path=resolved_ico,
            tooltip=f"QLVB Local Agent (Cổng {port}) — Bấm để mở bảng điều khiển",
            on_show=_show_from_tray,
            on_open_web=_open_webapp,
            on_open_folder=_open_folder,
            on_quit=_quit_agent
        )

        # Nếu môi trường không hỗ trợ System Tray thì hiện cửa sổ trên macOS hoặc thu nhỏ xuống Taskbar trên Windows/Linux
        if not tray_ref["tray"].active:
            root.deiconify()
            if not is_macos():
                root.iconify()

        tk.Button(
            btn_bar,
            text="🌐 Mở Giao diện Web App",
            command=_open_webapp,
            font=(UI_FONT, 9, "bold"),
            bg="#2563eb",
            fg="#ffffff",
            activebackground="#1d4ed8",
            activeforeground="#ffffff",
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2"
        ).pack(side="left")

        tk.Button(
            btn_bar,
            text="📂 Mở thư mục Tải về",
            command=_open_folder,
            font=(UI_FONT, 9, "bold"),
            bg="#e2e8f0",
            fg="#1e293b",
            activebackground="#cbd5e1",
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2"
        ).pack(side="left", padx=8)

        tk.Button(
            btn_bar,
            text="✖ Tắt Agent",
            command=_quit_agent,
            font=(UI_FONT, 9, "bold"),
            bg="#dc2626",
            fg="#ffffff",
            activebackground="#b91c1c",
            activeforeground="#ffffff",
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2"
        ).pack(side="right")

        root.mainloop()
    except Exception:
        # Dự phòng nếu môi trường không có màn hình GUI
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    finally:
        if AGENT_STATE and AGENT_STATE.browser_ctrl:
            AGENT_STATE.browser_ctrl.close()
        try:
            if AGENT_STATE:
                cleanup_stale_temp_files(AGENT_STATE.settings.get("output", {}).get("base_dir"))
        except Exception:
            pass
        server.server_close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="QLVB Local Agent Bridge cho Web App")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Host lắng nghe (mặc định 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Cổng lắng nghe (mặc định 8765)")
    parser.add_argument("--open-web", action="store_true", help="Tự động mở trình duyệt Web App khi khởi động")
    parser.add_argument("--no-gui", action="store_true", help="Chạy chế độ dòng lệnh không hiện bảng điều khiển")
    args, _ = parser.parse_known_args()
    launch_web_agent(host=args.host, port=args.port, open_browser=args.open_web, use_gui=not args.no_gui)

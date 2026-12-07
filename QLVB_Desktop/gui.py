import os
import sys
import threading
import queue
import time
import subprocess
import webbrowser
import yaml
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext, font as tkfont

if getattr(sys, 'frozen', False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE_DIR = getattr(sys, '_MEIPASS', APP_DIR)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = APP_DIR

CURRENT_DIR = APP_DIR

for p in [BUNDLE_DIR, APP_DIR]:
    if p not in sys.path:
        sys.path.insert(0, p)

from core.projects import load_projects_from_excel, create_sample_projects_excel, Project
from core.db import Database
from core.naming import NameFormatter
from core.summarizer import DocumentSummarizer
from core.downloader import Downloader
from core.browser import BrowserController
from core.search import SearchEngine, resolve_agency_for_search, normalize_date_input
from core.orchestrator import QLVBOrchestrator, cleanup_stale_temp_files
from core.report import generate_excel_report
from core.crosscheck import cross_check_documents, make_document_selection_key
from core.platform_utils import (
    open_path_in_os,
    get_app_data_dir,
    get_default_downloads_dir,
    get_ui_font_family,
    is_macos,
)

UI_FONT = get_ui_font_family()


def _set_windows_app_id(app_id: str = "SCE.HaNoi.QLVB.Desktop.2"):
    """Đặt AppUserModelID riêng trên Windows để Taskbar gom nhóm và hiện đúng icon SCE."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def apply_window_icon(win, ico_path: str = "", photo_icon=None):
    """Áp dụng icon SCE đa độ phân giải cho cửa sổ chính, hộp thoại con và thanh Taskbar Windows."""
    has_ico = bool(ico_path and os.path.exists(ico_path))
    if has_ico and sys.platform.startswith("win"):
        try:
            if isinstance(win, tk.Tk):
                win.iconbitmap(default=ico_path)
            else:
                win.iconbitmap(ico_path)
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

    if photo_icon:
        try:
            win.iconphoto(True, photo_icon)
        except Exception:
            pass


class LogViewerDialog(tk.Toplevel):
    """
    Cửa sổ xem toàn màn hình Nhật ký chi tiết & Tiến trình hoạt động.
    Mở ra khi người dùng click vào khu vực Trạng thái hoặc nút 'Xem nhật ký'.
    Hỗ trợ tìm kiếm, sao chép, xuất file, tự cuộn, giao diện Terminal Dark hiện đại.
    """

    def __init__(self, parent, log_history, current_status_text, current_status_state):
        super().__init__(parent)
        self.parent = parent
        self.title("📋 Nhật ký chi tiết & Tiến trình hoạt động (QLVB Log Viewer)")
        self.geometry("1120x720")
        self.minsize(860, 500)
        self.configure(bg="#0F172A")

        # Đặt cửa sổ ở giữa màn hình cha
        try:
            x = parent.winfo_rootx() + (parent.winfo_width() - 1120) // 2
            y = parent.winfo_rooty() + (parent.winfo_height() - 720) // 2
            self.geometry(f"1120x720+{max(x, 20)}+{max(y, 20)}")
        except Exception:
            pass

        # Đồng bộ icon SCE cho cửa sổ log
        apply_window_icon(
            self,
            getattr(parent, "ico_path", ""),
            getattr(parent, "photo_app_icon", None)
        )

        self.auto_scroll = tk.BooleanVar(value=True)
        self.filter_var = tk.StringVar(value="")

        self._build_ui(current_status_text, current_status_state)
        self._populate_logs(log_history)

        self.bind("<Escape>", lambda e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_ui(self, current_status_text, current_status_state):
        # 1. Header Toolbar
        top_bar = tk.Frame(self, bg="#1E3A8A", height=50, padx=14)
        top_bar.pack(fill="x", side="top")
        top_bar.pack_propagate(False)

        # Tiêu đề
        lbl_title = tk.Label(
            top_bar,
            text="📋 NHẬT KÝ CHI TIẾT TIẾN TRÌNH HỆ THỐNG",
            font=(UI_FONT, 11, "bold"),
            fg="#FFFFFF",
            bg="#1E3A8A"
        )
        lbl_title.pack(side="left", pady=10)

        # Badge trạng thái trong popup log
        self.lbl_popup_badge = tk.Label(
            top_bar,
            text="● SẴN SÀNG",
            font=(UI_FONT, 9, "bold"),
            padx=10,
            pady=3,
            relief="flat",
            bd=0
        )
        self.lbl_popup_badge.pack(side="left", padx=12, pady=10)
        self.update_status(current_status_text, current_status_state)

        self.lbl_counter = tk.Label(
            top_bar,
            text="Tổng số: 0 dòng nhật ký",
            font=(UI_FONT, 9),
            fg="#BFDBFE",
            bg="#1E3A8A"
        )
        self.lbl_counter.pack(side="left", padx=8, pady=10)

        # Nút đóng
        btn_close = tk.Button(
            top_bar,
            text="✖ Đóng (Esc)",
            font=(UI_FONT, 9, "bold"),
            bg="#DC2626",
            fg="#FFFFFF",
            activebackground="#B91C1C",
            activeforeground="#FFFFFF",
            bd=0,
            padx=12,
            pady=4,
            cursor="hand2",
            command=self.destroy
        )
        btn_close.pack(side="right", padx=(8, 0), pady=10)

        # Nút xóa log
        btn_clear = tk.Button(
            top_bar,
            text="🧹 Xóa log",
            font=(UI_FONT, 9),
            bg="#334155",
            fg="#FFFFFF",
            activebackground="#475569",
            activeforeground="#FFFFFF",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=self.on_clear_log
        )
        btn_clear.pack(side="right", padx=6, pady=10)

        # Nút lưu file log
        btn_save = tk.Button(
            top_bar,
            text="💾 Xuất file .txt",
            font=(UI_FONT, 9),
            bg="#334155",
            fg="#FFFFFF",
            activebackground="#475569",
            activeforeground="#FFFFFF",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=self.on_save_log
        )
        btn_save.pack(side="right", padx=6, pady=10)

        # Nút sao chép
        btn_copy = tk.Button(
            top_bar,
            text="📋 Sao chép",
            font=(UI_FONT, 9),
            bg="#334155",
            fg="#FFFFFF",
            activebackground="#475569",
            activeforeground="#FFFFFF",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=self.on_copy_log
        )
        btn_copy.pack(side="right", padx=6, pady=10)

        # 2. Filter Bar
        filter_bar = tk.Frame(self, bg="#1E293B", height=38, padx=14)
        filter_bar.pack(fill="x", side="top")
        filter_bar.pack_propagate(False)

        tk.Label(
            filter_bar,
            text="🔍 Lọc từ khóa:",
            font=(UI_FONT, 9, "bold"),
            fg="#94A3B8",
            bg="#1E293B"
        ).pack(side="left", padx=(0, 6), pady=6)

        txt_filter = tk.Entry(
            filter_bar,
            textvariable=self.filter_var,
            font=(UI_FONT, 9),
            bg="#0F172A",
            fg="#F8FAFC",
            insertbackground="#FFFFFF",
            relief="flat",
            bd=0,
            width=35
        )
        txt_filter.pack(side="left", padx=4, pady=6)
        txt_filter.bind("<KeyRelease>", lambda e: self.on_filter_changed())

        btn_clear_filter = tk.Button(
            filter_bar,
            text="✖ Xóa lọc",
            font=(UI_FONT, 8),
            bg="#334155",
            fg="#CBD5E1",
            activebackground="#475569",
            activeforeground="#FFFFFF",
            bd=0,
            padx=6,
            command=self.on_clear_filter
        )
        btn_clear_filter.pack(side="left", padx=4, pady=6)

        chk_scroll = tk.Checkbutton(
            filter_bar,
            text="Tự cuộn theo dòng mới",
            font=(UI_FONT, 9),
            variable=self.auto_scroll,
            bg="#1E293B",
            fg="#E2E8F0",
            selectcolor="#0F172A",
            activebackground="#1E293B",
            activeforeground="#FFFFFF"
        )
        chk_scroll.pack(side="right", padx=6, pady=6)

        # 3. ScrolledText Terminal
        self.text_area = scrolledtext.ScrolledText(
            self,
            wrap="word",
            font=("Consolas", 10),
            bg="#0F172A",
            fg="#F8FAFC",
            insertbackground="#FFFFFF",
            relief="flat",
            bd=0,
            padx=12,
            pady=10,
            spacing1=2,
            spacing3=2
        )
        self.text_area.pack(fill="both", expand=True)

        # Syntax tags
        self.text_area.tag_configure("time", foreground="#94A3B8")       # Muted timestamp
        self.text_area.tag_configure("info", foreground="#38BDF8")       # Sky blue
        self.text_area.tag_configure("success", foreground="#4ADE80")    # Emerald green
        self.text_area.tag_configure("warning", foreground="#FBBF24")    # Amber yellow
        self.text_area.tag_configure("error", foreground="#F87171")      # Coral red
        self.text_area.tag_configure("header", foreground="#C084FC")     # Lavender purple
        self.text_area.tag_configure("highlight", background="#3B82F6", foreground="#FFFFFF")

    def _populate_logs(self, log_history):
        self.text_area.config(state="normal")
        self.text_area.delete("1.0", "end")
        for ts, msg, tag in log_history:
            self._insert_single_log(ts, msg, tag)
        self.lbl_counter.config(text=f"Tổng số: {len(log_history)} dòng nhật ký")
        if self.auto_scroll.get():
            self.text_area.see("end")

    def append_log(self, ts, msg, tag):
        """Được gọi khi có dòng log mới từ ứng dụng chính."""
        kw = self.filter_var.get().strip().lower()
        if kw and kw not in msg.lower() and kw not in ts:
            return

        self.text_area.config(state="normal")
        self._insert_single_log(ts, msg, tag)
        if self.auto_scroll.get():
            self.text_area.see("end")
        self.lbl_counter.config(text=f"Tổng số: {len(self.parent.log_history)} dòng nhật ký")

    def _insert_single_log(self, ts, msg, tag):
        self.text_area.insert("end", f"[{ts}] ", "time")
        self.text_area.insert("end", f"{msg}\n", tag)

    def update_status(self, text, state):
        """Cập nhật badge trạng thái trong cửa sổ log."""
        if state == "done":
            self.lbl_popup_badge.config(text="✅ ĐÃ XONG", bg="#DCFCE7", fg="#15803D")
        elif state == "processing":
            self.lbl_popup_badge.config(text="⏳ ĐANG XỬ LÝ...", bg="#FEF9C3", fg="#A16207")
        elif state == "error":
            self.lbl_popup_badge.config(text="⚠️ CÓ LỖI", bg="#FEE2E2", fg="#B91C1C")
        elif state == "stopped":
            self.lbl_popup_badge.config(text="⏹ ĐÃ DỪNG", bg="#FEE2E2", fg="#991B1B")
        else:
            self.lbl_popup_badge.config(text="● SẴN SÀNG", bg="#F1F5F9", fg="#475569")

    def on_filter_changed(self):
        kw = self.filter_var.get().strip().lower()
        self.text_area.config(state="normal")
        self.text_area.delete("1.0", "end")
        count = 0
        for ts, msg, tag in self.parent.log_history:
            if not kw or kw in msg.lower() or kw in ts:
                self._insert_single_log(ts, msg, tag)
                count += 1
        self.lbl_counter.config(text=f"Lọc: {count}/{len(self.parent.log_history)} dòng")
        if self.auto_scroll.get():
            self.text_area.see("end")

    def on_clear_filter(self):
        self.filter_var.set("")
        self._populate_logs(self.parent.log_history)

    def on_copy_log(self):
        txt = self.text_area.get("1.0", "end").strip()
        if txt:
            self.clipboard_clear()
            self.clipboard_append(txt)
            messagebox.showinfo("Đã sao chép", "Đã sao chép nội dung log vào Clipboard!", parent=self)

    def on_save_log(self):
        txt = self.text_area.get("1.0", "end").strip()
        if not txt:
            messagebox.showinfo("Thông báo", "Chưa có nội dung log để xuất.", parent=self)
            return
        f = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            initialfile=f"qlvb_log_{time.strftime('%Y%m%d_%H%M%S')}.txt"
        )
        if f:
            try:
                with open(f, "w", encoding="utf-8") as fp:
                    fp.write(txt)
                messagebox.showinfo("Thành công", f"Đã lưu file log tại:\n{f}", parent=self)
            except Exception as e:
                messagebox.showerror("Lỗi", f"Không ghi được file: {e}", parent=self)

    def on_clear_log(self):
        self.parent.log_history.clear()
        self.text_area.delete("1.0", "end")
        self.lbl_counter.config(text="Tổng số: 0 dòng nhật ký")
        self.parent._update_status_ui(self.parent.current_status_text, self.parent.current_status_state)

    def on_close(self):
        self.parent.log_dialog = None
        self.destroy()


class CrossCheckResultDialog(tk.Toplevel):
    """Cửa sổ hiển thị kết quả đối chiếu chéo giữa QLVB và thư mục lưu văn bản."""

    def __init__(self, parent, report: dict):
        super().__init__(parent)
        self.parent = parent
        self.report = report or {}
        self.title("🔍 Kết quả đối chiếu thư mục & văn bản QLVB (Bước 2)")

        screen_w = max(800, self.winfo_screenwidth())
        screen_h = max(600, self.winfo_screenheight())
        w = min(1100, max(820, screen_w - 60))
        h = min(700, max(540, screen_h - 100))
        self.minsize(780, 500)
        self.resizable(True, True)
        self.configure(bg="#F1F5F9")

        try:
            px = parent.winfo_rootx() if parent.winfo_width() > 50 else 0
            py = parent.winfo_rooty() if parent.winfo_height() > 50 else 0
            pw = parent.winfo_width() if parent.winfo_width() > 50 else screen_w
            ph = parent.winfo_height() if parent.winfo_height() > 50 else screen_h
            x = max(10, min(screen_w - w - 10, px + (pw - w) // 2))
            y = max(10, min(screen_h - h - 40, py + (ph - h) // 2))
            self.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            self.geometry(f"{w}x{h}")

        apply_window_icon(
            self,
            getattr(parent, "ico_path", ""),
            getattr(parent, "photo_app_icon", None)
        )

        self._is_maximized = False
        self._normal_geometry = None
        self._header_wrap_labels = []
        self._trees = []
        self._tree_meta = {}
        self._iid_to_key = {}
        self._key_rows = {}
        self._item_checked = {}
        self._new_keys = []
        self._existing_keys = []
        self._sort_states = {}
        self._notebook = None
        self._tab_new = None
        self._tab_existing = None
        self._init_selection_state()

        self._build_ui()
        self.bind("<Escape>", lambda e: self._close_dialog())
        self.protocol("WM_DELETE_WINDOW", self._close_dialog)
        self.bind("<Configure>", self._on_dialog_configure)
        self.lift()
        self.focus_set()

    def _ensure_item_selection_key(self, item: dict) -> str:
        key = str(item.get("selection_key") or "").strip()
        if not key:
            key = make_document_selection_key(
                docid=item.get("docid", ""),
                so_ky_hieu=item.get("so_ky_hieu", ""),
                ngay=item.get("ngay", ""),
                trich_yeu=item.get("trich_yeu", ""),
            )
            item["selection_key"] = key
        return key

    def _init_selection_state(self):
        saved_plan = self.report.get("selection_plan") if isinstance(self.report, dict) else None
        saved_excluded = set(saved_plan.get("excluded_keys") or []) if isinstance(saved_plan, dict) else set()
        saved_forced = set(saved_plan.get("force_keys") or []) if isinstance(saved_plan, dict) else set()

        for it in self.report.get("new", []) or []:
            k = self._ensure_item_selection_key(it)
            if k not in self._new_keys:
                self._new_keys.append(k)
            self._item_checked[k] = (k not in saved_excluded)

        for it in self.report.get("existing", []) or []:
            k = self._ensure_item_selection_key(it)
            if k not in self._existing_keys:
                self._existing_keys.append(k)
            if k not in self._item_checked:
                self._item_checked[k] = (k in saved_forced)

    def _toggle_maximize(self):
        """Phóng to toàn màn hình hoặc khôi phục kích thước ban đầu."""
        if not self._is_maximized:
            try:
                self._normal_geometry = self.geometry()
            except Exception:
                self._normal_geometry = None
            try:
                if sys.platform.startswith("win"):
                    self.state("zoomed")
                else:
                    sw = max(800, self.winfo_screenwidth())
                    sh = max(600, self.winfo_screenheight() - 48)
                    self.geometry(f"{sw}x{sh}+0+0")
                self._is_maximized = True
                if hasattr(self, "btn_maximize"):
                    self.btn_maximize.config(text="❐ Thu gọn")
            except Exception:
                pass
        else:
            try:
                if sys.platform.startswith("win"):
                    self.state("normal")
                if self._normal_geometry:
                    self.geometry(self._normal_geometry)
                self._is_maximized = False
                if hasattr(self, "btn_maximize"):
                    self.btn_maximize.config(text="⛶ Phóng to")
            except Exception:
                pass

    def _on_dialog_configure(self, event):
        if event.widget is not self:
            return
        wrap_w = max(400, int(event.width) - 48)
        for lbl in self._header_wrap_labels:
            try:
                lbl.config(wraplength=wrap_w)
            except Exception:
                pass
        if hasattr(self, "lbl_row_preview"):
            try:
                self.lbl_row_preview.config(wraplength=wrap_w)
            except Exception:
                pass
        if sys.platform.startswith("win") and hasattr(self, "btn_maximize"):
            try:
                zoomed = (self.state() == "zoomed")
                if zoomed != self._is_maximized:
                    self._is_maximized = zoomed
                    self.btn_maximize.config(text="❐ Thu gọn" if zoomed else "⛶ Phóng to")
            except Exception:
                pass

    def _build_ui(self):
        out_dir = self.report.get("out_dir", "")
        total_rep = self.report.get("total_reported", 0)
        existing_cnt = self.report.get("existing_count", 0)
        new_cnt = self.report.get("new_count", 0)
        draft_cnt = self.report.get("skipped_draft_count", 0)
        truncated = self.report.get("truncated", False)

        top = tk.Frame(self, bg="#1E3A8A", padx=16, pady=10)
        top.pack(side="top", fill="x")

        top_title_row = tk.Frame(top, bg="#1E3A8A")
        top_title_row.pack(fill="x")
        tk.Label(
            top_title_row,
            text="🔍 ĐỐI CHIẾU CHÉO VĂN BẢN QLVB VỚI THƯ MỤC TẢI",
            font=(UI_FONT, 11, "bold"),
            fg="#FFFFFF",
            bg="#1E3A8A"
        ).pack(side="left", anchor="w")

        self.btn_maximize = tk.Button(
            top_title_row,
            text="⛶ Phóng to",
            font=(UI_FONT, 9, "bold"),
            bg="#2563EB",
            fg="#FFFFFF",
            activebackground="#1D4ED8",
            activeforeground="#FFFFFF",
            bd=0,
            padx=10,
            pady=3,
            cursor="hand2",
            command=self._toggle_maximize
        )
        self.btn_maximize.pack(side="right")

        criteria_summary = self.report.get("criteria_summary", "")
        if criteria_summary:
            lbl_crit = tk.Label(
                top,
                text=f"🔎 Tiêu chí: {criteria_summary}",
                font=(UI_FONT, 9, "bold"),
                fg="#E0F2FE",
                bg="#1E3A8A",
                wraplength=980,
                justify="left"
            )
            lbl_crit.pack(anchor="w", pady=(2, 0))
            self._header_wrap_labels.append(lbl_crit)
        lbl_folder = tk.Label(
            top,
            text=f"📁 Thư mục kiểm tra: {out_dir}",
            font=(UI_FONT, 9),
            fg="#BFDBFE",
            bg="#1E3A8A",
            wraplength=980,
            justify="left"
        )
        lbl_folder.pack(anchor="w", pady=(2, 0))
        self._header_wrap_labels.append(lbl_folder)

        summary_row = tk.Frame(self, bg="#F1F5F9", padx=14, pady=10)
        summary_row.pack(side="top", fill="x")

        tiles = [
            ("Tổng tìm thấy trên QLVB", str(total_rep), "#EFF6FF", "#BFDBFE", "#1E40AF"),
            ("Đã có (không tải lại)", str(existing_cnt), "#ECFDF5", "#A7F3D0", "#047857"),
            ("Mới (chưa có trong thư mục)", str(new_cnt), "#FFFBEB", "#FDE68A", "#B45309"),
        ]
        for idx, (lbl, val, bg_c, bd_c, fg_c) in enumerate(tiles):
            box = tk.Frame(summary_row, bg=bg_c, highlightbackground=bd_c, highlightthickness=1, padx=12, pady=8)
            box.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 6, 0 if idx == 2 else 6))
            tk.Label(box, text=lbl, font=(UI_FONT, 9, "bold"), bg=bg_c, fg="#334155").pack(anchor="w")
            tk.Label(box, text=val, font=(UI_FONT, 18, "bold"), bg=bg_c, fg=fg_c).pack(anchor="w")
            summary_row.columnconfigure(idx, weight=1)

        notes = []
        if draft_cnt > 0:
            notes.append(f"• Bỏ qua {draft_cnt} văn bản dự thảo (chưa có số hiệu hoặc ngày ban hành chính thức).")
        if truncated:
            notes.append(f"• Đã đối chiếu {self.report.get('total_scanned', 0)}/{total_rep} văn bản đầu tiên; Bước 3 vẫn tự động khử trùng toàn bộ.")
        if notes:
            tk.Label(
                self,
                text="\n".join(notes),
                font=(UI_FONT, 8, "italic"),
                bg="#F1F5F9",
                fg="#475569",
                justify="left",
                padx=16
            ).pack(side="top", anchor="w", pady=(0, 6))

        # Ghim thanh thao tác dưới đáy TRƯỚC bảng kết quả để không bao giờ bị che mất khi cửa sổ nhỏ
        self.footer = tk.Frame(self, bg="#E2E8F0", padx=14, pady=10)
        self.footer.pack(side="bottom", fill="x")

        tk.Frame(self, bg="#CBD5E1", height=1).pack(side="bottom", fill="x")

        preview_bar = tk.Frame(self, bg="#F8FAFC", padx=14, pady=5)
        preview_bar.pack(side="bottom", fill="x")
        self.lbl_row_preview = tk.Label(
            preview_bar,
            text="💡 Mẹo: Tích cột 'Chọn' (hoặc Space / nhấp đúp) để chọn tải hay bỏ qua • Kéo tiêu đề cột để chỉnh độ rộng • Chọn dòng để xem trọn trích yếu.",
            font=(UI_FONT, 8),
            bg="#F8FAFC",
            fg="#334155",
            anchor="w",
            justify="left",
            wraplength=980
        )
        self.lbl_row_preview.pack(fill="x")

        ttk.Button(
            self.footer,
            text="📁 Chọn thư mục khác & đối chiếu lại",
            style="Secondary.TButton",
            command=self._recheck_other_folder
        ).pack(side="left")

        ttk.Button(
            self.footer,
            text="↔ Tự căn cột",
            style="Secondary.TButton",
            command=self._auto_fit_active_tree
        ).pack(side="left", padx=(8, 0))

        self.btn_start_step3 = ttk.Button(
            self.footer,
            text="",
            style="Success.TButton",
            command=self._start_download
        )
        self.btn_start_step3.pack(side="right")

        self.btn_close_step3 = ttk.Button(
            self.footer,
            text="",
            style="Primary.TButton",
            command=self._close_dialog
        )
        self.btn_close_step3.pack(side="right", padx=(0, 8))

        nb_wrap = tk.Frame(self, bg="#F1F5F9", padx=14)
        nb_wrap.pack(fill="both", expand=True, pady=(0, 6))

        sel_bar = tk.Frame(nb_wrap, bg="#EFF6FF", highlightbackground="#BFDBFE", highlightthickness=1, padx=10, pady=6)
        sel_bar.pack(side="top", fill="x", pady=(0, 6))

        ttk.Button(
            sel_bar,
            text="☑ Chọn tất cả",
            style="Secondary.TButton",
            command=lambda: self._set_active_tab_selection(True)
        ).pack(side="left")

        ttk.Button(
            sel_bar,
            text="☐ Bỏ chọn tất cả",
            style="Secondary.TButton",
            command=lambda: self._set_active_tab_selection(False)
        ).pack(side="left", padx=(6, 0))

        ttk.Button(
            sel_bar,
            text="⇄ Đảo chọn",
            style="Secondary.TButton",
            command=self._invert_active_tab_selection
        ).pack(side="left", padx=(6, 0))

        self.lbl_selection_summary = tk.Label(
            sel_bar,
            text="",
            font=(UI_FONT, 9, "bold"),
            fg="#1E3A8A",
            bg="#EFF6FF",
            anchor="e"
        )
        self.lbl_selection_summary.pack(side="right", fill="x", expand=True, padx=(10, 0))

        nb = ttk.Notebook(nb_wrap)
        nb.pack(fill="both", expand=True)
        self._notebook = nb

        tab_new = tk.Frame(nb, bg="#FFFFFF")
        tab_existing = tk.Frame(nb, bg="#FFFFFF")
        self._tab_new = tab_new
        self._tab_existing = tab_existing
        nb.add(tab_new, text=f"🆕 Văn bản mới chưa có ({new_cnt})")
        nb.add(tab_existing, text=f"✅ Đã có - chọn để tải lại ({existing_cnt})")

        self._trees.append(self._build_tree(tab_new, self.report.get("new", []), is_existing=False))
        self._trees.append(self._build_tree(tab_existing, self.report.get("existing", []), is_existing=True))

        if new_cnt == 0 and existing_cnt > 0:
            nb.select(tab_existing)

        self._refresh_selection_ui()

    def _build_tree(self, parent_frame, items: list, is_existing: bool):
        cols = ("chon", "stt", "so", "ngay", "co_quan", "trich_yeu", "matched") if is_existing else ("chon", "stt", "so", "ngay", "co_quan", "trich_yeu")
        parent_frame.rowconfigure(0, weight=1)
        parent_frame.columnconfigure(0, weight=1)

        tree = ttk.Treeview(parent_frame, columns=cols, show="headings", height=12)
        vsb = ttk.Scrollbar(parent_frame, orient="vertical", command=tree.yview)
        hsb = ttk.Scrollbar(parent_frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        col_specs = [
            ("chon", "Chọn", 54, 48, "center", False),
            ("stt", "#", 48, 40, "center", False),
            ("so", "Số ký hiệu", 145, 90, "w", True),
            ("ngay", "Ngày VB", 95, 80, "center", True),
            ("co_quan", "Cơ quan", 170, 100, "w", True),
            ("trich_yeu", "Trích yếu nội dung", 400 if is_existing else 550, 220, "w", True),
        ]
        if is_existing:
            col_specs.append(("matched", "Đã khớp trong thư mục", 240, 140, "w", True))

        for col_id, title_txt, w, min_w, anchor, can_stretch in col_specs:
            if col_id == "chon":
                tree.heading(col_id, text=title_txt, command=lambda t=tree: self._toggle_all_in_tree(t))
            else:
                tree.heading(col_id, text=title_txt, command=lambda c=col_id, t=tree: self._sort_tree_column(t, c))
            tree.column(col_id, width=w, minwidth=min_w, anchor=anchor, stretch=can_stretch)

        tree.tag_configure("checked", foreground="#0F172A")
        tree.tag_configure("unchecked", foreground="#94A3B8")

        for idx, it in enumerate(items, start=1):
            key = self._ensure_item_selection_key(it)
            checked = bool(self._item_checked.get(key, not is_existing))
            vals = [
                "☑" if checked else "☐",
                idx,
                it.get("so_ky_hieu") or "(Chưa rõ)",
                it.get("ngay") or "",
                it.get("co_quan") or "",
                it.get("trich_yeu") or ""
            ]
            if is_existing:
                src = it.get("source", "")
                m_name = it.get("matched_name", "")
                vals.append(f"[{src}] {m_name}".strip())
            iid = tree.insert("", "end", values=vals, tags=("checked" if checked else "unchecked",))
            self._iid_to_key[(id(tree), iid)] = key
            self._key_rows.setdefault(key, []).append((tree, iid))

        self._tree_meta[id(tree)] = {"is_existing": is_existing, "tab": parent_frame}

        tree.bind("<<TreeviewSelect>>", lambda _e, t=tree, ex=is_existing: self._on_row_select(t, ex))
        tree.bind("<Button-1>", lambda e, t=tree: self._on_tree_click(e, t))
        tree.bind("<Double-1>", lambda e, t=tree: self._on_tree_double_click(e, t))
        tree.bind("<space>", lambda _e, t=tree: self._toggle_selected_rows(t))

        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        return tree

    def _get_active_tree(self):
        if not self._trees:
            return None
        if self._notebook:
            try:
                idx = self._notebook.index(self._notebook.select())
                return self._trees[idx]
            except Exception:
                pass
        return self._trees[0]

    def _toggle_key(self, key: str):
        if not key:
            return
        self._item_checked[key] = not bool(self._item_checked.get(key, False))
        self._refresh_selection_ui()

    def _on_tree_click(self, event, tree):
        region = tree.identify_region(event.x, event.y)
        col = tree.identify_column(event.x)
        iid = tree.identify_row(event.y)
        if region in ("cell", "tree") and col == "#1" and iid:
            key = self._iid_to_key.get((id(tree), iid))
            if key:
                try:
                    tree.selection_set(iid)
                    is_existing = self._tree_meta.get(id(tree), {}).get("is_existing", False)
                    self._on_row_select(tree, is_existing)
                except Exception:
                    pass
                self._toggle_key(key)
                return "break"

    def _on_tree_double_click(self, event, tree):
        region = tree.identify_region(event.x, event.y)
        col = tree.identify_column(event.x)
        iid = tree.identify_row(event.y)
        if region in ("cell", "tree") and col != "#1" and iid:
            key = self._iid_to_key.get((id(tree), iid))
            if key:
                self._toggle_key(key)
                return "break"

    def _toggle_selected_rows(self, tree):
        sel = tree.selection()
        if not sel:
            return
        toggled = False
        for iid in sel:
            key = self._iid_to_key.get((id(tree), iid))
            if key:
                self._item_checked[key] = not bool(self._item_checked.get(key, False))
                toggled = True
        if toggled:
            self._refresh_selection_ui()
        return "break"

    def _set_tree_selection(self, tree, checked: bool):
        if not tree:
            return
        for iid in tree.get_children(""):
            key = self._iid_to_key.get((id(tree), iid))
            if key:
                self._item_checked[key] = bool(checked)
        self._refresh_selection_ui()

    def _toggle_all_in_tree(self, tree):
        if not tree:
            return
        children = tree.get_children("")
        if not children:
            return
        keys = [self._iid_to_key.get((id(tree), iid)) for iid in children]
        keys = [k for k in keys if k]
        if not keys:
            return
        all_checked = all(self._item_checked.get(k, False) for k in keys)
        self._set_tree_selection(tree, not all_checked)

    def _set_active_tab_selection(self, checked: bool):
        self._set_tree_selection(self._get_active_tree(), checked)

    def _invert_active_tab_selection(self):
        tree = self._get_active_tree()
        if not tree:
            return
        for iid in tree.get_children(""):
            key = self._iid_to_key.get((id(tree), iid))
            if key:
                self._item_checked[key] = not bool(self._item_checked.get(key, False))
        self._refresh_selection_ui()

    def get_selection_plan(self) -> dict:
        selected_new_keys = [k for k in self._new_keys if self._item_checked.get(k, True)]
        excluded_keys = [k for k in self._new_keys if not self._item_checked.get(k, True)]
        force_keys = [k for k in self._existing_keys if self._item_checked.get(k, False)]
        selected_new_cnt = len(selected_new_keys)
        selected_existing_cnt = len(force_keys)
        return {
            "selected_new_keys": selected_new_keys,
            "excluded_keys": excluded_keys,
            "force_keys": force_keys,
            "selected_new_count": selected_new_cnt,
            "skipped_new_count": len(excluded_keys),
            "selected_existing_count": selected_existing_cnt,
            "selected_total": selected_new_cnt + selected_existing_cnt,
            "total_new": len(self._new_keys),
            "total_existing": len(self._existing_keys),
        }

    def _refresh_selection_ui(self):
        for key, rows in self._key_rows.items():
            checked = bool(self._item_checked.get(key, False))
            mark = "☑" if checked else "☐"
            tag = ("checked",) if checked else ("unchecked",)
            for tree, iid in rows:
                try:
                    tree.set(iid, "chon", mark)
                    tree.item(iid, tags=tag)
                except Exception:
                    pass

        plan = self.get_selection_plan()
        sel_new = plan["selected_new_count"]
        tot_new = plan["total_new"]
        sel_ex = plan["selected_existing_count"]
        tot_ex = plan["total_existing"]
        skipped_new = plan["skipped_new_count"]
        selected_total = plan["selected_total"]

        if self._notebook:
            try:
                if self._tab_new is not None:
                    self._notebook.tab(self._tab_new, text=f"🆕 Văn bản mới chưa có ({sel_new}/{tot_new})")
                if self._tab_existing is not None:
                    self._notebook.tab(self._tab_existing, text=f"✅ Đã có - chọn để tải lại ({sel_ex}/{tot_ex})")
            except Exception:
                pass

        if hasattr(self, "lbl_selection_summary"):
            self.lbl_selection_summary.config(
                text=f"Đã chọn tải: {selected_total} VB ({sel_new}/{tot_new} mới, {sel_ex}/{tot_ex} tải lại) | Bỏ qua: {skipped_new} mới"
            )

        if hasattr(self, "btn_start_step3"):
            if selected_total > 0:
                self.btn_start_step3.config(
                    state="normal",
                    text=f"🚀 Đóng & Tải {selected_total} văn bản đã chọn (Bước 3)"
                )
            else:
                self.btn_start_step3.config(
                    state="disabled",
                    text="🚀 Chọn ít nhất 1 văn bản để tải (Bước 3)"
                )

        if hasattr(self, "btn_close_step3"):
            self.btn_close_step3.config(
                text="✔ Đóng bảng để vào Bước 3" if selected_total > 0 else "✔ Đóng bảng (Quay lại màn hình chính)"
            )

    def _on_row_select(self, tree, is_existing: bool):
        sel = tree.selection()
        if not sel:
            return
        iid = sel[0]
        so = tree.set(iid, "so")
        ngay = tree.set(iid, "ngay")
        cq = tree.set(iid, "co_quan")
        ty = tree.set(iid, "trich_yeu")
        text = f"📄 {so} | {ngay} | {cq} — {ty}"
        if is_existing:
            matched = tree.set(iid, "matched")
            if matched:
                text += f"  (Khớp: {matched})"
        self.lbl_row_preview.config(text=text)

    def _sort_tree_column(self, tree, col: str):
        reverse = self._sort_states.get((id(tree), col), False)
        self._sort_states[(id(tree), col)] = not reverse

        def _parse_date(val: str):
            parts = [p for p in str(val).replace("-", "/").replace(".", "/").split("/") if p.isdigit()]
            if len(parts) == 3:
                d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
                if y < 100:
                    y += 2000
                return (y, m, d)
            return (0, 0, 0)

        rows = []
        for iid in tree.get_children(""):
            val = tree.set(iid, col)
            if col == "stt":
                try:
                    key = int(val)
                except Exception:
                    key = 0
            elif col == "ngay":
                key = _parse_date(val)
            else:
                key = str(val).lower()
            rows.append((key, iid))

        rows.sort(key=lambda item: item[0], reverse=reverse)
        for idx, (_, iid) in enumerate(rows):
            tree.move(iid, "", idx)

    def _auto_fit_active_tree(self):
        """Tự động căn độ rộng các cột của bảng đang hiển thị theo nội dung thực tế."""
        if not self._notebook or not self._trees:
            return
        try:
            idx = self._notebook.index(self._notebook.select())
            tree = self._trees[idx]
        except Exception:
            tree = self._trees[0]

        try:
            measure_font = tkfont.nametofont("TkDefaultFont")
            measure = measure_font.measure
        except Exception:
            measure = lambda s: len(str(s)) * 7

        bounds = {
            "chon": (48, 60),
            "stt": (42, 65),
            "so": (110, 260),
            "ngay": (85, 130),
            "co_quan": (120, 320),
            "trich_yeu": (260, 900),
            "matched": (160, 420),
        }

        cols = tree["columns"]
        children = tree.get_children("")
        for col in cols:
            min_w, max_w = bounds.get(col, (80, 400))
            header_txt = tree.heading(col).get("text", "")
            best_w = measure(header_txt) + 26
            for iid in children[:300]:
                cell_txt = str(tree.set(iid, col) or "")
                if cell_txt:
                    w = measure(cell_txt) + 24
                    if w > best_w:
                        best_w = w
                    if best_w >= max_w:
                        best_w = max_w
                        break
            final_w = max(min_w, min(max_w, int(best_w)))
            tree.column(col, width=final_w)

    def _persist_selection(self):
        plan = self.get_selection_plan()
        if isinstance(self.report, dict):
            self.report["selection_plan"] = plan
        if hasattr(self.parent, "apply_cross_check_selection"):
            try:
                self.parent.apply_cross_check_selection(plan)
            except Exception:
                pass
        return plan

    def _close_dialog(self):
        self._persist_selection()
        self.destroy()

    def _recheck_other_folder(self):
        self.destroy()
        self.parent.after(50, self.parent.on_s_check_count)

    def _start_download(self):
        self._persist_selection()
        self.destroy()
        self.parent.after(50, self.parent.on_s_start_download)


class ActionProxy:
    """Proxy object allowing legacy .config(...) and widget-like access without throwing exceptions."""
    def __init__(self, step_num=0):
        self.step_num = step_num
        self._state = "normal"
        self._text = ""

    def config(self, **kwargs):
        if "state" in kwargs:
            self._state = kwargs["state"]
        if "text" in kwargs:
            self._text = kwargs["text"]

    def configure(self, **kwargs):
        self.config(**kwargs)

    def __getitem__(self, key):
        if key == "state":
            return self._state
        if key == "text":
            return self._text
        return None

    def __setitem__(self, key, value):
        self.config(**{key: value})


class QLVBApp(tk.Tk):
    """
    Giao diện Quản lý & Tải Văn bản Điều hành Hà Nội (QLVB).
    Đặc điểm thiết kế hiện đại:
    1. Tabs nổi bật (Elevated Navigation Tabs)
    2. Thanh trạng thái tương tác tích hợp (Integrated Interactive Status Bar)
    3. Cửa sổ Bảng Log Full (LogViewerDialog) mở rộng khi click vào trạng thái
    4. Trạng thái phản hồi tức thì 'ĐÃ XONG' sau mỗi tác vụ người dùng thực hiện
    """

    COLOR_APP_BG = "#F1F5F9"        # Slate 100
    COLOR_CARD_BG = "#FFFFFF"       # White
    COLOR_BORDER = "#CBD5E1"        # Slate 300
    COLOR_HEADER_BG = "#1E3A8A"     # Deep Navy
    COLOR_HEADER_TEXT = "#FFFFFF"
    COLOR_HEADER_SUB = "#BFDBFE"    # Blue 200
    COLOR_TEXT_PRIMARY = "#0F172A"  # Slate 900
    COLOR_TEXT_MUTED = "#64748B"    # Slate 500

    COLOR_PRIMARY = "#2563EB"       # Blue 600
    COLOR_SUCCESS = "#059669"       # Emerald 600
    COLOR_WARNING = "#D97706"       # Amber 600
    COLOR_DANGER = "#DC2626"        # Red 600

    COLOR_AMBER_BG = "#FFFBEB"      # Amber 50
    COLOR_AMBER_BORDER = "#FDE68A"  # Amber 200
    COLOR_AMBER_TEXT = "#92400E"    # Amber 800

    COLOR_BLUE_BG = "#EFF6FF"       # Blue 50
    COLOR_BLUE_BORDER = "#BFDBFE"   # Blue 200
    COLOR_BLUE_TEXT = "#1E40AF"     # Blue 800

    def __init__(self):
        _set_windows_app_id()
        super().__init__()
        self.title("Hệ thống Quản lý & Tải Văn bản Điều hành Hà Nội (QLVB)")
        self.geometry("1260x820")
        self.minsize(1060, 680)
        self.configure(bg=self.COLOR_APP_BG)

        self.app_dir = APP_DIR
        self.bundle_dir = BUNDLE_DIR
        self.data_dir = get_app_data_dir("QLVB_SCE_Desktop", self.app_dir)
        self.config_dir = os.path.join(self.data_dir, "config")
        self.bundle_config_dir = os.path.join(BUNDLE_DIR, "config")
        os.makedirs(self.config_dir, exist_ok=True)
        self._ensure_config_files()

        self.settings_file = os.path.join(self.config_dir, "settings.yaml")
        self.settings = self._load_settings()

        # Cài đặt Icon ứng dụng cho cửa sổ và taskbar (chuẩn logo SCE)
        self.ico_path = ""
        self.photo_app_icon = None
        for ico_dir in [
            self.bundle_dir,
            self.app_dir,
            os.path.join(self.bundle_dir, "qlvb_tool"),
            os.path.join(self.app_dir, "qlvb_tool"),
            os.path.join(self.bundle_dir, "assets"),
            os.path.join(self.app_dir, "assets"),
            os.path.join(self.bundle_dir, "qlvb_tool", "assets"),
            os.path.join(self.app_dir, "qlvb_tool", "assets")
        ]:
            ico_path = os.path.join(ico_dir, "app_icon.ico")
            if os.path.exists(ico_path):
                self.ico_path = ico_path
                break

        # Nạp photo_app_icon để dự phòng trên nền tảng không phải Windows
        for asset_dir in [
            os.path.join(self.bundle_dir, "assets"),
            os.path.join(self.app_dir, "assets"),
            os.path.join(self.bundle_dir, "qlvb_tool", "assets"),
            os.path.join(self.app_dir, "qlvb_tool", "assets")
        ]:
            png_icon_path = os.path.join(asset_dir, "app_icon_48.png")
            if not os.path.exists(png_icon_path):
                png_icon_path = os.path.join(asset_dir, "app-icon-192.png")
            if os.path.exists(png_icon_path):
                try:
                    from PIL import Image, ImageTk
                    pil_ico = Image.open(png_icon_path).resize((48, 48), Image.Resampling.LANCZOS)
                    self.photo_app_icon = ImageTk.PhotoImage(pil_ico)
                    break
                except Exception:
                    pass

        apply_window_icon(self, self.ico_path, self.photo_app_icon)

        # Tải logo nhận diện thương hiệu SCE chuẩn từ /quanlydauthau (giữ nguyên tỷ lệ chuẩn)
        self.photo_sce_logo = None
        for asset_dir in [
            os.path.join(self.bundle_dir, "assets"),
            os.path.join(self.app_dir, "assets"),
            os.path.join(self.bundle_dir, "qlvb_tool", "assets"),
            os.path.join(self.app_dir, "qlvb_tool", "assets")
        ]:
            logo_path = os.path.join(asset_dir, "sce_logo.png")
            if os.path.exists(logo_path):
                try:
                    from PIL import Image, ImageTk
                    raw_img = Image.open(logo_path)
                    target_h = 34
                    target_w = int(target_h * raw_img.width / raw_img.height)
                    pil_img = raw_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
                    self.photo_sce_logo = ImageTk.PhotoImage(pil_img)
                    break
                except Exception:
                    try:
                        self.photo_sce_logo = tk.PhotoImage(file=logo_path)
                        break
                    except Exception:
                        pass

        self.projects = []
        self.orchestrator = None
        self.worker_thread = None
        self.browser_ctrl = None
        self._browser_launching = False
        self._browser_action_lock = threading.Lock()
        self.msg_queue = queue.Queue()
        self.is_advanced_search_open = False
        self._last_checked_criteria = None
        self._last_checked_out_dir = ""
        self._last_checked_report = None
        self._last_selection_plan = None
        self._single_check_seq = 0

        # Hệ thống lưu trữ Log & Dialog
        self.log_history = []
        self.log_dialog = None
        self.current_status_text = "Sẵn sàng làm việc"
        self.current_status_state = "ready"

        self.pages = {}
        self.tab_buttons = {}
        self.step_widgets = {}
        self.active_tab_key = "single"

        self._apply_theme()
        self._build_ui()
        self._pump_messages()
        self.protocol("WM_DELETE_WINDOW", self.on_close_window)
        threading.Thread(
            target=lambda: cleanup_stale_temp_files(self.settings.get("output", {}).get("base_dir")),
            daemon=True
        ).start()

    def _ensure_config_files(self):
        import shutil
        for filename in ["co_quan_viet_tat.yaml", "loai_van_ban.yaml", "settings.yaml"]:
            dest = os.path.join(self.config_dir, filename)
            src = os.path.join(self.bundle_config_dir, filename)
            if not os.path.exists(dest) and os.path.exists(src):
                try:
                    shutil.copy2(src, dest)
                except Exception:
                    pass

    def _load_settings(self) -> dict:
        if os.path.exists(self.settings_file):
            try:
                with open(self.settings_file, "r", encoding="utf-8") as f:
                    return yaml.safe_load(f) or {}
            except Exception:
                pass
        bundle_settings = os.path.join(self.bundle_config_dir, "settings.yaml")
        if os.path.exists(bundle_settings):
            try:
                with open(bundle_settings, "r", encoding="utf-8") as f:
                    return yaml.safe_load(f) or {}
            except Exception:
                pass
        return {
            "browser": {"channel": "chrome", "headless": False},
            "output": {"base_dir": get_default_downloads_dir(os.path.join(self.app_dir, "downloads"))},
            "ai": {"enabled": True, "mode": "full", "model": "gemini-3.8-flash", "api_key": ""},
            "download": {"require_doc_date": True}
        }

    def _save_settings(self):
        try:
            os.makedirs(self.config_dir, exist_ok=True)
            with open(self.settings_file, "w", encoding="utf-8") as f:
                yaml.safe_dump(self.settings, f, allow_unicode=True, sort_keys=False)
        except Exception:
            pass

    def _apply_theme(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(".", background=self.COLOR_APP_BG, foreground=self.COLOR_TEXT_PRIMARY, font=(UI_FONT, 9))

        style.configure("TLabelframe",
                        background=self.COLOR_CARD_BG,
                        bordercolor=self.COLOR_BORDER,
                        borderwidth=1,
                        relief="flat")
        style.configure("TLabelframe.Label",
                        font=(UI_FONT, 10, "bold"),
                        foreground=self.COLOR_HEADER_BG,
                        background=self.COLOR_CARD_BG)

        style.configure("TLabel", background=self.COLOR_CARD_BG, foreground=self.COLOR_TEXT_PRIMARY, font=(UI_FONT, 9))
        style.configure("FormLabel.TLabel", font=(UI_FONT, 9, "bold"), foreground="#334155", background=self.COLOR_CARD_BG)
        style.configure("Muted.TLabel", font=(UI_FONT, 8), foreground=self.COLOR_TEXT_MUTED, background=self.COLOR_CARD_BG)

        style.configure("Primary.TButton",
                        font=(UI_FONT, 9, "bold"),
                        background=self.COLOR_PRIMARY,
                        foreground="#FFFFFF",
                        padding=[12, 6],
                        borderwidth=0)
        style.map("Primary.TButton",
                  background=[("active", "#1D4ED8"), ("disabled", "#94A3B8")])

        style.configure("Success.TButton",
                        font=(UI_FONT, 9, "bold"),
                        background=self.COLOR_SUCCESS,
                        foreground="#FFFFFF",
                        padding=[12, 6],
                        borderwidth=0)
        style.map("Success.TButton",
                  background=[("active", "#047857"), ("disabled", "#94A3B8")])

        style.configure("Danger.TButton",
                        font=(UI_FONT, 9, "bold"),
                        background=self.COLOR_DANGER,
                        foreground="#FFFFFF",
                        padding=[10, 6],
                        borderwidth=0)
        style.map("Danger.TButton",
                  background=[("active", "#B91C1C"), ("disabled", "#94A3B8")])

        style.configure("Secondary.TButton",
                        font=(UI_FONT, 9),
                        background="#F8FAFC",
                        foreground="#1E293B",
                        padding=[10, 6],
                        borderwidth=0)
        style.map("Secondary.TButton",
                  background=[("active", "#E2E8F0")])

        style.configure("TEntry", fieldbackground="#FFFFFF", foreground=self.COLOR_TEXT_PRIMARY, padding=4)
        style.configure("TCombobox", padding=4)

        style.configure("TProgressbar",
                        background=self.COLOR_PRIMARY,
                        troughcolor="#E2E8F0",
                        borderwidth=0,
                        thickness=4)

        style.configure("Treeview",
                        background="#FFFFFF",
                        fieldbackground="#FFFFFF",
                        foreground=self.COLOR_TEXT_PRIMARY,
                        rowheight=30,
                        font=(UI_FONT, 9),
                        borderwidth=0,
                        relief="flat")
        style.configure("Treeview.Heading",
                        font=(UI_FONT, 9, "bold"),
                        background="#F1F5F9",
                        foreground="#1E293B",
                        padding=[6, 6],
                        relief="flat")
        style.map("Treeview",
                  background=[("selected", "#DBEAFE")],
                  foreground=[("selected", "#1E3A8A")])

    def _build_ui(self):
        # 1. HEADER BANNER WITH OFFICIAL SCE BRANDING (CHUẨN /QUANLYDAUTHAU)
        header_frame = tk.Frame(self, bg=self.COLOR_HEADER_BG, height=66)
        header_frame.pack(fill="x", side="top")
        header_frame.pack_propagate(False)

        title_box = tk.Frame(header_frame, bg=self.COLOR_HEADER_BG)
        title_box.pack(side="left", padx=16, pady=8)

        # Khung thẻ nền trắng chứa Logo SCE chuẩn từ /quanlydauthau (tách nền sát cạnh)
        logo_card = tk.Frame(title_box, bg="#FFFFFF", padx=6, pady=3, relief="flat", bd=0)
        logo_card.pack(side="left", padx=(0, 12))

        if self.photo_sce_logo:
            lbl_logo = tk.Label(logo_card, image=self.photo_sce_logo, bg="#FFFFFF")
            lbl_logo.pack()
        else:
            lbl_emblem = tk.Label(
                logo_card,
                text="🏛️ SCE",
                font=(UI_FONT, 11, "bold"),
                fg="#1E3A8A",
                bg="#FFFFFF"
            )
            lbl_emblem.pack()

        title_text_box = tk.Frame(title_box, bg=self.COLOR_HEADER_BG)
        title_text_box.pack(side="left", fill="y")

        lbl_app_name = tk.Label(
            title_text_box,
            text="HỆ THỐNG TRA CỨU & TẢI VĂN BẢN ĐIỀU HÀNH THÀNH PHỐ HÀ NỘI",
            font=(UI_FONT, 12, "bold"),
            fg="#FFFFFF",
            bg=self.COLOR_HEADER_BG
        )
        lbl_app_name.pack(anchor="w")

        lbl_agency = tk.Label(
            title_text_box,
            text="Trung tâm Xúc tiến Đầu tư và Hỗ trợ Doanh nghiệp Hà Nội (SCE) — Sở Tài chính Hà Nội",
            font=(UI_FONT, 8),
            fg="#BFDBFE",
            bg=self.COLOR_HEADER_BG
        )
        lbl_agency.pack(anchor="w", pady=(1, 0))

        # Top Right Actions & Status
        top_right_box = tk.Frame(header_frame, bg=self.COLOR_HEADER_BG)
        top_right_box.pack(side="right", padx=16, pady=12)

        self.lbl_global_badge = tk.Label(
            top_right_box,
            text="● SẴN SÀNG",
            font=(UI_FONT, 9, "bold"),
            fg="#166534",
            bg="#DCFCE7",
            padx=12,
            pady=4,
            relief="flat",
            bd=0,
            cursor="hand2"
        )
        self.lbl_global_badge.pack(side="right", padx=(8, 0))
        self.lbl_global_badge.bind("<Button-1>", lambda e: self.open_log_dialog())

        # Huy hiệu hiển thị trạng thái kết nối AI (hiện ở phía trên khi mở phần mềm)
        self.lbl_ai_badge = tk.Label(
            top_right_box,
            text="🤖 AI: Đang kiểm tra...",
            font=(UI_FONT, 9, "bold"),
            fg="#1E40AF",
            bg="#EFF6FF",
            padx=10,
            pady=4,
            relief="flat",
            bd=0,
            cursor="hand2"
        )
        self.lbl_ai_badge.pack(side="right", padx=6)
        self.lbl_ai_badge.bind("<Button-1>", lambda e: self.on_click_ai_badge())

        btn_top_log = tk.Button(
            top_right_box,
            text="📋 Bảng Log ↗",
            font=(UI_FONT, 9),
            bg="#334155",
            fg="#FFFFFF",
            activebackground="#475569",
            activeforeground="#FFFFFF",
            bd=0,
            padx=10,
            pady=3,
            cursor="hand2",
            command=self.open_log_dialog
        )
        btn_top_log.pack(side="right", padx=4)

        self.btn_top_browser = tk.Button(
            top_right_box,
            text="🌐 Mở QLVB (Đăng nhập)",
            font=(UI_FONT, 9),
            bg="#2563EB",
            fg="#FFFFFF",
            activebackground="#1D4ED8",
            activeforeground="#FFFFFF",
            bd=0,
            padx=10,
            pady=3,
            cursor="hand2",
            command=self.on_s_open_browser
        )
        self.btn_top_browser.pack(side="right", padx=4)

        # 2. MAIN WORKSPACE CONTAINER
        self.workspace = tk.Frame(self, bg=self.COLOR_APP_BG)
        self.workspace.pack(fill="both", expand=True, padx=14, pady=(6, 0))

        # Thanh Tab Chức năng chuẩn /quanlydauthau
        self._build_tab_bar(self.workspace)

        # Khung chứa nội dung các Tab (Thiết kế phẳng, không viền mờ)
        self.content_container = tk.Frame(
            self.workspace,
            bg=self.COLOR_CARD_BG,
            bd=0
        )
        self.content_container.pack(fill="both", expand=True)

        self._build_tab_single()
        self._build_tab_batch()
        self._build_tab_history()
        self._build_tab_settings()

        self._switch_tab("single")

        # 3. THANH TRẠNG THÁI TÍCH HỢP TƯƠNG TÁC (DƯỚI CÙNG)
        self._build_integrated_status_bar()

        # 4. KIỂM TRA TRẠNG THÁI KẾT NỐI AI BAN ĐẦU
        self.check_ai_connection_async()

    # -------------------------------------------------------------------------
    # HỆ THỐNG TABS CHỨC NĂNG (CHUẨN /QUANLYDAUTHAU)
    # -------------------------------------------------------------------------
    def _build_tab_bar(self, parent):
        """
        Thanh Tab chức năng theo chuẩn UI/UX của /quanlydauthau:
        - Container bo góc nhẹ, nền xám slate nhạt (#E2E8F0)
        - Tab đang chọn: Nổi bật, nền trắng (#FFFFFF), chữ xanh đậm (#1D4ED8), font đậm
        - Tab không chọn: Màu chữ trung tính (#64748B), hover chuyển sáng dịu
        """
        self.tab_bar_frame = tk.Frame(parent, bg="#E2E8F0", height=44, padx=4, pady=4)
        self.tab_bar_frame.pack(fill="x", side="top", pady=(4, 6))
        self.tab_bar_frame.pack_propagate(False)

        self.tab_defs = [
            ("single", "🔍 Tra cứu nhanh & Tải đơn lẻ"),
            ("batch", "📁 Quét theo Dự án (Excel)"),
            ("history", "📚 Kho văn bản & Lịch sử"),
            ("settings", "⚙️ Cài đặt & Cấu hình")
        ]

        self.tab_buttons = {}

        for key, label_text in self.tab_defs:
            tab_btn = tk.Label(
                self.tab_bar_frame,
                text=label_text,
                font=(UI_FONT, 9),
                bg="#E2E8F0",
                fg="#64748B",
                cursor="hand2",
                relief="flat",
                bd=0,
                padx=16,
                pady=5
            )
            tab_btn.pack(side="left", padx=3)
            tab_btn.bind("<Button-1>", lambda e, k=key: self._switch_tab(k))

            def make_hover(b=tab_btn, k=key):
                def on_enter(e):
                    if self.active_tab_key != k:
                        b.config(bg="#F1F5F9", fg="#1E293B")
                def on_leave(e):
                    if self.active_tab_key != k:
                        b.config(bg="#E2E8F0", fg="#64748B")
                return on_enter, on_leave

            h_enter, h_leave = make_hover()
            tab_btn.bind("<Enter>", h_enter)
            tab_btn.bind("<Leave>", h_leave)

            self.tab_buttons[key] = tab_btn

    def _switch_tab(self, key):
        self.active_tab_key = key
        for k, page in self.pages.items():
            btn = self.tab_buttons.get(k)
            if k == key:
                if btn:
                    btn.config(
                        bg="#FFFFFF",
                        fg="#1D4ED8",
                        font=(UI_FONT, 10, "bold")
                    )
                page.pack(fill="both", expand=True)
            else:
                if btn:
                    btn.config(
                        bg="#E2E8F0",
                        fg="#64748B",
                        font=(UI_FONT, 9)
                    )
                page.pack_forget()

    # -------------------------------------------------------------------------
    # THANH TRẠNG THÁI TÍCH HỢP TƯƠNG TÁC (INTEGRATED INTERACTIVE STATUS BAR)
    # -------------------------------------------------------------------------
    def _build_integrated_status_bar(self):
        """
        Thanh trạng thái nằm dưới cùng:
        - Tích hợp tiến trình và trạng thái tác vụ rõ ràng
        - Click vào khu vực trạng thái hoặc nút bên phải sẽ mở Bảng Log Full
        """
        bar_container = tk.Frame(self, bg=self.COLOR_APP_BG)
        bar_container.pack(fill="x", side="bottom", padx=14, pady=(6, 8))

        # Thanh tiến trình mỏng 4px nằm trên đỉnh thanh trạng thái
        self.progress_bar = ttk.Progressbar(bar_container, orient="horizontal", mode="determinate")
        self.progress_bar.pack(fill="x", side="top", pady=(0, 3))

        # Thân thanh trạng thái
        status_bar = tk.Frame(
            bar_container,
            bg="#FFFFFF",
            bd=0,
            height=42,
            padx=12
        )
        status_bar.pack(fill="x", side="top")
        status_bar.pack_propagate(False)

        # Cụm bên trái: Badge trạng thái + Nội dung tác vụ
        left_box = tk.Frame(status_bar, bg="#FFFFFF", cursor="hand2")
        left_box.pack(side="left", fill="y", expand=True)
        left_box.bind("<Button-1>", lambda e: self.open_log_dialog())

        self.lbl_status_badge = tk.Label(
            left_box,
            text="● SẴN SÀNG",
            font=(UI_FONT, 9, "bold"),
            bg="#F1F5F9",
            fg="#475569",
            padx=10,
            pady=3,
            relief="flat",
            bd=0,
            cursor="hand2"
        )
        self.lbl_status_badge.pack(side="left", pady=6)
        self.lbl_status_badge.bind("<Button-1>", lambda e: self.open_log_dialog())

        self.lbl_status_msg = tk.Label(
            left_box,
            text="Sẵn sàng thực hiện thao tác.",
            font=(UI_FONT, 9, "bold"),
            fg=self.COLOR_TEXT_PRIMARY,
            bg="#FFFFFF",
            cursor="hand2"
        )
        self.lbl_status_msg.pack(side="left", padx=10, pady=8)
        self.lbl_status_msg.bind("<Button-1>", lambda e: self.open_log_dialog())

        # Cụm bên phải: Nút Xem nhật ký chi tiết (Log) ↗
        right_box = tk.Frame(status_bar, bg="#FFFFFF")
        right_box.pack(side="right", fill="y")

        self.btn_open_log = tk.Button(
            right_box,
            text="📋 Xem nhật ký chi tiết (0 dòng) ↗",
            font=(UI_FONT, 9, "bold"),
            bg="#1E3A8A",
            fg="#FFFFFF",
            activebackground="#2563EB",
            activeforeground="#FFFFFF",
            bd=0,
            padx=12,
            pady=3,
            cursor="hand2",
            command=self.open_log_dialog
        )
        self.btn_open_log.pack(side="right", pady=6)

    def open_log_dialog(self):
        """Mở cửa sổ xem toàn bộ log chi tiết."""
        if self.log_dialog and tk.Toplevel.winfo_exists(self.log_dialog):
            self.log_dialog.lift()
            self.log_dialog.focus_force()
            return
        self.log_dialog = LogViewerDialog(
            parent=self,
            log_history=self.log_history,
            current_status_text=self.current_status_text,
            current_status_state=self.current_status_state
        )

    # -------------------------------------------------------------------------
    # BỘ ĐIỀU KHIỂN QUY TRÌNH TỪNG BƯỚC (STEPPER PIPELINE CONTROLLER)
    # -------------------------------------------------------------------------
    def _create_step_card(self, parent, step_num, default_title, default_desc, on_click):
        """Tạo thẻ bước thao tác có thể bấm được, hỗ trợ hiệu ứng chuyển trạng thái và viền nổi bật."""
        card = tk.Frame(
            parent,
            bg="#F8FAFC",
            highlightthickness=2,
            highlightbackground="#CBD5E1",
            padx=10,
            pady=8,
            cursor="hand2"
        )

        top_bar = tk.Frame(card, bg="#F8FAFC")
        top_bar.pack(fill="x", pady=(0, 4))

        badge_step = tk.Label(
            top_bar,
            text=f"BƯỚC {step_num}",
            font=(UI_FONT, 8, "bold"),
            bg="#E2E8F0",
            fg="#475569",
            padx=6,
            pady=1
        )
        badge_step.pack(side="left")

        badge_status = tk.Label(
            top_bar,
            text="Chờ thực hiện",
            font=(UI_FONT, 8, "bold"),
            bg="#F1F5F9",
            fg="#94A3B8",
            padx=6,
            pady=1
        )
        badge_status.pack(side="right")

        lbl_title = tk.Label(
            card,
            text=default_title,
            font=(UI_FONT, 10, "bold"),
            bg="#F8FAFC",
            fg="#1E293B",
            anchor="w",
            wraplength=270,
            justify="left"
        )
        lbl_title.pack(fill="x", pady=(2, 2))

        lbl_desc = tk.Label(
            card,
            text=default_desc,
            font=(UI_FONT, 8),
            bg="#F8FAFC",
            fg="#64748B",
            anchor="w",
            wraplength=270,
            justify="left"
        )
        lbl_desc.pack(fill="x")

        # Gán sự kiện click và con trỏ cho tất cả các phần tử bên trong
        for w in (card, top_bar, badge_step, badge_status, lbl_title, lbl_desc):
            w.bind("<Button-1>", lambda e, cb=on_click: cb())
            w.configure(cursor="hand2")

        card_dict = {
            "frame": card,
            "top_bar": top_bar,
            "badge_step": badge_step,
            "badge_status": badge_status,
            "lbl_title": lbl_title,
            "lbl_desc": lbl_desc,
            "step_num": step_num,
            "on_click": on_click,
            "default_title": default_title,
            "default_desc": default_desc,
            "current_state": "pending"
        }
        return card_dict

    def _update_card_visual(self, card_dict, state, title=None, desc=None, status_text=None):
        """Cập nhật giao diện của 1 thẻ bước theo state: 'pending', 'active', 'processing', 'completed'."""
        card = card_dict["frame"]
        top_bar = card_dict["top_bar"]
        badge_step = card_dict["badge_step"]
        badge_status = card_dict["badge_status"]
        lbl_title = card_dict["lbl_title"]
        lbl_desc = card_dict["lbl_desc"]
        step_num = card_dict["step_num"]
        card_dict["current_state"] = state

        title = title or card_dict["default_title"]
        desc = desc or card_dict["default_desc"]

        if state == "pending":
            bg_col = "#F8FAFC"
            border_col = "#CBD5E1"
            step_bg = "#E2E8F0"
            step_fg = "#64748B"
            st_bg = "#F1F5F9"
            st_fg = "#94A3B8"
            t_fg = "#475569"
            d_fg = "#94A3B8"
            st_txt = status_text or "Chờ thực hiện"

        elif state == "active":
            if step_num == 3:
                # Bước 3 active: Xanh lá cây nổi bật
                bg_col = "#ECFDF5"
                border_col = "#059669"
                step_bg = "#059669"
                step_fg = "#FFFFFF"
                st_bg = "#D1FAE5"
                st_fg = "#065F46"
                t_fg = "#047857"
                d_fg = "#059669"
                st_txt = status_text or "👉 BẤM ĐỂ TẢI NGAY"
            else:
                # Bước 1 & 2 active: Xanh Royal Blue nổi bật
                bg_col = "#EFF6FF"
                border_col = "#2563EB"
                step_bg = "#1D4ED8"
                step_fg = "#FFFFFF"
                st_bg = "#DBEAFE"
                st_fg = "#1D4ED8"
                t_fg = "#1E40AF"
                d_fg = "#2563EB"
                st_txt = status_text or "👉 BƯỚC NÀY"

        elif state == "processing":
            bg_col = "#FEFCE8"
            border_col = "#D97706"
            step_bg = "#D97706"
            step_fg = "#FFFFFF"
            st_bg = "#FEF3C7"
            st_fg = "#92400E"
            t_fg = "#92400E"
            d_fg = "#B45309"
            st_txt = status_text or "⏳ ĐANG XỬ LÝ..."

        elif state == "completed":
            bg_col = "#F0FDF4"
            border_col = "#16A34A"
            step_bg = "#16A34A"
            step_fg = "#FFFFFF"
            st_bg = "#DCFCE7"
            st_fg = "#15803D"
            t_fg = "#166534"
            d_fg = "#15803D"
            st_txt = status_text or "✅ HOÀN THÀNH"
        else:
            return

        card.config(bg=bg_col, highlightbackground=border_col)
        top_bar.config(bg=bg_col)
        badge_step.config(bg=step_bg, fg=step_fg)
        badge_status.config(bg=st_bg, fg=st_fg, text=st_txt)
        lbl_title.config(bg=bg_col, fg=t_fg, text=title)
        lbl_desc.config(bg=bg_col, fg=d_fg, text=desc)

    def _update_single_tip(self, title, guide, bg_color, text_color):
        if hasattr(self, "card_s_tip") and hasattr(self, "lbl_s_tip_title") and hasattr(self, "lbl_s_tip_guide"):
            self.card_s_tip.config(bg=bg_color)
            self.lbl_s_tip_title.config(text=title, fg=text_color, bg=bg_color)
            self.lbl_s_tip_guide.config(text=guide, fg=text_color, bg=bg_color)

    def _set_single_step(self, step_state, extra_info=None):
        """
        Quản lý luồng trạng thái 3 bước của Tab 1 (Tra cứu đơn lẻ):
        1: Bước 1 active (Chưa đăng nhập)
        2: Bước 1 completed, Bước 2 active (Đã đăng nhập)
        '2_checking': Bước 2 processing
        3: Bước 1 completed, Bước 2 completed, Bước 3 active (extra_info=cnt)
        '3_downloading': Bước 3 processing
        '3_done': Bước 3 completed
        """
        if not hasattr(self, "card_s_step1"):
            return

        if step_state == 1:
            self._update_card_visual(self.card_s_step1, "active",
                                    title="🌐 Bước 1: Mở QLVB & Đăng nhập",
                                    desc="Bấm để mở trình duyệt và đăng nhập tài khoản",
                                    status_text="👉 BƯỚC NÀY")
            self._update_card_visual(self.card_s_step2, "pending",
                                    title="🔍 Bước 2: Chọn thư mục & Đối chiếu",
                                    desc="Chọn thư mục lưu và kiểm tra văn bản đã có / mới",
                                    status_text="Chờ Bước 1")
            self._update_card_visual(self.card_s_step3, "pending",
                                    title="🚀 Bước 3: Bắt đầu tải ngay",
                                    desc="Tải trọn bộ file đính kèm & báo cáo",
                                    status_text="Chờ Bước 2")
            if hasattr(self, "lbl_s_arrow1"):
                self.lbl_s_arrow1.config(fg="#CBD5E1")
            if hasattr(self, "lbl_s_arrow2"):
                self.lbl_s_arrow2.config(fg="#CBD5E1")
            self._update_single_tip(
                "💡 HƯỚNG DẪN BƯỚC 1:",
                "👉 Hãy nhấp vào ô [Bước 1: Mở QLVB & Đăng nhập] ở trên để mở trình duyệt và đăng nhập tài khoản. Trình duyệt sẽ tự động ẩn vào chạy ngầm ngay khi đăng nhập thành công và tự chuyển sang Bước 2.",
                "#EFF6FF", "#1D4ED8"
            )

        elif step_state == 2:
            self._update_card_visual(self.card_s_step1, "completed",
                                    title="🌐 Bước 1: Đã kết nối QLVB",
                                    desc="Trình duyệt chạy ngầm an toàn",
                                    status_text="✅ ĐÃ XONG")
            self._update_card_visual(self.card_s_step2, "active",
                                    title="🔍 Bước 2: Chọn thư mục & Đối chiếu",
                                    desc="Chọn thư mục lưu để kiểm tra VB đã có / mới",
                                    status_text="👉 BƯỚC TIẾP")
            self._update_card_visual(self.card_s_step3, "pending",
                                    title="🚀 Bước 3: Bắt đầu tải ngay",
                                    desc="Tải trọn bộ file đính kèm & báo cáo",
                                    status_text="Chờ Bước 2")
            if hasattr(self, "lbl_s_arrow1"):
                self.lbl_s_arrow1.config(fg="#2563EB")
            if hasattr(self, "lbl_s_arrow2"):
                self.lbl_s_arrow2.config(fg="#CBD5E1")
            self._update_single_tip(
                "💡 HƯỚNG DẪN BƯỚC 2:",
                "👉 Đã đăng nhập hệ thống thành công! Hãy nhập tiêu chí tìm kiếm, rồi nhấp vào [Bước 2: Chọn thư mục & Đối chiếu] để chọn folder download và xem những văn bản nào đã có / mới chưa có.",
                "#EFF6FF", "#1D4ED8"
            )

        elif step_state == "2_checking":
            self._update_card_visual(self.card_s_step2, "processing",
                                    title="🔍 Bước 2: Đang đối chiếu...",
                                    desc="Đang quét QLVB và kiểm tra chéo với thư mục lưu",
                                    status_text="⏳ ĐANG KIỂM TRA...")
            self._update_single_tip(
                "⏳ ĐANG ĐỐI CHIẾU VĂN BẢN VỚI THƯ MỤC DOWNLOAD:",
                "Đang lấy danh sách kết quả trên QLVB Hà Nội và đối chiếu với các tệp hiện có trong thư mục bạn đã chọn... Vui lòng chờ vài giây.",
                "#FEFCE8", "#B45309"
            )

        elif step_state == 3:
            if isinstance(extra_info, dict):
                total_rep = extra_info.get("total_reported", 0)
                existing_cnt = extra_info.get("existing_count", 0)
                new_cnt = extra_info.get("new_count", 0)
                plan = extra_info.get("selection_plan") or {}
                has_plan = bool(plan)
                sel_new = plan.get("selected_new_count", new_cnt)
                skipped_new = plan.get("skipped_new_count", 0)
                sel_ex = plan.get("selected_existing_count", 0)
                sel_total = plan.get("selected_total", new_cnt)

                s2_title = f"🔍 Bước 2: {new_cnt} mới / {existing_cnt} đã có"
                if has_plan:
                    s2_desc = f"Tổng QLVB: {total_rep} | Chọn tải: {sel_total} VB (bỏ qua {skipped_new} mới)"
                    s2_badge = f"✅ CHỌN {sel_total}"
                else:
                    s2_desc = f"Tổng QLVB: {total_rep} | Đã có: {existing_cnt} (không tải lại)"
                    s2_badge = f"✅ {new_cnt} MỚI"

                if sel_total > 0:
                    s3_title = f"🚀 Bước 3: Tải {sel_total} văn bản đã chọn" if has_plan else "🚀 Bước 3: Tải văn bản mới"
                    detail_parts = []
                    if sel_new > 0:
                        detail_parts.append(f"{sel_new} mới")
                    if sel_ex > 0:
                        detail_parts.append(f"{sel_ex} tải lại")
                    detail_txt = " + ".join(detail_parts) or f"{sel_total} VB"
                    s3_desc = (
                        f"Bấm để tải {detail_txt} (bỏ qua {skipped_new} mới, {existing_cnt - sel_ex} đã có)"
                        if has_plan else
                        f"Bấm để tải {new_cnt} văn bản mới (bỏ qua {existing_cnt} VB đã có)"
                    )
                    s3_badge = f"👉 TẢI {sel_total} VB" if has_plan else f"👉 TẢI {new_cnt} MỚI"
                    tip_title = (
                        f"📊 ĐÃ CHỌN TẢI {sel_total} VĂN BẢN ({detail_txt.upper()})"
                        if has_plan else
                        f"📊 ĐỐI CHIẾU XONG: {new_cnt} VĂN BẢN MỚI | {existing_cnt} ĐÃ CÓ SẴN"
                    )
                    tip_desc = (
                        f"👉 Phần mềm sẽ tải {sel_total} văn bản đã chọn và bỏ qua {skipped_new} văn bản mới đã bỏ tích cùng {existing_cnt - sel_ex} văn bản đã có. Bấm [Bước 3] để bắt đầu."
                        if has_plan else
                        f"👉 Phần mềm sẽ bỏ qua {existing_cnt} văn bản đã có trong thư mục. Bấm [Bước 3] để tải {new_cnt} văn bản mới còn thiếu."
                    )
                else:
                    s3_title = "✅ Bước 3: Không có VB cần tải" if has_plan else "✅ Bước 3: Đã có đủ văn bản"
                    s3_desc = "Chưa chọn văn bản nào để tải ở Bước 2" if has_plan else f"Tất cả {existing_cnt} văn bản đã có trong thư mục"
                    s3_badge = "⏸ CHƯA CHỌN" if has_plan else "✅ ĐỦ HỒ SƠ"
                    tip_title = "📊 CHƯA CHỌN VĂN BẢN ĐỂ TẢI" if has_plan else f"📊 ĐỐI CHIẾU XONG: 0 VĂN BẢN MỚI | {existing_cnt} ĐÃ CÓ SẴN"
                    tip_desc = (
                        "👉 Bạn đang bỏ chọn tất cả văn bản ở Bước 2. Hãy bấm lại [Bước 2] để tích chọn ít nhất 1 văn bản cần tải."
                        if has_plan else
                        f"👉 Toàn bộ {existing_cnt} văn bản tìm thấy đã có trong thư mục download, không cần tải lại!"
                    )
            else:
                cnt = extra_info if extra_info is not None else 0
                s2_title = f"🔍 Bước 2: Tìm thấy {cnt} VB"
                s2_desc = f"Đã xác nhận {cnt} văn bản trên hệ thống"
                s2_badge = f"✅ {cnt} VB"
                s3_title = "🚀 Bước 3: Bắt đầu tải ngay"
                s3_desc = f"Bấm để tải toàn bộ {cnt} văn bản về máy"
                s3_badge = "👉 BẤM ĐỂ TẢI"
                tip_title = f"🎉 ĐÃ TÌM THẤY {cnt} VĂN BẢN - SẴN SÀNG TẢI:"
                tip_desc = "👉 Bước 2 đã hoàn tất xuất sắc! Hãy nhấp ngay vào ô [Bước 3: Bắt đầu tải ngay] để phần mềm tự động tải trọn bộ file đính kèm, khử trùng và lập báo cáo Excel."

            self._update_card_visual(self.card_s_step1, "completed",
                                    title="🌐 Bước 1: Đã kết nối QLVB",
                                    desc="Trình duyệt chạy ngầm an toàn",
                                    status_text="✅ ĐÃ XONG")
            self._update_card_visual(self.card_s_step2, "completed",
                                    title=s2_title,
                                    desc=s2_desc,
                                    status_text=s2_badge)
            self._update_card_visual(self.card_s_step3, "active",
                                    title=s3_title,
                                    desc=s3_desc,
                                    status_text=s3_badge)
            if hasattr(self, "lbl_s_arrow1"):
                self.lbl_s_arrow1.config(fg="#16A34A")
            if hasattr(self, "lbl_s_arrow2"):
                self.lbl_s_arrow2.config(fg="#059669")
            self._update_single_tip(tip_title, tip_desc, "#ECFDF5", "#047857")

        elif step_state == "3_downloading":
            self._update_card_visual(self.card_s_step3, "processing",
                                    title="🚀 Bước 3: Đang tải dữ liệu...",
                                    desc="Đang tải file đính kèm, khử trùng & tóm tắt AI",
                                    status_text="⏳ ĐANG TẢI...")
            if hasattr(self, "btn_s_stop"):
                self.btn_s_stop.config(state="normal")
            self._update_single_tip(
                "⏳ ĐANG TẢI VĂN BẢN & XỬ LÝ DỮ LIỆU:",
                "Hệ thống đang tự động tải văn bản, khử trùng và lập danh mục. Bạn có thể theo dõi tiến trình ở thanh trạng thái bên dưới hoặc bấm 'Dừng' nếu muốn.",
                "#FEFCE8", "#B45309"
            )

        elif step_state == "3_done":
            self._update_card_visual(self.card_s_step3, "completed",
                                    title="🚀 Bước 3: Đã tải xong!",
                                    desc="Đã tải trọn bộ văn bản & xuất Excel",
                                    status_text="✅ HOÀN TẤT")
            if hasattr(self, "btn_s_stop"):
                self.btn_s_stop.config(state="disabled")
            if hasattr(self, "lbl_s_arrow2"):
                self.lbl_s_arrow2.config(fg="#16A34A")
            self._update_single_tip(
                "🎉 ĐÃ HOÀN TẤT TẢI VĂN BẢN:",
                "✅ Quá trình tải đã thành công! Bạn có thể bấm [Mở thư mục tải] hoặc [Xem Excel tổng hợp] để xem kết quả, hoặc bấm [🔄 Làm lại từ đầu] để thực hiện tra cứu mới.",
                "#F0FDF4", "#166534"
            )

    def on_s_reset_flow(self):
        """Làm lại từ đầu cho Tab 1: xóa từ khóa, đặt lại quy trình các bước."""
        self.clear_search_fields()
        self._update_browser_status_ui()
        if self._safe_is_logged_in():
            self._set_single_step(2)
            self.set_status("Đã làm mới form tra cứu. Trình duyệt đã sẵn sàng cho lượt mới.", state="done")
        else:
            self._set_single_step(1)
            self.set_status("Đã làm mới form tra cứu. Bấm Bước 1 để mở Pop-up đăng nhập.", state="ready")
        try:
            self.txt_s_keyword.focus_set()
        except Exception:
            pass

    def _update_batch_tip(self, title, guide, bg_color, text_color):
        if hasattr(self, "card_b_tip") and hasattr(self, "lbl_b_tip_title") and hasattr(self, "lbl_b_tip_guide"):
            self.card_b_tip.config(bg=bg_color)
            self.lbl_b_tip_title.config(text=title, fg=text_color, bg=bg_color)
            self.lbl_b_tip_guide.config(text=guide, fg=text_color, bg=bg_color)

    def _set_batch_step(self, step_state, extra_info=None):
        """
        Quản lý luồng trạng thái 3 bước của Tab 2 (Quét theo dự án Excel):
        1: Bước 1 active (Cần chọn file Excel)
        2: Bước 1 completed, Bước 2 active (Đã có file Excel, cần nạp)
        '2_loading': Bước 2 processing
        3: Bước 1 completed, Bước 2 completed, Bước 3 active (Đã nạp X dự án, sẵn sàng quét)
        '3_scanning': Bước 3 processing
        '3_done': Bước 3 completed
        """
        if not hasattr(self, "card_b_step1"):
            return

        excel_path = self.txt_b_excel.get().strip() if hasattr(self, "txt_b_excel") else ""
        excel_name = os.path.basename(excel_path) if excel_path else "danh_sach.xlsx"

        if step_state == 1:
            self._update_card_visual(self.card_b_step1, "active",
                                    title="📂 Bước 1: Chọn file Excel dự án",
                                    desc="Bấm để chọn file Excel danh mục dự án",
                                    status_text="👉 BƯỚC NÀY")
            self._update_card_visual(self.card_b_step2, "pending",
                                    title="📋 Bước 2: Nạp danh sách dự án",
                                    desc="Đọc dữ liệu và hiển thị danh sách",
                                    status_text="Chờ Bước 1")
            self._update_card_visual(self.card_b_step3, "pending",
                                    title="🚀 Bước 3: Bắt đầu quét hàng loạt",
                                    desc="Tải trọn bộ văn bản các dự án",
                                    status_text="Chờ Bước 2")
            if hasattr(self, "lbl_b_arrow1"):
                self.lbl_b_arrow1.config(fg="#CBD5E1")
            if hasattr(self, "lbl_b_arrow2"):
                self.lbl_b_arrow2.config(fg="#CBD5E1")
            self._update_batch_tip(
                "💡 HƯỚNG DẪN BƯỚC 1:",
                "👉 Hãy nhấp vào ô [Bước 1: Chọn file Excel dự án] để chọn file chứa danh sách dự án cần quét (hoặc bấm 'Tạo file mẫu' bên dưới).",
                "#EFF6FF", "#1D4ED8"
            )

        elif step_state == 2:
            self._update_card_visual(self.card_b_step1, "completed",
                                    title="📂 Bước 1: File Excel sẵn sàng",
                                    desc=f"File: {excel_name}",
                                    status_text="✅ ĐÃ CHỌN")
            self._update_card_visual(self.card_b_step2, "active",
                                    title="📋 Bước 2: Nạp danh sách dự án",
                                    desc="Bấm để đọc các dự án từ file Excel",
                                    status_text="👉 BƯỚC TIẾP")
            self._update_card_visual(self.card_b_step3, "pending",
                                    title="🚀 Bước 3: Bắt đầu quét hàng loạt",
                                    desc="Tải trọn bộ văn bản các dự án",
                                    status_text="Chờ Bước 2")
            if hasattr(self, "lbl_b_arrow1"):
                self.lbl_b_arrow1.config(fg="#2563EB")
            if hasattr(self, "lbl_b_arrow2"):
                self.lbl_b_arrow2.config(fg="#CBD5E1")
            self._update_batch_tip(
                "💡 HƯỚNG DẪN BƯỚC 2:",
                f"👉 Đã chọn file '{excel_name}'. Hãy nhấp vào ô [Bước 2: Nạp danh sách dự án] để nạp dữ liệu vào bảng theo dõi.",
                "#EFF6FF", "#1D4ED8"
            )

        elif step_state == "2_loading":
            self._update_card_visual(self.card_b_step2, "processing",
                                    title="📋 Bước 2: Đang đọc file...",
                                    desc="Đang phân tích dữ liệu danh mục dự án",
                                    status_text="⏳ ĐANG ĐỌC...")
            self._update_batch_tip(
                "⏳ ĐANG NẠP DỰ ÁN:",
                "Đang xử lý dữ liệu từ file Excel... Vui lòng chờ.",
                "#FEFCE8", "#B45309"
            )

        elif step_state == 3:
            cnt = extra_info if extra_info is not None else len(getattr(self, "projects", []))
            self._update_card_visual(self.card_b_step1, "completed",
                                    title="📂 Bước 1: File Excel sẵn sàng",
                                    desc=f"File: {excel_name}",
                                    status_text="✅ ĐÃ CHỌN")
            self._update_card_visual(self.card_b_step2, "completed",
                                    title=f"📋 Bước 2: Đã nạp {cnt} dự án",
                                    desc=f"Đã sẵn sàng quét {cnt} dự án",
                                    status_text=f"✅ {cnt} DA")
            self._update_card_visual(self.card_b_step3, "active",
                                    title="🚀 Bước 3: Bắt đầu quét hàng loạt",
                                    desc=f"Bấm để quét và tải tự động {cnt} dự án",
                                    status_text="👉 BẤM ĐỂ QUÉT")
            if hasattr(self, "lbl_b_arrow1"):
                self.lbl_b_arrow1.config(fg="#16A34A")
            if hasattr(self, "lbl_b_arrow2"):
                self.lbl_b_arrow2.config(fg="#059669")
            self._update_batch_tip(
                f"🎉 ĐÃ NẠP {cnt} DỰ ÁN - SẴN SÀNG QUÉT:",
                f"👉 Bước 2 đã hoàn tất! Bấm ngay vào ô [Bước 3: Bắt đầu quét hàng loạt] để phần mềm lần lượt tìm kiếm, tải về và khử trùng văn bản của từng dự án.",
                "#ECFDF5", "#047857"
            )

        elif step_state == "3_scanning":
            self._update_card_visual(self.card_b_step3, "processing",
                                    title="🚀 Bước 3: Đang quét hàng loạt...",
                                    desc="Đang quét lần lượt các dự án...",
                                    status_text="⏳ ĐANG QUÉT...")
            if hasattr(self, "btn_b_stop"):
                self.btn_b_stop.config(state="normal")
            self._update_batch_tip(
                "⏳ ĐANG QUÉT DỰ ÁN HÀNG LOẠT:",
                "Hệ thống đang tiến hành quét và tải tài liệu cho từng dự án trong danh mục. Bấm 'Dừng' nếu muốn ngắt tiến trình.",
                "#FEFCE8", "#B45309"
            )

        elif step_state == "3_done":
            self._update_card_visual(self.card_b_step3, "completed",
                                    title="🚀 Bước 3: Đã quét xong toàn bộ!",
                                    desc="Đã hoàn tất quét tất cả các dự án",
                                    status_text="✅ HOÀN TẤT")
            if hasattr(self, "btn_b_stop"):
                self.btn_b_stop.config(state="disabled")
            if hasattr(self, "lbl_b_arrow2"):
                self.lbl_b_arrow2.config(fg="#16A34A")
            self._update_batch_tip(
                "🎉 HOÀN THÀNH QUÉT DỰ ÁN:",
                "✅ Đã kết thúc quá trình quét toàn bộ dự án! Bấm [Mở thư mục kết quả] hoặc [Xem Excel tổng hợp] để xem toàn bộ tài liệu đã tải.",
                "#F0FDF4", "#166534"
            )

    def on_b_reset_flow(self):
        """Đặt lại danh mục dự án và quy trình quét dự án."""
        if hasattr(self, "tree_proj"):
            for item in self.tree_proj.get_children():
                self.tree_proj.delete(item)
        self.projects = []
        if hasattr(self, "lbl_kpi_projects"):
            self.lbl_kpi_projects.config(text="📊 Danh mục: Đã làm mới | Chọn file Excel và bấm 'Nạp danh sách'")
        excel_path = self.txt_b_excel.get().strip() if hasattr(self, "txt_b_excel") else ""
        if excel_path and os.path.exists(excel_path):
            self._set_batch_step(2)
        else:
            self._set_batch_step(1)

    # -------------------------------------------------------------------------
    # TAB 1: TRA CỨU NHANH & TÌM KIẾM NÂNG CAO
    # -------------------------------------------------------------------------
    def _build_tab_single(self):
        page = tk.Frame(self.content_container, bg=self.COLOR_CARD_BG, padx=16, pady=12)
        self.pages["single"] = page

        # KHỐI TÌM KIẾM CHÍNH (Thiết kế phẳng, không bóng mờ, chuẩn /quanlydauthau)
        search_main_card = tk.Frame(page, bg=self.COLOR_CARD_BG, padx=16, pady=12)
        search_main_card.pack(fill="x", pady=(0, 10))

        top_lbl_frame = tk.Frame(search_main_card, bg=self.COLOR_CARD_BG)
        top_lbl_frame.pack(fill="x", pady=(0, 6))

        tk.Label(
            top_lbl_frame,
            text="🔍 NỘI DUNG / TRÍCH YẾU CẦN TRA CỨU TRÊN HỆ THỐNG:",
            font=(UI_FONT, 10, "bold"),
            fg=self.COLOR_HEADER_BG,
            bg=self.COLOR_CARD_BG
        ).pack(side="left")

        self.lbl_advanced_badge = tk.Label(
            top_lbl_frame,
            text="Bộ lọc nâng cao: Đang tắt",
            font=(UI_FONT, 8),
            fg=self.COLOR_TEXT_MUTED,
            bg=self.COLOR_CARD_BG
        )
        self.lbl_advanced_badge.pack(side="right")

        input_row = tk.Frame(search_main_card, bg=self.COLOR_CARD_BG)
        input_row.pack(fill="x", pady=(0, 6))

        self.txt_s_keyword = ttk.Entry(input_row, font=(UI_FONT, 10))
        self.txt_s_keyword.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))
        self.txt_s_keyword.bind("<Return>", lambda e: self.on_s_check_count())
        self.txt_s_keyword.bind("<KeyRelease>", self._on_single_criteria_changed)

        self.btn_toggle_adv = ttk.Button(
            input_row,
            text="⚙️ Tìm kiếm nâng cao ▾",
            style="Secondary.TButton",
            command=self.toggle_advanced_search
        )
        self.btn_toggle_adv.pack(side="left", padx=4)

        ttk.Button(
            input_row,
            text="✖ Xóa",
            style="Secondary.TButton",
            command=self.clear_search_fields
        ).pack(side="left", padx=(4, 0))

        # KHUNG TÌM KIẾM NÂNG CAO
        self.adv_search_frame = tk.Frame(
            search_main_card,
            bg="#F8FAFC",
            padx=14,
            pady=10
        )

        adv_grid = tk.Frame(self.adv_search_frame, bg="#F8FAFC")
        adv_grid.pack(fill="x")

        tk.Label(adv_grid, text="Số ký hiệu văn bản:", font=(UI_FONT, 9, "bold"), fg="#334155", bg="#F8FAFC").grid(row=0, column=0, sticky="w", pady=4)
        self.txt_s_number = ttk.Entry(adv_grid, width=28)
        self.txt_s_number.grid(row=0, column=1, sticky="w", padx=(6, 20), pady=4)
        self.txt_s_number.bind("<KeyRelease>", self._on_single_criteria_changed)

        tk.Label(adv_grid, text="Cơ quan ban hành:", font=(UI_FONT, 9, "bold"), fg="#334155", bg="#F8FAFC").grid(row=0, column=2, sticky="w", pady=4)
        common_agencies = [
            "",
            "Sở Xây dựng",
            "Sở Tài chính",
            "UBND thành phố Hà Nội",
            "Văn phòng UBND thành phố Hà Nội",
            "Sở Quy hoạch - Kiến trúc",
            "Sở Kế hoạch và Đầu tư",
            "Sở Tài nguyên và Môi trường",
            "Sở Giao thông vận tải",
            "Sở Nông nghiệp và Môi trường",
            "Sở Công Thương",
            "Sở Thông tin và Truyền thông",
            "Sở Giáo dục và Đào tạo",
            "Sở Y tế",
            "Sở Tư pháp",
            "Sở Khoa học và Công nghệ",
            "Cục Thuế thành phố Hà Nội",
            "Hội đồng nhân dân thành phố Hà Nội",
        ]
        self.txt_s_agency = ttk.Combobox(adv_grid, width=30, values=common_agencies)
        self.txt_s_agency.grid(row=0, column=3, sticky="we", padx=(6, 0), pady=4)
        self.txt_s_agency.bind("<KeyRelease>", self._on_single_criteria_changed)
        self.txt_s_agency.bind("<<ComboboxSelected>>", self._on_single_criteria_changed)

        tk.Label(adv_grid, text="Từ ngày (dd/mm/yyyy):", font=(UI_FONT, 9, "bold"), fg="#334155", bg="#F8FAFC").grid(row=1, column=0, sticky="w", pady=4)
        self.txt_s_from = ttk.Entry(adv_grid, width=28)
        self.txt_s_from.grid(row=1, column=1, sticky="w", padx=(6, 20), pady=4)
        self.txt_s_from.bind("<KeyRelease>", self._on_single_criteria_changed)

        tk.Label(adv_grid, text="Đến ngày (dd/mm/yyyy):", font=(UI_FONT, 9, "bold"), fg="#334155", bg="#F8FAFC").grid(row=1, column=2, sticky="w", pady=4)
        self.txt_s_to = ttk.Entry(adv_grid, width=32)
        self.txt_s_to.grid(row=1, column=3, sticky="we", padx=(6, 0), pady=4)
        self.txt_s_to.bind("<KeyRelease>", self._on_single_criteria_changed)

        adv_grid.columnconfigure(1, weight=1)
        adv_grid.columnconfigure(3, weight=1)

        # KHỐI CẤU HÌNH LƯU & TÙY BIẾN ĐỊNH DẠNG FILE TẢI (Luôn hiển thị)
        opt_card = ttk.LabelFrame(page, text="  📁 Thư mục lưu & Tùy biến định dạng file tải  ", padding=12)
        opt_card.pack(fill="x", pady=(0, 10))

        opt_grid = tk.Frame(opt_card, bg=self.COLOR_CARD_BG)
        opt_grid.pack(fill="x")

        # 1. Chọn thư mục lưu
        tk.Label(opt_grid, text="Thư mục lưu file:", font=(UI_FONT, 9, "bold"), fg="#334155", bg=self.COLOR_CARD_BG).grid(row=0, column=0, sticky="w", pady=5)
        self.txt_s_out = ttk.Entry(opt_grid, width=46)
        default_dir = self.settings.get("output", {}).get("base_dir", os.path.join(self.app_dir, "downloads"))
        self.txt_s_out.insert(0, default_dir)
        self.txt_s_out.grid(row=0, column=1, sticky="we", padx=(8, 8), pady=5)

        btn_box_folder = tk.Frame(opt_grid, bg=self.COLOR_CARD_BG)
        btn_box_folder.grid(row=0, column=2, sticky="w", pady=5)
        ttk.Button(
            btn_box_folder,
            text="📂 Chọn thư mục...",
            style="Secondary.TButton",
            command=lambda: self._choose_directory(self.txt_s_out)
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            btn_box_folder,
            text="📁 Mở thư mục",
            style="Secondary.TButton",
            command=lambda: self._open_folder(self.txt_s_out.get())
        ).pack(side="left")

        # 2. Tùy biến định dạng tên file
        tk.Label(opt_grid, text="Định dạng tên file:", font=(UI_FONT, 9, "bold"), fg="#334155", bg=self.COLOR_CARD_BG).grid(row=1, column=0, sticky="w", pady=5)
        
        format_options = [
            "[Mặc định] {ngay}_{loai_vb}_{so_kh}_{co_quan}_{tom_tat}",
            "[Gọn gàng] {ngay}_{loai_vb}_{so_kh}_{tom_tat}",
            "[Trích yếu gốc] {ngay}_{loai_vb}_{so_kh}_{co_quan}_{trich_yeu}",
            "[Số hiệu + Tóm tắt] {so_kh}_{tom_tat}",
            "[Nguyên bản] {ten_goc}"
        ]
        self.cbo_s_naming_format = ttk.Combobox(opt_grid, values=format_options, width=44)
        self.cbo_s_naming_format.set(format_options[0])
        self.cbo_s_naming_format.grid(row=1, column=1, sticky="we", padx=(8, 8), pady=5)

        lbl_fmt_hint = tk.Label(
            opt_grid,
            text="💡 Biến: {ngay}, {so_kh}, {loai_vb}, {co_quan}, {tom_tat}, {trich_yeu}, {ten_goc}",
            font=(UI_FONT, 8),
            fg="#64748B",
            bg=self.COLOR_CARD_BG
        )
        lbl_fmt_hint.grid(row=1, column=2, sticky="w", pady=5)

        # 3. Tùy chọn sử dụng AI tóm tắt văn bản
        tk.Label(opt_grid, text="Trí tuệ nhân tạo (AI):", font=(UI_FONT, 9, "bold"), fg="#334155", bg=self.COLOR_CARD_BG).grid(row=2, column=0, sticky="w", pady=5)
        
        ai_check_frame = tk.Frame(opt_grid, bg=self.COLOR_CARD_BG)
        ai_check_frame.grid(row=2, column=1, columnspan=2, sticky="w", padx=(8, 0), pady=5)

        self.var_s_use_ai = tk.BooleanVar(value=True)
        chk_use_ai = ttk.Checkbutton(
            ai_check_frame,
            text="✨ Sử dụng Trí tuệ Nhân tạo (Gemini AI) để tóm tắt cốt lõi vào tên file",
            variable=self.var_s_use_ai
        )
        chk_use_ai.pack(side="left")

        lbl_ai_hint = tk.Label(
            ai_check_frame,
            text=" (Bỏ chọn để tải nhanh bằng thuật toán rút gọn trích yếu offline, không tốn token)",
            font=(UI_FONT, 8, "italic"),
            fg="#64748B",
            bg=self.COLOR_CARD_BG
        )
        lbl_ai_hint.pack(side="left", padx=(4, 0))

        opt_grid.columnconfigure(1, weight=1)

        # KHỐI QUY TRÌNH THỰC HIỆN 3 BƯỚC CHUẨN HÓA (STEPPER PIPELINE)
        box_actions = ttk.LabelFrame(page, text="  Quy trình thao tác tra cứu & tải dữ liệu (3 Bước chuẩn hóa)  ", padding=10)
        box_actions.pack(fill="x", pady=(0, 10))

        # Hàng 3 thẻ bước thao tác kết nối bằng mũi tên
        stepper_row = tk.Frame(box_actions, bg=self.COLOR_CARD_BG)
        stepper_row.pack(fill="x", pady=(2, 8))

        self.card_s_step1 = self._create_step_card(
            parent=stepper_row,
            step_num=1,
            default_title="🌐 Bước 1: Mở QLVB & Đăng nhập",
            default_desc="Bấm để mở trình duyệt và đăng nhập tài khoản",
            on_click=self.on_s_open_browser
        )
        self.card_s_step1["frame"].grid(row=0, column=0, sticky="nsew", padx=(0, 4))

        self.lbl_s_arrow1 = tk.Label(
            stepper_row,
            text="➔",
            font=(UI_FONT, 16, "bold"),
            fg="#CBD5E1",
            bg=self.COLOR_CARD_BG
        )
        self.lbl_s_arrow1.grid(row=0, column=1, padx=4)

        self.card_s_step2 = self._create_step_card(
            parent=stepper_row,
            step_num=2,
            default_title="🔍 Bước 2: Chọn thư mục & Đối chiếu",
            default_desc="Chọn thư mục lưu và kiểm tra văn bản đã có / mới",
            on_click=self.on_s_check_count
        )
        self.card_s_step2["frame"].grid(row=0, column=2, sticky="nsew", padx=4)

        self.lbl_s_arrow2 = tk.Label(
            stepper_row,
            text="➔",
            font=(UI_FONT, 16, "bold"),
            fg="#CBD5E1",
            bg=self.COLOR_CARD_BG
        )
        self.lbl_s_arrow2.grid(row=0, column=3, padx=4)

        self.card_s_step3 = self._create_step_card(
            parent=stepper_row,
            step_num=3,
            default_title="🚀 Bước 3: Bắt đầu tải ngay",
            default_desc="Tải trọn bộ văn bản, khử trùng & xuất báo cáo",
            on_click=self.on_s_start_download
        )
        self.card_s_step3["frame"].grid(row=0, column=4, sticky="nsew", padx=(4, 0))

        stepper_row.columnconfigure(0, weight=1)
        stepper_row.columnconfigure(2, weight=1)
        stepper_row.columnconfigure(4, weight=1)

        # Thanh công cụ phụ trợ (Dừng, Làm lại từ đầu, Mở Excel, Mở Thư mục)
        act_toolbar = tk.Frame(box_actions, bg=self.COLOR_CARD_BG)
        act_toolbar.pack(fill="x", pady=(4, 2))

        self.btn_s_reset_flow = ttk.Button(
            act_toolbar,
            text="🔄 Làm lại từ đầu",
            command=self.on_s_reset_flow,
            style="Secondary.TButton"
        )
        self.btn_s_reset_flow.pack(side="left", padx=(0, 8))

        self.btn_s_stop = ttk.Button(
            act_toolbar,
            text="⏹ Dừng",
            command=self.on_stop,
            state="disabled",
            style="Danger.TButton"
        )
        self.btn_s_stop.pack(side="left", padx=8)

        ttk.Button(
            act_toolbar,
            text="📊 Xem Excel tổng hợp",
            style="Secondary.TButton",
            command=lambda: self._open_report(self.txt_s_out.get())
        ).pack(side="right", padx=(8, 0))

        ttk.Button(
            act_toolbar,
            text="📁 Mở thư mục tải",
            style="Secondary.TButton",
            command=lambda: self._open_folder(self.txt_s_out.get())
        ).pack(side="right", padx=8)

        # Proxy tương thích ngược cho các lệnh gọi cũ
        self.btn_s_browser = ActionProxy(1)
        self.btn_s_check = ActionProxy(2)
        self.btn_s_start = ActionProxy(3)

        # KHỐI HƯỚNG DẪN THỰC HIỆN TỪNG BƯỚC (DÂY CHUYỀN TRỰC QUAN)
        self.card_s_tip = tk.Frame(
            page,
            bg=self.COLOR_BLUE_BG,
            padx=14,
            pady=10
        )
        self.card_s_tip.pack(fill="x")

        self.lbl_s_tip_title = tk.Label(
            self.card_s_tip,
            text="💡 HƯỚNG DẪN BƯỚC HIỆN TẠI:",
            font=(UI_FONT, 9, "bold"),
            fg=self.COLOR_BLUE_TEXT,
            bg=self.COLOR_BLUE_BG
        )
        self.lbl_s_tip_title.pack(anchor="w", pady=(0, 2))

        self.lbl_s_tip_guide = tk.Label(
            self.card_s_tip,
            text="",
            font=(UI_FONT, 9),
            fg="#1E3A8A",
            bg=self.COLOR_BLUE_BG,
            justify="left",
            wraplength=950
        )
        self.lbl_s_tip_guide.pack(anchor="w")

        # Khởi tạo trạng thái ban đầu của quy trình Tab 1
        self._set_single_step(1)

    def toggle_advanced_search(self):
        if self.is_advanced_search_open:
            self.adv_search_frame.pack_forget()
            self.btn_toggle_adv.config(text="⚙️ Tìm kiếm nâng cao ▾")
            self.is_advanced_search_open = False
            self._update_adv_badge()
        else:
            self.adv_search_frame.pack(fill="x", pady=(6, 0))
            self.btn_toggle_adv.config(text="⚙️ Thu gọn nâng cao ▴")
            self.is_advanced_search_open = True
            self._update_adv_badge()

    def _update_adv_badge(self):
        has_adv = bool(
            self.txt_s_number.get().strip() or
            self.txt_s_agency.get().strip() or
            self.txt_s_from.get().strip() or
            self.txt_s_to.get().strip()
        )
        if has_adv:
            self.lbl_advanced_badge.config(text="● Bộ lọc nâng cao: ĐANG ÁP DỤNG", fg="#059669")
        else:
            self.lbl_advanced_badge.config(text="Bộ lọc nâng cao: Trống", fg=self.COLOR_TEXT_MUTED)

    def _get_current_single_criteria(self):
        return (
            self.txt_s_keyword.get().strip(),
            self.txt_s_number.get().strip(),
            self.txt_s_agency.get().strip(),
            self.txt_s_from.get().strip(),
            self.txt_s_to.get().strip(),
        )

    def _on_single_criteria_changed(self, event=None):
        self._update_adv_badge()
        if self._last_checked_criteria is None:
            return
        if self._get_current_single_criteria() == self._last_checked_criteria:
            return
        self._last_checked_criteria = None
        self._last_checked_out_dir = ""
        self._last_checked_report = None
        self._last_selection_plan = None
        self._single_check_seq += 1
        if not (self.worker_thread and self.worker_thread.is_alive()):
            if self._safe_is_logged_in():
                self._set_single_step(2)
            else:
                self._set_single_step(1)

    def apply_cross_check_selection(self, plan: dict):
        """Lưu lựa chọn văn bản từ bảng đối chiếu Bước 2 và cập nhật thẻ Bước 3."""
        self._last_selection_plan = dict(plan) if isinstance(plan, dict) else None
        if isinstance(self._last_checked_report, dict):
            self._last_checked_report["selection_plan"] = self._last_selection_plan
            if not (self.worker_thread and self.worker_thread.is_alive()) and self._last_checked_criteria is not None:
                self._set_single_step(3, extra_info=self._last_checked_report)

    def clear_search_fields(self):
        self._last_checked_criteria = None
        self._last_checked_out_dir = ""
        self._last_checked_report = None
        self._last_selection_plan = None
        self._single_check_seq += 1
        self.txt_s_keyword.delete(0, "end")
        self.txt_s_number.delete(0, "end")
        self.txt_s_agency.delete(0, "end")
        self.txt_s_from.delete(0, "end")
        self.txt_s_to.delete(0, "end")
        self._update_adv_badge()
        self._update_browser_status_ui()
        if self._safe_is_logged_in():
            self._set_single_step(2)
        else:
            self._set_single_step(1)
        try:
            self.txt_s_keyword.focus_set()
        except Exception:
            pass

    # -------------------------------------------------------------------------
    # TAB 2: QUÉT THEO DỰ ÁN EXCEL
    # -------------------------------------------------------------------------
    def _build_tab_batch(self):
        page = tk.Frame(self.content_container, bg=self.COLOR_CARD_BG, padx=16, pady=12)
        self.pages["batch"] = page

        box_src = ttk.LabelFrame(page, text="  Cấu hình nguồn danh mục dự án & thư mục lưu trữ  ", padding=12)
        box_src.pack(fill="x", pady=(0, 10))

        ttk.Label(box_src, text="File Excel danh mục dự án:", style="FormLabel.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        self.txt_b_excel = ttk.Entry(box_src, width=58)
        default_excel = os.path.join(self.app_dir, "danh_sach_du_an_mau.xlsx")
        self.txt_b_excel.insert(0, default_excel)
        self.txt_b_excel.grid(row=0, column=1, sticky="we", padx=(8, 8), pady=4)

        ttk.Button(box_src, text="📂 Chọn file...", style="Secondary.TButton",
                   command=self.on_choose_excel).grid(row=0, column=2, padx=4, pady=4)
        ttk.Button(box_src, text="📄 Tạo file mẫu", style="Secondary.TButton",
                   command=self.on_make_sample).grid(row=0, column=3, padx=(4, 0), pady=4)

        ttk.Label(box_src, text="Thư mục gốc lưu trữ:", style="FormLabel.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        self.txt_b_out = ttk.Entry(box_src, width=58)
        default_dir = self.settings.get("output", {}).get("base_dir", os.path.join(self.app_dir, "downloads"))
        self.txt_b_out.insert(0, default_dir)
        self.txt_b_out.grid(row=1, column=1, sticky="we", padx=(8, 8), pady=4)

        ttk.Button(box_src, text="📂 Chọn thư mục...", style="Secondary.TButton",
                   command=lambda: self._choose_directory(self.txt_b_out)).grid(row=1, column=2, padx=4, pady=4)

        box_src.columnconfigure(1, weight=1)

        # KHỐI QUY TRÌNH QUÉT DỰ ÁN 3 BƯỚC CHUẨN HÓA (STEPPER PIPELINE)
        box_b_actions = ttk.LabelFrame(page, text="  Quy trình quét dự án 3 bước chuẩn hóa  ", padding=10)
        box_b_actions.pack(fill="x", pady=(0, 10))

        b_stepper_row = tk.Frame(box_b_actions, bg=self.COLOR_CARD_BG)
        b_stepper_row.pack(fill="x", pady=(2, 8))

        self.card_b_step1 = self._create_step_card(
            parent=b_stepper_row,
            step_num=1,
            default_title="📂 Bước 1: Chọn file Excel dự án",
            default_desc="Bấm để chọn file danh mục dự án cần quét",
            on_click=self.on_choose_excel
        )
        self.card_b_step1["frame"].grid(row=0, column=0, sticky="nsew", padx=(0, 4))

        self.lbl_b_arrow1 = tk.Label(
            b_stepper_row,
            text="➔",
            font=(UI_FONT, 16, "bold"),
            fg="#CBD5E1",
            bg=self.COLOR_CARD_BG
        )
        self.lbl_b_arrow1.grid(row=0, column=1, padx=4)

        self.card_b_step2 = self._create_step_card(
            parent=b_stepper_row,
            step_num=2,
            default_title="📋 Bước 2: Nạp danh sách dự án",
            default_desc="Bấm để đọc dữ liệu dự án từ file Excel",
            on_click=self.on_load_projects
        )
        self.card_b_step2["frame"].grid(row=0, column=2, sticky="nsew", padx=4)

        self.lbl_b_arrow2 = tk.Label(
            b_stepper_row,
            text="➔",
            font=(UI_FONT, 16, "bold"),
            fg="#CBD5E1",
            bg=self.COLOR_CARD_BG
        )
        self.lbl_b_arrow2.grid(row=0, column=3, padx=4)

        self.card_b_step3 = self._create_step_card(
            parent=b_stepper_row,
            step_num=3,
            default_title="🚀 Bước 3: Bắt đầu quét hàng loạt",
            default_desc="Quét tự động và tải trọn bộ văn bản dự án",
            on_click=self.on_b_start
        )
        self.card_b_step3["frame"].grid(row=0, column=4, sticky="nsew", padx=(4, 0))

        b_stepper_row.columnconfigure(0, weight=1)
        b_stepper_row.columnconfigure(2, weight=1)
        b_stepper_row.columnconfigure(4, weight=1)

        b_act_toolbar = tk.Frame(box_b_actions, bg=self.COLOR_CARD_BG)
        b_act_toolbar.pack(fill="x", pady=(4, 2))

        self.btn_b_reset = ttk.Button(
            b_act_toolbar,
            text="🔄 Làm lại danh sách",
            command=self.on_b_reset_flow,
            style="Secondary.TButton"
        )
        self.btn_b_reset.pack(side="left", padx=(0, 8))

        self.btn_b_stop = ttk.Button(
            b_act_toolbar,
            text="⏹ Dừng",
            command=self.on_stop,
            state="disabled",
            style="Danger.TButton"
        )
        self.btn_b_stop.pack(side="left", padx=8)

        ttk.Button(
            b_act_toolbar,
            text="📊 Xem Excel tổng hợp",
            style="Secondary.TButton",
            command=lambda: self._open_report(self.txt_b_out.get())
        ).pack(side="right", padx=(8, 0))

        ttk.Button(
            b_act_toolbar,
            text="📁 Mở thư mục kết quả",
            style="Secondary.TButton",
            command=lambda: self._open_folder(self.txt_b_out.get())
        ).pack(side="right", padx=8)

        # Proxy tương thích ngược
        self.btn_b_load = ActionProxy(2)
        self.btn_b_start = ActionProxy(3)

        # KHỐI HƯỚNG DẪN THỰC HIỆN TỪNG BƯỚC CHO TAB 2
        self.card_b_tip = tk.Frame(
            page,
            bg=self.COLOR_BLUE_BG,
            padx=14,
            pady=10
        )
        self.card_b_tip.pack(fill="x", pady=(0, 8))

        self.lbl_b_tip_title = tk.Label(
            self.card_b_tip,
            text="💡 HƯỚNG DẪN BƯỚC HIỆN TẠI:",
            font=(UI_FONT, 9, "bold"),
            fg=self.COLOR_BLUE_TEXT,
            bg=self.COLOR_BLUE_BG
        )
        self.lbl_b_tip_title.pack(anchor="w", pady=(0, 2))

        self.lbl_b_tip_guide = tk.Label(
            self.card_b_tip,
            text="",
            font=(UI_FONT, 9),
            fg="#1E3A8A",
            bg=self.COLOR_BLUE_BG,
            justify="left",
            wraplength=950
        )
        self.lbl_b_tip_guide.pack(anchor="w")

        # Khởi tạo trạng thái ban đầu cho Tab 2
        if os.path.exists(default_excel):
            self._set_batch_step(2)
        else:
            self._set_batch_step(1)

        kpi_frame = tk.Frame(page, bg="#F8FAFC", padx=12, pady=6)
        kpi_frame.pack(fill="x", pady=(0, 8))

        self.lbl_kpi_projects = tk.Label(
            kpi_frame,
            text="📊 Danh mục: Chưa nạp dữ liệu | Nhấn 'Nạp danh sách dự án' để bắt đầu",
            font=(UI_FONT, 9, "bold"),
            fg=self.COLOR_TEXT_PRIMARY,
            bg="#F8FAFC"
        )
        self.lbl_kpi_projects.pack(side="left")

        tree_frame = tk.Frame(page, bg=self.COLOR_CARD_BG)
        tree_frame.pack(fill="both", expand=True)

        cols = ("id", "name", "keywords", "from_date", "to_date", "status")
        self.tree_proj = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="extended")
        self.tree_proj.heading("id", text="Mã DA")
        self.tree_proj.heading("name", text="Tên dự án đầu tư")
        self.tree_proj.heading("keywords", text="Từ khóa tìm kiếm trên QLVB")
        self.tree_proj.heading("from_date", text="Từ ngày")
        self.tree_proj.heading("to_date", text="Đến ngày")
        self.tree_proj.heading("status", text="Trạng thái")

        self.tree_proj.column("id", width=85, anchor="center")
        self.tree_proj.column("name", width=260)
        self.tree_proj.column("keywords", width=420)
        self.tree_proj.column("from_date", width=95, anchor="center")
        self.tree_proj.column("to_date", width=95, anchor="center")
        self.tree_proj.column("status", width=110, anchor="center")

        self.tree_proj.tag_configure("oddrow", background="#F8FAFC")
        self.tree_proj.tag_configure("evenrow", background="#FFFFFF")

        proj_scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree_proj.yview)
        self.tree_proj.configure(yscrollcommand=proj_scroll.set)
        self.tree_proj.pack(side="left", fill="both", expand=True)
        proj_scroll.pack(side="right", fill="y")

    # -------------------------------------------------------------------------
    # TAB 3: LỊCH SỬ & KHO VĂN BẢN
    # -------------------------------------------------------------------------
    def _build_tab_history(self):
        page = tk.Frame(self.content_container, bg=self.COLOR_CARD_BG, padx=16, pady=12)
        self.pages["history"] = page

        box_filter = tk.Frame(page, bg="#F8FAFC", padx=12, pady=8)
        box_filter.pack(fill="x", pady=(0, 8))

        tk.Label(box_filter, text="🔍 Tìm trong kho:", font=(UI_FONT, 9, "bold"),
                 fg=self.COLOR_TEXT_PRIMARY, bg="#F8FAFC").pack(side="left", padx=(0, 6))

        self.txt_h_filter = ttk.Entry(box_filter, width=42)
        self.txt_h_filter.pack(side="left", padx=6)
        self.txt_h_filter.bind("<Return>", lambda e: self.on_h_refresh())

        ttk.Button(box_filter, text="Lọc dữ liệu", style="Primary.TButton",
                   command=self.on_h_refresh).pack(side="left", padx=6)

        ttk.Button(box_filter, text="🔄 Làm mới", style="Secondary.TButton",
                   command=self.on_h_refresh).pack(side="left", padx=6)

        ttk.Button(box_filter, text="✖ Xóa lọc", style="Secondary.TButton",
                   command=self.on_h_clear_filter).pack(side="left", padx=6)

        self.lbl_h_count = tk.Label(box_filter, text="Số lượng: 0 văn bản",
                                    font=(UI_FONT, 9), fg=self.COLOR_TEXT_MUTED, bg="#F8FAFC")
        self.lbl_h_count.pack(side="right", padx=6)

        paned = tk.PanedWindow(page, orient="vertical", bg=self.COLOR_CARD_BG, sashwidth=6, sashrelief="flat")
        paned.pack(fill="both", expand=True)

        top_pane = tk.Frame(paned, bg=self.COLOR_CARD_BG)
        paned.add(top_pane, minsize=160, height=240)

        cols = ("so_kh", "ngay", "loai", "co_quan", "projects", "file_name", "date_added")
        self.tree_hist = ttk.Treeview(top_pane, columns=cols, show="headings", selectmode="browse")
        self.tree_hist.heading("so_kh", text="Số ký hiệu")
        self.tree_hist.heading("ngay", text="Ngày BH")
        self.tree_hist.heading("loai", text="Loại VB")
        self.tree_hist.heading("co_quan", text="Cơ quan ban hành")
        self.tree_hist.heading("projects", text="Dự án liên quan")
        self.tree_hist.heading("file_name", text="Tên file chính")
        self.tree_hist.heading("date_added", text="Ngày tải về")

        self.tree_hist.column("so_kh", width=140)
        self.tree_hist.column("ngay", width=95, anchor="center")
        self.tree_hist.column("loai", width=110)
        self.tree_hist.column("co_quan", width=140)
        self.tree_hist.column("projects", width=220)
        self.tree_hist.column("file_name", width=240)
        self.tree_hist.column("date_added", width=120, anchor="center")

        self.tree_hist.tag_configure("oddrow", background="#F8FAFC")
        self.tree_hist.tag_configure("evenrow", background="#FFFFFF")

        h_scroll = ttk.Scrollbar(top_pane, orient="vertical", command=self.tree_hist.yview)
        self.tree_hist.configure(yscrollcommand=h_scroll.set)
        self.tree_hist.pack(side="left", fill="both", expand=True)
        h_scroll.pack(side="right", fill="y")

        self.tree_hist.bind("<Double-1>", lambda e: self.on_h_open_file())
        self.tree_hist.bind("<<TreeviewSelect>>", self.on_h_select_item)

        self.detail_pane = tk.Frame(
            paned,
            bg=self.COLOR_AMBER_BG,
            padx=14,
            pady=10
        )
        paned.add(self.detail_pane, minsize=160, height=220)

        card_header = tk.Frame(self.detail_pane, bg=self.COLOR_AMBER_BG)
        card_header.pack(fill="x", pady=(0, 6))

        self.lbl_detail_title = tk.Label(
            card_header,
            text="💡 Chọn một văn bản từ danh sách phía trên để xem toàn văn trích yếu & tóm tắt AI",
            font=(UI_FONT, 10, "bold"),
            fg=self.COLOR_AMBER_TEXT,
            bg=self.COLOR_AMBER_BG
        )
        self.lbl_detail_title.pack(side="left")

        self.btn_detail_open_file = ttk.Button(card_header, text="📄 Mở file chính",
                                               command=self.on_h_open_file, style="Primary.TButton")
        self.btn_detail_open_file.pack(side="right", padx=(6, 0))

        self.btn_detail_open_folder = ttk.Button(card_header, text="📁 Mở thư mục",
                                                 command=self.on_h_open_parent_folder, style="Secondary.TButton")
        self.btn_detail_open_folder.pack(side="right", padx=6)

        self.btn_detail_copy = ttk.Button(card_header, text="📋 Sao chép tóm tắt",
                                          command=self.on_h_copy_summary, style="Secondary.TButton")
        self.btn_detail_copy.pack(side="right", padx=6)

        self.txt_detail_summary = scrolledtext.ScrolledText(
            self.detail_pane,
            wrap="word",
            height=6,
            font=(UI_FONT, 9),
            bg="#FFFFFF",
            fg="#0F172A",
            relief="flat",
            bd=0
        )
        self.txt_detail_summary.pack(fill="both", expand=True, pady=(0, 6))
        self.txt_detail_summary.insert("1.0", "(Chưa có văn bản nào được chọn)")
        self.txt_detail_summary.config(state="disabled")

        self.lbl_detail_meta = tk.Label(
            self.detail_pane,
            text="Đường dẫn file: -",
            font=(UI_FONT, 8),
            fg="#78350F",
            bg=self.COLOR_AMBER_BG,
            anchor="w"
        )
        self.lbl_detail_meta.pack(fill="x")

        self._history_cache = {}

    # -------------------------------------------------------------------------
    # TAB 4: CÀI ĐẶT & CẤU HÌNH
    # -------------------------------------------------------------------------
    def _build_tab_settings(self):
        page = tk.Frame(self.content_container, bg=self.COLOR_CARD_BG, padx=16, pady=12)
        self.pages["settings"] = page

        ai_box = ttk.LabelFrame(page, text="  Cấu hình Trí tuệ Nhân tạo Gemini AI (Tóm tắt cốt lõi)  ", padding=14)
        ai_box.pack(fill="x", pady=(0, 12))

        ai_cfg = self.settings.get("ai", {})

        ttk.Label(ai_box, text="Gemini API Key:", style="FormLabel.TLabel").grid(row=0, column=0, sticky="w", pady=6)
        self.txt_set_apikey = ttk.Entry(ai_box, width=48, show="*")
        saved_key = ai_cfg.get("api_key") or os.environ.get("GEMINI_API_KEY", "")
        self.txt_set_apikey.insert(0, saved_key)
        self.txt_set_apikey.grid(row=0, column=1, sticky="w", padx=(8, 8), pady=6)

        self.var_show_key = tk.BooleanVar(value=False)
        ttk.Checkbutton(ai_box, text="Hiện Key", variable=self.var_show_key,
                        command=self._toggle_show_key).grid(row=0, column=2, padx=4, pady=6)
        self.btn_test_gemini = ttk.Button(ai_box, text="⚡ Kiểm tra kết nối API", style="Secondary.TButton",
                                           command=self.on_test_gemini)
        self.btn_test_gemini.grid(row=0, column=3, padx=(8, 0), pady=6)

        # Hàng hướng dẫn & đường dẫn lấy API Key miễn phí
        guide_frame = tk.Frame(ai_box, bg=self.COLOR_CARD_BG)
        guide_frame.grid(row=1, column=1, columnspan=3, sticky="w", padx=(8, 0), pady=(0, 8))

        lbl_guide_badge = tk.Label(
            guide_frame,
            text="💡 HƯỚNG DẪN:",
            font=(UI_FONT, 8, "bold"),
            fg="#B45309",
            bg="#FEF3C7",
            padx=5,
            pady=2,
            relief="flat"
        )
        lbl_guide_badge.pack(side="left", padx=(0, 6))

        lbl_guide_text = tk.Label(
            guide_frame,
            text="Đăng nhập tài khoản Google > Bấm 'Create API key' > Dán vào ô trên.",
            font=(UI_FONT, 8),
            fg="#4B5563",
            bg=self.COLOR_CARD_BG
        )
        lbl_guide_text.pack(side="left", padx=(0, 6))

        lbl_link = tk.Label(
            guide_frame,
            text="aistudio.google.com/app/apikey",
            font=(UI_FONT, 8, "underline bold"),
            fg="#1D4ED8",
            bg=self.COLOR_CARD_BG,
            cursor="hand2"
        )
        lbl_link.pack(side="left", padx=(0, 6))
        lbl_link.bind("<Button-1>", lambda e: webbrowser.open("https://aistudio.google.com/app/apikey"))

        btn_get_key = ttk.Button(
            guide_frame,
            text="🌐 Mở trang lấy Key",
            style="Secondary.TButton",
            command=lambda: webbrowser.open("https://aistudio.google.com/app/apikey")
        )
        btn_get_key.pack(side="left")

        ttk.Label(ai_box, text="Mô hình Gemini:", style="FormLabel.TLabel").grid(row=2, column=0, sticky="w", pady=6)
        self.cbo_model = ttk.Combobox(
            ai_box,
            values=["gemini-3.8-flash", "gemini-3.8-flash-lite", "gemini-3.8-pro", "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"],
            width=28,
            state="readonly"
        )
        saved_model = ai_cfg.get("model", "gemini-3.8-flash")
        if saved_model not in ["gemini-3.8-flash", "gemini-3.8-flash-lite", "gemini-3.8-pro", "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]:
            saved_model = "gemini-3.8-flash"
        self.cbo_model.set(saved_model)
        self.cbo_model.grid(row=2, column=1, sticky="w", padx=(8, 8), pady=6)

        ttk.Label(ai_box, text="Chế độ phân tích:", style="FormLabel.TLabel").grid(row=3, column=0, sticky="w", pady=6)
        self.var_ai_mode = tk.StringVar(value=ai_cfg.get("mode", "full"))
        mode_frame = tk.Frame(ai_box, bg=self.COLOR_CARD_BG)
        mode_frame.grid(row=3, column=1, columnspan=3, sticky="w", padx=(8, 0), pady=6)
        ttk.Radiobutton(mode_frame, text="Đầy đủ (Đọc trích yếu + trang đầu PDF scan)",
                        variable=self.var_ai_mode, value="full").pack(side="left", padx=(0, 12))
        ttk.Radiobutton(mode_frame, text="Chỉ trích yếu (Tiết kiệm Token)",
                        variable=self.var_ai_mode, value="metadata_only").pack(side="left", padx=12)
        ttk.Radiobutton(mode_frame, text="Tắt AI (Dùng bộ quy tắc offline)",
                        variable=self.var_ai_mode, value="off").pack(side="left", padx=12)

        br_box = ttk.LabelFrame(page, text="  Cấu hình Trình duyệt Tự động hóa Playwright  ", padding=14)
        br_box.pack(fill="x", pady=(0, 12))

        br_cfg = self.settings.get("browser", {})
        ttk.Label(br_box, text="Kênh trình duyệt:", style="FormLabel.TLabel").grid(row=0, column=0, sticky="w", pady=6)
        self.var_channel = tk.StringVar(value=br_cfg.get("channel", "chrome"))
        ch_frame = tk.Frame(br_box, bg=self.COLOR_CARD_BG)
        ch_frame.grid(row=0, column=1, sticky="w", padx=(8, 0), pady=6)
        ttk.Radiobutton(ch_frame, text="Google Chrome (Khuyên dùng)",
                        variable=self.var_channel, value="chrome").pack(side="left", padx=(0, 14))
        ttk.Radiobutton(ch_frame, text="Microsoft Edge",
                        variable=self.var_channel, value="msedge").pack(side="left", padx=14)

        tip_profile = tk.Label(
            br_box,
            text="💡 Ghi chú hồ sơ: Đăng nhập được lưu riêng tại ~/.qlvb_project_profile. "
                 "Bạn chỉ cần đăng nhập và lưu mật khẩu trên Chrome 1 lần đầu, các lần sau hệ thống tự động ghi nhớ.",
            font=(UI_FONT, 8),
            fg="#475569",
            bg=self.COLOR_CARD_BG,
            justify="left"
        )
        tip_profile.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        dl_box = ttk.LabelFrame(page, text="  Quy tắc Tải & Lọc Văn bản  ", padding=14)
        dl_box.pack(fill="x", pady=(0, 14))

        dl_cfg = self.settings.get("download", {})
        self.var_require_date = tk.BooleanVar(value=dl_cfg.get("require_doc_date", True))
        chk_date = ttk.Checkbutton(
            dl_box,
            text="Chỉ tải các văn bản chính thức đã có đủ Số ký hiệu và Ngày tháng (Tự động bỏ qua văn bản dự thảo chưa ban hành)",
            variable=self.var_require_date
        )
        chk_date.pack(anchor="w", pady=4)

        sync_frame = tk.Frame(dl_box, bg=self.COLOR_CARD_BG)
        sync_frame.pack(fill="x", pady=(6, 2))
        ttk.Button(
            sync_frame,
            text="🔄 Quét & Đồng bộ tất cả Loại văn bản từ trang Tra cứu Web",
            style="Secondary.TButton",
            command=self.on_sync_doc_types
        ).pack(side="left")
        lbl_sync_hint = tk.Label(
            sync_frame,
            text=" (Mở Chrome QLVB và đăng nhập trước khi bấm)",
            font=(UI_FONT, 8, "italic"),
            fg="#64748B",
            bg=self.COLOR_CARD_BG
        )
        lbl_sync_hint.pack(side="left", padx=6)

        btn_save = ttk.Button(page, text="💾 Lưu và Áp dụng Cấu hình",
                              command=self.on_save_config, style="Primary.TButton")
        btn_save.pack(anchor="w", pady=6)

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

    def _update_browser_status_ui(self):
        """Cập nhật giao diện nút điều khiển trình duyệt và huy hiệu trạng thái."""
        try:
            if not self.browser_ctrl or not self.browser_ctrl.is_alive():
                if hasattr(self, "btn_top_browser"):
                    self.btn_top_browser.config(text="🌐 Mở QLVB (Đăng nhập)", bg="#2563EB")
                if hasattr(self, "btn_s_browser"):
                    self.btn_s_browser.config(text="🌐 Bước 1: Mở Pop-up & Đăng nhập QLVB")
            else:
                if getattr(self.browser_ctrl, "is_hidden", False):
                    if hasattr(self, "btn_top_browser"):
                        self.btn_top_browser.config(text="🔒 QLVB: Đang chạy ngầm (Hiện/Ẩn)", bg="#059669")
                    if hasattr(self, "btn_s_browser"):
                        self.btn_s_browser.config(text="🔒 Trình duyệt chạy ngầm (Hiện/Ẩn)")
                else:
                    if hasattr(self, "btn_top_browser"):
                        self.btn_top_browser.config(text="👁️ QLVB: Đang hiện (Bấm để ẩn)", bg="#4F46E5")
                    if hasattr(self, "btn_s_browser"):
                        self.btn_s_browser.config(text="👁️ Đang hiện (Bấm để ẩn)")
        except Exception:
            pass

    # -------------------------------------------------------------------------
    # HÀNH ĐỘNG TAB 1 (TRA CỨU NHANH)
    # -------------------------------------------------------------------------
    def on_s_open_browser(self):
        """Mở cửa sổ Pop-up đăng nhập QLVB hoặc Chuyển đổi Ẩn/Hiện trình duyệt nếu đã mở."""
        if getattr(self, "_browser_launching", False):
            self.log("[!] Trình duyệt đang khởi động, vui lòng chờ...", "warning")
            return

        target_url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"

        def _on_login_ok():
            self.log("[OK] ĐĂNG NHẬP THÀNH CÔNG! Trình duyệt đã tự động ẩn vào chạy ngầm.", "success")
            self.set_status("🟢 Đã đăng nhập QLVB thành công (Trình duyệt chạy ngầm)", state="done")
            self.after(0, self._update_browser_status_ui)
            self.after(0, lambda: self._set_single_step(2))

        def _on_login_closed():
            self.log("[!] Cửa sổ đăng nhập Chrome đã bị đóng trước khi hoàn tất. Bấm lại Bước 1 để mở lại.", "warning")
            self.set_status("Đã đóng cửa sổ đăng nhập — Bấm Bước 1 để mở lại", state="ready")
            self.after(0, self._update_browser_status_ui)
            self.after(0, lambda: self._set_single_step(1))

        if not self.browser_ctrl or not self.browser_ctrl.is_alive():
            self._browser_launching = True
            self.set_status("Đang mở Pop-up đăng nhập QLVB Hà Nội...", state="processing")
            self.log("\n[+] Đang mở cửa sổ Pop-up đăng nhập: https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi ...", "info")
            self.log("💡 Sau khi bạn đăng nhập thành công, cửa sổ sẽ tự động ẩn vào chạy ngầm an toàn.", "info")

            def _init_and_watch():
                try:
                    with self._browser_action_lock:
                        self._ensure_browser_started(target_url=target_url, start_hidden=True)

                        # Kiểm tra xem có phiên đăng nhập sẵn từ trước không
                        if self.browser_ctrl.is_logged_in():
                            self.browser_ctrl.hide_browser()
                            self.log("[OK] Đã nhận diện phiên đăng nhập từ trước! Trình duyệt đã chuyển sang chạy ngầm.", "success")
                            self.set_status("🟢 Đã đăng nhập QLVB (Trình duyệt chạy ngầm)", state="done")
                            self.after(0, self._update_browser_status_ui)
                            self.after(0, lambda: self._set_single_step(2))
                        else:
                            self.set_status("🟡 Vui lòng đăng nhập trên cửa sổ Pop-up...", state="processing")
                            self.log(">>> Vui lòng đăng nhập tài khoản trên cửa sổ Pop-up...", "warning")
                            self.browser_ctrl.start_login_watcher(on_success=_on_login_ok, on_closed=_on_login_closed)
                            self.after(0, self._update_browser_status_ui)
                except Exception as e:
                    self.log(f"[!] Lỗi mở trình duyệt: {e}", "error")
                    self.set_status(f"Lỗi mở trình duyệt: {e}", state="error")
                    self.after(0, self._update_browser_status_ui)
                finally:
                    self._browser_launching = False

            threading.Thread(target=_init_and_watch, daemon=True).start()

        else:
            # Trình duyệt đã được khởi động từ trước -> Toggle Ẩn / Hiện (hoặc tự mở lại nếu vừa bị đóng)
            def _toggle():
                if not self._browser_action_lock.acquire(blocking=False):
                    return
                try:
                    if not self.browser_ctrl.is_alive():
                        self.set_status("Đang mở lại Pop-up đăng nhập QLVB...", state="processing")
                        self._ensure_browser_started(target_url=target_url, start_hidden=True)

                    if not self.browser_ctrl.is_logged_in():
                        self.set_status("🟡 Vui lòng đăng nhập trên cửa sổ Pop-up...", state="processing")
                        self.log(">>> Đang mở lại cửa sổ Pop-up để bạn đăng nhập...", "warning")
                        self.browser_ctrl.start_login_watcher(on_success=_on_login_ok, on_closed=_on_login_closed)
                    else:
                        is_now_hidden = self.browser_ctrl.toggle_browser()
                        if is_now_hidden:
                            self.log("[+] Đã ẩn cửa sổ trình duyệt vào chạy ngầm.", "info")
                            self.set_status("🔒 Trình duyệt đã ẩn vào chạy ngầm", state="done")
                        else:
                            self.log("[+] Đã hiện cửa sổ trình duyệt Pop-up.", "info")
                            self.set_status("👁️ Trình duyệt đang hiển thị", state="done")
                        self.after(0, lambda: self._set_single_step(2))
                    self.after(0, self._update_browser_status_ui)
                except Exception as e:
                    if "closed" in str(e).lower():
                        try:
                            self.browser_ctrl._reset_dead_context()
                            self.set_status("Đang mở lại Pop-up đăng nhập QLVB...", state="processing")
                            self._ensure_browser_started(target_url=target_url, start_hidden=True)
                            if self.browser_ctrl.is_logged_in():
                                self.browser_ctrl.hide_browser()
                                _on_login_ok()
                            else:
                                self.browser_ctrl.start_login_watcher(on_success=_on_login_ok, on_closed=_on_login_closed)
                            self.after(0, self._update_browser_status_ui)
                            return
                        except Exception as inner_e:
                            e = inner_e
                    self.log(f"[!] Lỗi thao tác trình duyệt: {e}", "error")
                    self.set_status(f"Lỗi thao tác trình duyệt: {e}", state="error")
                    self.after(0, self._update_browser_status_ui)
                finally:
                    self._browser_action_lock.release()

            threading.Thread(target=_toggle, daemon=True).start()

    def on_s_check_count(self):
        kw = self.txt_s_keyword.get().strip()
        so_kh = self.txt_s_number.get().strip()
        agency = self.txt_s_agency.get().strip()
        from_d = self.txt_s_from.get().strip()
        to_d = self.txt_s_to.get().strip()

        if not kw and not so_kh and not agency and not (from_d or to_d):
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập ít nhất một điều kiện tìm kiếm (Trích yếu, Số ký hiệu, Cơ quan ban hành, hoặc Thời gian).")
            return

        cur_out = self.txt_s_out.get().strip() or self.settings.get("output", {}).get("base_dir", "")
        chosen_dir = filedialog.askdirectory(
            title="Chọn thư mục lưu văn bản để đối chiếu (Bước 2)",
            initialdir=cur_out if (cur_out and os.path.isdir(cur_out)) else None
        )
        if not chosen_dir:
            return

        out_dir = os.path.normpath(chosen_dir)
        self.txt_s_out.delete(0, "end")
        self.txt_s_out.insert(0, out_dir)
        self.settings.setdefault("output", {})["base_dir"] = out_dir
        self._save_settings()

        req_criteria = (kw, so_kh, agency, from_d, to_d)
        self._single_check_seq += 1
        req_seq = self._single_check_seq
        self._last_checked_criteria = None
        self._last_checked_out_dir = ""
        self._last_checked_report = None
        self._last_selection_plan = None

        resolved_agency = resolve_agency_for_search(agency)
        require_doc_date = self.settings.get("download", {}).get("require_doc_date", True)

        self._ensure_browser_started(start_hidden=True)

        self.set_status("Đang kiểm tra và đối chiếu với thư mục tải...", state="processing")
        self._set_single_step("2_checking")
        criteria_msg = []
        if kw: criteria_msg.append(f"Trích yếu='{kw}'")
        if so_kh: criteria_msg.append(f"Số='{so_kh}'")
        if resolved_agency: criteria_msg.append(f"Cơ quan='{resolved_agency}'")
        if from_d or to_d: criteria_msg.append(f"Thời gian='{from_d} -> {to_d}'")
        criteria_summary = ", ".join(criteria_msg)
        self.log(f"\n[+] Đang tra cứu & đối chiếu: {criteria_summary} | Thư mục='{out_dir}'...", "info")

        def _check_bg():
            try:
                # Đảm bảo đã đăng nhập
                if not self.browser_ctrl.is_logged_in():
                    self.log(">>> Vui lòng đăng nhập trên cửa sổ Pop-up QLVB...", "warning")
                    self.set_status("Chờ đăng nhập trên Pop-up...", state="processing")
                    logged_in = self.browser_ctrl.wait_for_login(timeout=180)
                    if not logged_in:
                        self.log("[!] Chưa đăng nhập hoặc quá thời gian chờ.", "error")
                        self.set_status("Chưa đăng nhập QLVB", state="error")
                        self.after(0, lambda: self._set_single_step(1))
                        return
                    self.log("[OK] Đã đăng nhập QLVB! Trình duyệt đã tự động ẩn vào chạy ngầm.", "success")
                    self.after(0, self._update_browser_status_ui)
                    self.after(0, lambda: self._set_single_step(2))
                else:
                    self.browser_ctrl.hide_browser()

                self.log("[+] Đang lấy danh sách văn bản trên QLVB và đối chiếu với thư mục...", "info")
                in_tra_cuu, cnt, rows, truncated = self.browser_ctrl.check_tra_cuu_and_collect_rows(
                    kw=kw, so_kh=so_kh, co_quan=resolved_agency, from_d=from_d, to_d=to_d
                )
                if req_seq != self._single_check_seq:
                    return
                if not in_tra_cuu:
                    self.log("[!] CẢNH BÁO: Chưa tìm thấy form tra cứu văn bản.", "warning")
                    self.log("    -> Đang mở lại cửa sổ Pop-up để bạn kiểm tra trạng thái trên web.", "warning")
                    self.browser_ctrl.show_browser(as_popup=True)
                    self.after(0, self._update_browser_status_ui)
                    self.after(0, lambda: self._set_single_step(2))
                    self.set_status("Chưa vào được trang Tra cứu văn bản trên web.", state="warning")
                    messagebox.showwarning(
                        "Chưa vào mục Tra cứu",
                        "Phần mềm chưa thấy form tra cứu văn bản trên hệ thống.\n\n"
                        "Cửa sổ Pop-up đã được mở lại để bạn kiểm tra:\n"
                        "1. Bạn đã đăng nhập thành công chưa?\n"
                        "2. Hãy bấm vào menu 'Tra cứu văn bản' trên web rồi bấm lại nút này."
                    )
                    return

                report = cross_check_documents(
                    rows=rows,
                    out_dir=out_dir,
                    require_doc_date=require_doc_date,
                    total_reported=cnt,
                    truncated=truncated
                )
                report["criteria"] = req_criteria
                report["criteria_summary"] = criteria_summary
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
                    state="done"
                )

                def _apply_checked_ui(r=report, crit=req_criteria, folder=out_dir):
                    if req_seq != self._single_check_seq:
                        return
                    self._last_checked_criteria = crit
                    self._last_checked_out_dir = folder
                    self._last_checked_report = r
                    self._set_single_step(3, extra_info=r)
                    CrossCheckResultDialog(self, r)

                self.after(0, _apply_checked_ui)
            except Exception as e:
                if req_seq != self._single_check_seq:
                    return
                self.log(f"[!] Lỗi khi đối chiếu văn bản: {e}", "error")
                self.set_status(f"Lỗi đối chiếu: {e}", state="error")
                self.after(0, lambda: self._set_single_step(2))
                messagebox.showerror("Lỗi", f"Không kiểm tra/đối chiếu được văn bản: {e}")

        threading.Thread(target=_check_bg, daemon=True).start()

    def on_s_start_download(self):
        kw = self.txt_s_keyword.get().strip()
        so_kh = self.txt_s_number.get().strip()
        agency = self.txt_s_agency.get().strip()
        from_d = self.txt_s_from.get().strip()
        to_d = self.txt_s_to.get().strip()
        out_dir = self.txt_s_out.get().strip()
        naming_fmt = self.cbo_s_naming_format.get().strip() if hasattr(self, "cbo_s_naming_format") else ""
        use_ai = self.var_s_use_ai.get() if hasattr(self, "var_s_use_ai") else True

        if not kw and not so_kh and not agency and not (from_d or to_d):
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập ít nhất một điều kiện tìm kiếm (Trích yếu, Số ký hiệu, Cơ quan ban hành, hoặc Thời gian).")
            return

        cur_criteria = (kw, so_kh, agency, from_d, to_d)
        excluded_doc_keys = set()
        force_download_keys = set()
        if cur_criteria != self._last_checked_criteria or not out_dir:
            proj_label = kw or so_kh or agency or "Tra cứu"
            chosen_dir = filedialog.askdirectory(
                title=f"Chọn thư mục lưu cho dự án mới ({proj_label[:50]})",
                initialdir=out_dir if (out_dir and os.path.isdir(out_dir)) else None
            )
            if not chosen_dir:
                return
            out_dir = os.path.normpath(chosen_dir)
            self.txt_s_out.delete(0, "end")
            self.txt_s_out.insert(0, out_dir)
            self.settings.setdefault("output", {})["base_dir"] = out_dir
            self._save_settings()
        elif isinstance(self._last_selection_plan, dict):
            plan = self._last_selection_plan
            report_truncated = bool(
                isinstance(self._last_checked_report, dict) and self._last_checked_report.get("truncated")
            )
            if plan.get("selected_total", 0) == 0 and not report_truncated:
                messagebox.showinfo(
                    "Chưa chọn văn bản",
                    "Bạn đang bỏ chọn tất cả văn bản ở bảng đối chiếu Bước 2.\nVui lòng bấm lại [Bước 2] để chọn ít nhất 1 văn bản cần tải."
                )
                return
            excluded_doc_keys = set(plan.get("excluded_keys") or [])
            force_download_keys = set(plan.get("force_keys") or [])

        os.makedirs(out_dir, exist_ok=True)
        self.btn_s_start.config(state="disabled")
        self.btn_s_stop.config(state="normal")
        self._set_single_step("3_downloading")

        self.worker_thread = threading.Thread(
            target=self._run_single_worker,
            args=(kw, so_kh, agency, from_d, to_d, out_dir, naming_fmt, use_ai, excluded_doc_keys, force_download_keys),
            daemon=True
        )
        self.worker_thread.start()

    def _run_single_worker(
        self,
        kw,
        so_kh,
        agency,
        from_d,
        to_d,
        out_dir,
        naming_fmt="",
        use_ai=True,
        excluded_doc_keys=None,
        force_download_keys=None
    ):
        db = None
        try:
            self.set_status("Đang chuẩn bị phiên làm việc...", state="processing")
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
                self.log(">>> Vui lòng đăng nhập trên cửa sổ Pop-up QLVB (trình duyệt sẽ tự ẩn sau khi đăng nhập)...", "warning")
                self.set_status("Chờ đăng nhập trên Pop-up...", state="processing")
                logged_in = self.browser_ctrl.wait_for_login(timeout=300)
                if not logged_in:
                    self.log("[!] Quá thời gian chờ đăng nhập hoặc người dùng chưa đăng nhập.", "error")
                    self.set_status("Chưa đăng nhập QLVB", state="error")
                    return
                self.log("[OK] Đã nhận diện phiên đăng nhập thành công! Trình duyệt chuyển sang chạy ngầm.", "success")
                self.after(0, self._update_browser_status_ui)
            else:
                self.browser_ctrl.hide_browser()
                self.after(0, self._update_browser_status_ui)

            resolved_agency = resolve_agency_for_search(agency)

            def _progress_cb(cur, total, msg):
                self.msg_queue.put(("progress", (cur, total)))
                st = "processing" if "đang" in msg.lower() else "done"
                self.set_status(msg, state=st)

            def _session_timeout_cb():
                self.log("[!] CẢNH BÁO: Phiên đăng nhập đã hết hạn! Đang mở Pop-up đăng nhập lại...", "warning")
                self.set_status("⚠️ Phiên hết hạn. Vui lòng đăng nhập lại trên Pop-up...", state="warning")
                self.browser_ctrl.show_browser(as_popup=True)
                self.after(0, self._update_browser_status_ui)
                ok = self.browser_ctrl.wait_for_login(timeout=300)
                if ok:
                    self.log("[+] Đã đăng nhập lại thành công! Trình duyệt tiếp tục chạy ngầm.", "success")
                    self.set_status("🟢 Đã kết nối lại phiên làm việc", state="processing")
                    self.after(0, self._update_browser_status_ui)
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
                        naming_format=naming_fmt,
                        excluded_doc_keys=excluded_doc_keys,
                        force_download_keys=force_download_keys
                    )
                finally:
                    worker_db.close()

            self.set_status("Đang tự động chuyển vào mục 'Tra cứu văn bản'...", state="processing")
            self.log("[+] Đang kiểm tra và tự động mở mục 'Tra cứu văn bản'...", "info")
            res = self.browser_ctrl.run_task(_execute_single, timeout=7200)
            total_dl = res.get("total_downloaded", 0) if isinstance(res, dict) else 0
            self.set_status(f"Đã tải xong toàn bộ {total_dl} văn bản mới!", state="done")

        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            self.log(f"[LỖI XỬ LÝ] {e}\n{tb}", "error")
            self.set_status(f"Lỗi xử lý: {e}", state="error")
        finally:
            if db:
                db.close()
            self.msg_queue.put(("finished", True))

    # -------------------------------------------------------------------------
    # HÀNH ĐỘNG TAB 2 (DỰ ÁN EXCEL)
    # -------------------------------------------------------------------------
    def on_choose_excel(self):
        f = filedialog.askopenfilename(filetypes=[("Excel Files", "*.xlsx *.xls")])
        if f:
            self.txt_b_excel.delete(0, "end")
            self.txt_b_excel.insert(0, f)
            self.set_status(f"Đã chọn file: {os.path.basename(f)}", state="done")
            self._set_batch_step(2)
            self.on_load_projects()

    def on_make_sample(self):
        path = os.path.join(self.app_dir, "danh_sach_du_an_mau.xlsx")
        try:
            create_sample_projects_excel(path)
            self.txt_b_excel.delete(0, "end")
            self.txt_b_excel.insert(0, path)
            self.set_status("Đã tạo file mẫu danh_sach_du_an_mau.xlsx thành công.", state="done")
            messagebox.showinfo("Thành công", f"Đã tạo file mẫu tại:\n{path}")
            self._set_batch_step(2)
            self.on_load_projects()
        except Exception as e:
            self.set_status(f"Không tạo được file mẫu: {e}", state="error")
            messagebox.showerror("Lỗi", f"Không tạo được file mẫu: {e}")

    def on_load_projects(self):
        excel_path = self.txt_b_excel.get().strip()
        if not os.path.exists(excel_path):
            self.set_status(f"Không tìm thấy file: {excel_path}", state="error")
            messagebox.showwarning("Cảnh báo", f"Không tìm thấy file: {excel_path}")
            self._set_batch_step(1)
            return

        self._set_batch_step("2_loading")
        for item in self.tree_proj.get_children():
            self.tree_proj.delete(item)

        try:
            self.projects = load_projects_from_excel(excel_path)
            for idx, p in enumerate(self.projects):
                tag = "evenrow" if idx % 2 == 0 else "oddrow"
                self.tree_proj.insert("", "end", values=(
                    p.project_id,
                    p.name,
                    "; ".join(p.keywords),
                    p.from_date or "-",
                    p.to_date or "-",
                    "Sẵn sàng" if p.active else "Tắt"
                ), tags=(tag,))

            active_cnt = sum(1 for p in self.projects if p.active)
            self.lbl_kpi_projects.config(
                text=f"📊 Tổng số: {len(self.projects)} dự án  |  🟢 Sẵn sàng quét: {active_cnt}  |  ⚪ Bỏ qua: {len(self.projects) - active_cnt}"
            )
            self.set_status(f"Đã nạp thành công {len(self.projects)} dự án từ Excel.", state="done")
            self.log(f"[OK] Đã nạp thành công {len(self.projects)} dự án từ file Excel.", "success")
            if len(self.projects) > 0:
                self._set_batch_step(3, extra_info=len(self.projects))
            else:
                self._set_batch_step(2)
        except Exception as e:
            self.set_status(f"Không đọc được file Excel: {e}", state="error")
            messagebox.showerror("Lỗi", f"Không đọc được file Excel: {e}")
            self._set_batch_step(2)

    def on_b_start(self):
        if not self.projects:
            self.on_load_projects()
        if not self.projects:
            messagebox.showwarning("Cảnh báo", "Chưa có dự án nào trong danh sách.")
            return

        out_dir = self.txt_b_out.get().strip()
        os.makedirs(out_dir, exist_ok=True)

        self.btn_b_start.config(state="disabled")
        self.btn_b_load.config(state="disabled")
        self.btn_b_stop.config(state="normal")
        self._set_batch_step("3_scanning")

        self.worker_thread = threading.Thread(
            target=self._run_batch_worker,
            args=(self.projects, out_dir),
            daemon=True
        )
        self.worker_thread.start()

    def _run_batch_worker(self, projects, out_dir):
        db = None
        try:
            self.set_status("Đang khởi động trình duyệt quét dự án...", state="processing")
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
                self.msg_queue.put(("progress", (cur, total)))
                st = "processing" if "đang" in msg.lower() else "done"
                self.set_status(msg, state=st)

            if not self.browser_ctrl.is_logged_in():
                self.set_status("▶ Vui lòng ĐĂNG NHẬP trên Pop-up Chrome.", state="processing")
                self.log("\n>>> ĐÃ MỞ CỬA SỔ POP-UP. Vui lòng đăng nhập trên cửa sổ Chrome (trình duyệt sẽ tự ẩn sau khi đăng nhập thành công).", "warning")
                logged_in = self.browser_ctrl.wait_for_login(timeout=300)
                if not logged_in:
                    self.log("[!] Quá thời gian chờ đăng nhập hoặc người dùng chưa đăng nhập.", "error")
                    self.set_status("Chưa đăng nhập QLVB", state="error")
                    return
                self.log("[OK] Đã nhận diện phiên đăng nhập thành công! Trình duyệt chuyển sang chạy ngầm.", "success")
                self.after(0, self._update_browser_status_ui)
            else:
                self.browser_ctrl.hide_browser()
                self.after(0, self._update_browser_status_ui)

            def _session_timeout_cb():
                self.log("[!] CẢNH BÁO: Phiên đăng nhập đã hết hạn! Đang mở Pop-up đăng nhập lại...", "warning")
                self.set_status("⚠️ Phiên hết hạn. Vui lòng đăng nhập lại trên Pop-up...", state="warning")
                self.browser_ctrl.show_browser(as_popup=True)
                self.after(0, self._update_browser_status_ui)
                ok = self.browser_ctrl.wait_for_login(timeout=300)
                if ok:
                    self.log("[+] Đã đăng nhập lại thành công! Trình duyệt tiếp tục chạy ngầm.", "success")
                    self.set_status("🟢 Đã kết nối lại phiên làm việc", state="processing")
                    self.after(0, self._update_browser_status_ui)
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
                    return self.orchestrator.run_projects(projects=projects)
                finally:
                    worker_db.close()

            self.set_status("Đang chuyển vào mục 'Tra cứu văn bản'...", state="processing")
            self.log("[+] Đang kiểm tra và tự động mở mục 'Tra cứu văn bản'...", "info")
            self.browser_ctrl.run_task(_execute_batch, timeout=86400)
            self.set_status("Đã xử lý xong toàn bộ danh sách dự án!", state="done")

        except Exception as e:
            self.log(f"[LỖI XỬ LÝ HÀNG LOẠT] {e}", "error")
            self.set_status(f"Lỗi xử lý hàng loạt: {e}", state="error")
        finally:
            if db:
                db.close()
            self.msg_queue.put(("finished", True))

    # -------------------------------------------------------------------------
    # HÀNH ĐỘNG TAB 3 (LỊCH SỬ KHO DỮ LIỆU)
    # -------------------------------------------------------------------------
    def on_h_refresh(self):
        out_dir = self.txt_b_out.get().strip() or self.txt_s_out.get().strip()
        db_path = os.path.join(out_dir, "index.db")
        if not os.path.exists(db_path):
            self.lbl_h_count.config(text="Chưa có cơ sở dữ liệu tại thư mục tải về.")
            self.set_status("Chưa có cơ sở dữ liệu tại thư mục tải về.", state="warning")
            return

        for item in self.tree_hist.get_children():
            self.tree_hist.delete(item)
        self._history_cache.clear()

        try:
            db = Database(db_path)
            kw = self.txt_h_filter.get().strip()
            records = db.get_history_documents(keyword=kw, limit=500)
            db.close()

            for idx, r in enumerate(records):
                doc_id = str(r.get("doc_id") or f"doc_{idx}")
                self._history_cache[doc_id] = r
                tag = "evenrow" if idx % 2 == 0 else "oddrow"

                self.tree_hist.insert(
                    "",
                    "end",
                    iid=doc_id,
                    text=doc_id,
                    values=(
                        r.get("so_ky_hieu") or "(Chưa có số)",
                        r.get("ngay_ban_hanh") or "",
                        r.get("loai_van_ban") or "",
                        r.get("co_quan_ban_hanh") or "",
                        r.get("projects") or "",
                        os.path.basename(r.get("main_file_path") or ""),
                        r.get("created_at") or ""
                    ),
                    tags=(r.get("main_file_path") or "", tag)
                )

            self.lbl_h_count.config(text=f"Tìm thấy: {len(records)} văn bản")
            self.set_status(f"Đã cập nhật kho: Tìm thấy {len(records)} văn bản.", state="done")
        except Exception as e:
            self.log(f"[!] Lỗi đọc lịch sử DB: {e}", "error")
            self.set_status(f"Lỗi đọc lịch sử DB: {e}", state="error")

    def on_h_select_item(self, event=None):
        sel = self.tree_hist.selection()
        if not sel:
            return

        item = self.tree_hist.item(sel[0])
        doc_id = item.get("text") or sel[0]
        rec = self._history_cache.get(doc_id)

        if not rec:
            vals = item.get("values", [])
            so_kh = vals[0] if len(vals) > 0 else ""
            ngay = vals[1] if len(vals) > 1 else ""
            loai = vals[2] if len(vals) > 2 else ""
            co_quan = vals[3] if len(vals) > 3 else ""
            proj = vals[4] if len(vals) > 4 else ""
            file_name = vals[5] if len(vals) > 5 else ""
            tags = item.get("tags", [])
            file_path = tags[0] if tags else ""
            summary = "(Nhấn để xem chi tiết)"
        else:
            so_kh = rec.get("so_ky_hieu") or "(Chưa có số)"
            ngay = rec.get("ngay_ban_hanh") or "-"
            loai = rec.get("loai_van_ban") or "Văn bản"
            co_quan = rec.get("co_quan_ban_hanh") or "-"
            proj = rec.get("projects") or "-"
            file_path = rec.get("main_file_path") or ""
            file_name = os.path.basename(file_path) if file_path else "-"
            summary = rec.get("tom_tat_ai") or rec.get("trich_yeu_goc") or "(Không có nội dung tóm tắt)"

        self.lbl_detail_title.config(
            text=f"📝 [{loai.upper()}]  Số: {so_kh}  |  Ngày BH: {ngay}  |  Cơ quan: {co_quan}"
        )

        self.txt_detail_summary.config(state="normal")
        self.txt_detail_summary.delete("1.0", "end")
        content = (
            f"📌 DỰ ÁN LIÊN QUAN: {proj}\n"
            f"📄 TẬP TIN CHÍNH: {file_name}\n"
            f"----------------------------------------------------------------------------------------------------\n"
            f"📝 NỘI DUNG TÓM TẮT CỐT LÕI & TRÍCH YẾU:\n{summary}"
        )
        self.txt_detail_summary.insert("1.0", content)
        self.txt_detail_summary.config(state="disabled")

        self.lbl_detail_meta.config(text=f"Đường dẫn file: {file_path}")

    def on_h_copy_summary(self):
        text = self.txt_detail_summary.get("1.0", "end").strip()
        if text and text != "(Chưa có văn bản nào được chọn)":
            self.clipboard_clear()
            self.clipboard_append(text)
            self.set_status("Đã sao chép tóm tắt văn bản vào bộ nhớ tạm.", state="done")
            messagebox.showinfo("Đã sao chép", "Đã sao chép nội dung tóm tắt văn bản vào bộ nhớ tạm (Clipboard)!")
        else:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một văn bản để sao chép tóm tắt.")

    def on_h_clear_filter(self):
        self.txt_h_filter.delete(0, "end")
        self.set_status("Đã xóa bộ lọc tìm kiếm trong kho.", state="done")
        self.on_h_refresh()

    def on_h_open_file(self):
        sel = self.tree_hist.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một văn bản trong danh sách.")
            return
        doc_id = sel[0]
        rec = self._history_cache.get(doc_id)
        file_path = rec.get("main_file_path") if rec else None
        if not file_path:
            tags = self.tree_hist.item(doc_id, "tags")
            file_path = tags[0] if tags else ""

        if file_path and os.path.exists(file_path):
            open_path_in_os(file_path)
            self.set_status(f"Đã mở file: {os.path.basename(file_path)}", state="done")
        else:
            messagebox.showwarning("Cảnh báo", f"Tập tin không tồn tại trên ổ đĩa:\n{file_path}")

    def on_h_open_parent_folder(self):
        sel = self.tree_hist.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một văn bản trong danh sách.")
            return
        doc_id = sel[0]
        rec = self._history_cache.get(doc_id)
        file_path = rec.get("main_file_path") if rec else None
        if not file_path:
            tags = self.tree_hist.item(doc_id, "tags")
            file_path = tags[0] if tags else ""

        if file_path and os.path.exists(file_path):
            folder = os.path.dirname(file_path)
            open_path_in_os(folder)
            self.set_status("Đã mở thư mục chứa văn bản.", state="done")
        else:
            messagebox.showwarning("Cảnh báo", f"Thư mục không tồn tại trên ổ đĩa:\n{file_path}")

    # -------------------------------------------------------------------------
    # HÀNH ĐỘNG TAB 4 (CÀI ĐẶT)
    # -------------------------------------------------------------------------
    def _toggle_show_key(self):
        if self.var_show_key.get():
            self.txt_set_apikey.config(show="")
        else:
            self.txt_set_apikey.config(show="*")

    def on_test_gemini(self):
        key = self.txt_set_apikey.get().strip()
        model = self.cbo_model.get().strip() or "gemini-3.8-flash"
        if not key:
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập Gemini API Key để kiểm tra.")
            return

        if hasattr(self, "btn_test_gemini"):
            self.btn_test_gemini.config(state="disabled", text="⏳ Đang kiểm tra...")

        self.set_status("Đang kiểm tra kết nối Gemini API...", state="processing")
        self.log(f"[+] Đang xác thực API Key với máy chủ Google Gemini...", "info")

        def _worker():
            import requests
            ans = ""
            err_msg = ""
            available_models = []

            preferred_order = [
                "gemini-3.8-flash", "gemini-3.8-flash-lite", "gemini-3.8-pro",
                "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"
            ]

            try:
                # -------------------------------------------------------------
                # BƯỚC 1: XÁC THỰC API KEY & TRUY VẤN DANH MỤC MODELS CỦA TÀI KHOẢN
                # (Tương tự dự án Chấm điểm bài viết: GET /v1beta/models?key=...)
                # -------------------------------------------------------------
                headers = {
                    "Content-Type": "application/json",
                    "x-goog-api-key": key
                }
                list_models_url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
                try:
                    res_models = requests.get(list_models_url, headers=headers, timeout=12)
                except Exception as net_err:
                    err_msg = f"Không thể kết nối đến máy chủ Google Gemini. Vui lòng kiểm tra kết nối Internet của bạn.\nChi tiết: {net_err}"
                    self.msg_queue.put(("test_gemini_done", (False, err_msg, model, available_models)))
                    return

                if res_models.status_code != 200:
                    try:
                        err_json = res_models.json().get("error", {})
                        g_msg = err_json.get("message", res_models.text[:200])
                        g_status = err_json.get("status", "")
                    except Exception:
                        g_msg = res_models.text[:200]
                        g_status = str(res_models.status_code)

                    if res_models.status_code == 400:
                        err_msg = f"API Key không hợp lệ (Mã 400 - {g_status}).\n\nChi tiết từ Google: {g_msg}\n\nVui lòng lấy API Key chuẩn từ Google AI Studio (https://aistudio.google.com/app/apikey)."
                    elif res_models.status_code == 403:
                        err_msg = f"API Key bị từ chối quyền truy cập (Mã 403 - {g_status}).\n\nChi tiết: {g_msg}"
                    elif res_models.status_code == 429:
                        err_msg = f"Tài khoản Google đã hết hạn mức hoặc bị giới hạn tần suất (Quota Exceeded / Mã 429).\n\nChi tiết: {g_msg}"
                    else:
                        err_msg = f"Lỗi từ Google API (Mã {res_models.status_code} - {g_status}):\n\n{g_msg}"

                    self.msg_queue.put(("test_gemini_done", (False, err_msg, model, available_models)))
                    return

                # Nếu status_code == 200: Key hoàn toàn hợp lệ!
                models_data = res_models.json().get("models", [])
                for m in models_data:
                    methods = m.get("supportedGenerationMethods", [])
                    if "generateContent" in methods:
                        m_name = m.get("name", "").replace("models/", "").strip()
                        if m_name and m_name not in available_models:
                            available_models.append(m_name)

                # Xây dựng danh sách ứng viên thử nghiệm thông minh (ưu tiên 3.8-flash)
                trial_models = []
                for pref in preferred_order:
                    if pref in available_models and pref not in trial_models:
                        trial_models.append(pref)

                # Thêm model đang chọn nếu có
                if model in available_models and model not in trial_models:
                    trial_models.append(model)

                # Luôn đảm bảo gemini-3.8-flash nằm ở đầu danh sách thử nghiệm
                if "gemini-3.8-flash" not in trial_models:
                    trial_models.insert(0, "gemini-3.8-flash")

                # Thêm tất cả các model có chữ "flash" trong available_models
                for m in available_models:
                    if "flash" in m.lower() and m not in trial_models:
                        trial_models.append(m)

                # Thêm các model còn lại
                for m in available_models:
                    if m not in trial_models:
                        trial_models.append(m)

                chosen_model = trial_models[0]

                # -------------------------------------------------------------
                # BƯỚC 2: GỬI THỬ NGHIỆM SINH NỘI DUNG (generateContent)
                # -------------------------------------------------------------
                prompt_text = "Tóm tắt bằng tiếng Việt dưới 10 từ: Thành phố Hà Nội phê duyệt chủ trương đầu tư."
                payload = {
                    "contents": [{"parts": [{"text": prompt_text}]}]
                }

                last_error = ""
                for trial_m in trial_models:
                    gen_url = f"https://generativelanguage.googleapis.com/v1beta/models/{trial_m}:generateContent?key={key}"
                    try:
                        resp_gen = requests.post(gen_url, headers=headers, json=payload, timeout=15)
                        if resp_gen.status_code == 200:
                            data_gen = resp_gen.json()
                            candidates = data_gen.get("candidates", [])
                            if candidates:
                                parts = candidates[0].get("content", {}).get("parts", [])
                                if parts:
                                    ans = parts[0].get("text", "").strip()
                                    chosen_model = trial_m
                                    break
                        else:
                            try:
                                last_error = resp_gen.json().get("error", {}).get("message", resp_gen.text[:150])
                            except Exception:
                                last_error = f"HTTP {resp_gen.status_code}: {resp_gen.text[:150]}"
                    except Exception as trial_err:
                        last_error = str(trial_err)

                if not ans:
                    err_msg = f"Đã xác thực API Key thành công nhưng chưa thể sinh nội dung với các mô hình thử nghiệm ({', '.join(trial_models[:3])}).\nChi tiết: {last_error}"

            except Exception as ex:
                err_msg = f"Lỗi không xác định khi kiểm tra kết nối: {ex}"

            finally:
                success = bool(ans)
                final_text = ans if success else err_msg
                self.msg_queue.put(("test_gemini_done", (success, final_text, chosen_model, available_models)))

        threading.Thread(target=_worker, daemon=True).start()

    def on_save_config(self):
        self.settings.setdefault("ai", {})
        self.settings["ai"]["api_key"] = self.txt_set_apikey.get().strip()
        self.settings["ai"]["model"] = self.cbo_model.get().strip()
        self.settings["ai"]["mode"] = self.var_ai_mode.get()

        self.settings.setdefault("browser", {})
        self.settings["browser"]["channel"] = self.var_channel.get()

        self.settings.setdefault("download", {})
        self.settings["download"]["require_doc_date"] = self.var_require_date.get()

        self._save_settings()
        self.set_status("Đã lưu cài đặt cấu hình thành công!", state="done")
        
        # Cập nhật và kiểm tra kết nối AI hiển thị lên thanh tiêu đề
        self.check_ai_connection_async(
            api_key=self.settings["ai"]["api_key"],
            model=self.settings["ai"]["model"]
        )
        messagebox.showinfo("Thành công", "Đã lưu cài đặt cấu hình thành công!")

    def set_ai_badge(self, state: str, text: str = ""):
        """Cập nhật huy hiệu trạng thái AI trên thanh tiêu đề chính ở trên cùng."""
        if not hasattr(self, "lbl_ai_badge"):
            return

        ai_cfg = self.settings.get("ai", {})
        model = ai_cfg.get("model", "gemini-3.8-flash")
        model_short = model.replace("gemini-", "")

        if state == "connected":
            display_text = text or f"🤖 AI: Sẵn sàng ({model_short})"
            bg = "#DCFCE7"
            fg = "#166534"
        elif state == "connecting":
            display_text = text or "🤖 AI: Đang kết nối..."
            bg = "#FEF3C7"
            fg = "#92400E"
        elif state == "error":
            display_text = text or "🔴 AI: Lỗi kết nối"
            bg = "#FEE2E2"
            fg = "#991B1B"
        elif state == "disabled":
            display_text = text or "⚪ AI: Đang tắt"
            bg = "#F1F5F9"
            fg = "#64748B"
        else:  # unconfigured
            display_text = text or "⚪ AI: Chưa cấu hình"
            bg = "#F1F5F9"
            fg = "#64748B"

        self.lbl_ai_badge.config(text=display_text, bg=bg, fg=fg)

    def check_ai_connection_async(self, api_key: str = "", model: str = ""):
        """Kiểm tra ngầm kết nối AI khi khởi động hoặc lưu cấu hình để hiển thị trạng thái."""
        ai_cfg = self.settings.get("ai", {})
        key = api_key or ai_cfg.get("api_key", "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
        m = model or ai_cfg.get("model", "gemini-3.8-flash")
        mode = ai_cfg.get("mode", "full")

        if mode == "off":
            self.set_ai_badge("disabled")
            return

        if not key:
            self.set_ai_badge("unconfigured")
            return

        self.set_ai_badge("connecting")

        def _ping():
            import requests
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
                resp = requests.get(url, timeout=6)
                if resp.status_code == 200:
                    self.msg_queue.put(("ai_health_done", (True, m, "")))
                else:
                    self.msg_queue.put(("ai_health_done", (False, m, f"Mã HTTP {resp.status_code}")))
            except Exception as e:
                self.msg_queue.put(("ai_health_done", (False, m, str(e))))

        threading.Thread(target=_ping, daemon=True).start()

    def on_click_ai_badge(self):
        """Bấm vào huy hiệu AI để chuyển nhanh sang tab Cài đặt & Cấu hình."""
        self._switch_tab("settings")
        if hasattr(self, "txt_set_apikey"):
            self.txt_set_apikey.focus_set()

    def on_sync_doc_types(self):
        """Quét và đồng bộ danh mục Loại văn bản từ trang Tra cứu văn bản trên Chrome."""
        ch = self.settings.get("browser", {}).get("channel", "chrome")
        self._ensure_browser_started(start_hidden=True)

        def _do_sync():
            try:
                if not self.browser_ctrl.is_logged_in():
                    self.log(">>> Vui lòng đăng nhập trên cửa sổ Pop-up QLVB...", "warning")
                    self.set_status("Chờ đăng nhập trên Pop-up...", state="processing")
                    logged_in = self.browser_ctrl.wait_for_login(timeout=180)
                    if not logged_in:
                        self.log("[!] Chưa đăng nhập hoặc quá thời gian chờ.", "error")
                        self.set_status("Chưa đăng nhập QLVB", state="error")
                        return
                    self.log("[OK] Đã đăng nhập QLVB! Trình duyệt đã tự động ẩn vào chạy ngầm.", "success")
                    self.after(0, self._update_browser_status_ui)
                else:
                    self.browser_ctrl.hide_browser()

                self.set_status("Đang quét loại văn bản từ hệ thống QLVB trên web...", state="processing")
                self.log("\n[+] Đang quét danh mục Loại văn bản từ hệ thống QLVB Hà Nội...", "info")

                page = self.browser_ctrl.get_current_page()
                if not page:
                    self.log("[!] Không tìm thấy trang web đang mở trên trình duyệt.", "error")
                    self.set_status("Lỗi đồng bộ loại văn bản", state="error")
                    return

                from core.search import SearchEngine
                search = SearchEngine(page)
                web_types = search.extract_all_doc_types()

                if not web_types:
                    self.log("[!] Chưa tìm thấy danh mục Loại văn bản trên form hiện tại. Đang mở Pop-up để bạn kiểm tra.", "warning")
                    self.browser_ctrl.show_browser(as_popup=True)
                    self.after(0, self._update_browser_status_ui)
                    self.set_status("Chưa quét được loại văn bản (cần mở form Tra cứu)", state="warning")
                    messagebox.showwarning(
                        "Chưa tìm thấy danh mục",
                        "Chưa quét được loại văn bản từ form hiện tại.\n\n"
                        "Cửa sổ Pop-up đã được mở lại để bạn kiểm tra:\n"
                        "1. Bạn đã đăng nhập vào hệ thống chưa?\n"
                        "2. Đã mở vào màn hình 'Tra cứu văn bản' chưa?"
                    )
                    return

                # Đọc loai_van_ban.yaml hiện tại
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
                self.after(0, self._update_browser_status_ui)
                self.log(f"[THÀNH CÔNG] Đã đồng bộ {len(web_types)} thể loại văn bản từ hệ thống (Thêm mới: {new_added})!", "success")
                sample_preview = ", ".join(web_types[:8])
                self.log(f"   -> Danh sách tiêu biểu: {sample_preview}...", "info")
                self.set_status(f"Đã đồng bộ {len(web_types)} loại văn bản từ Web (Trình duyệt chạy ngầm)!", state="done")

                # Nạp lại cấu hình vào bộ nhớ
                if self.orchestrator and self.orchestrator.formatter:
                    self.orchestrator.formatter._load_configs(self.config_dir)

                messagebox.showinfo(
                    "Đồng bộ thành công",
                    f"Đã quét thành công {len(web_types)} thể loại văn bản từ hệ thống QLVB Hà Nội!\n\n"
                    f"• Số loại thêm mới: {new_added}\n"
                    f"• Tổng số loại trong từ điển: {len(current_types)}\n\n"
                    f"Danh sách nhận diện: {sample_preview}...\n\n"
                    f"Trình duyệt đã trở lại chế độ chạy ngầm an toàn."
                )
            except Exception as e:
                self.log(f"[!] Lỗi khi quét loại văn bản: {e}", "error")
                self.set_status(f"Lỗi quét: {e}", state="error")

        threading.Thread(target=_do_sync, daemon=True).start()

    # -------------------------------------------------------------------------
    # TIỆN ÍCH DÙNG CHUNG & ĐIỀU PHỐI TRẠNG THÁI
    # -------------------------------------------------------------------------
    def _choose_directory(self, entry_widget):
        d = filedialog.askdirectory()
        if d:
            entry_widget.delete(0, "end")
            entry_widget.insert(0, d)
            self.set_status(f"Đã chọn thư mục: {d}", state="done")

    def _open_folder(self, folder_path):
        if folder_path and os.path.exists(folder_path):
            open_path_in_os(folder_path)
            self.set_status(f"Đã mở thư mục: {folder_path}", state="done")
        else:
            messagebox.showinfo("Thông báo", f"Thư mục chưa tồn tại:\n{folder_path}")

    def _open_report(self, folder_path):
        rep = os.path.join(folder_path, "Tong_hop_van_ban.xlsx")
        if os.path.exists(rep):
            open_path_in_os(rep)
            self.set_status("Đã mở file báo cáo Excel tổng hợp.", state="done")
        else:
            messagebox.showinfo("Thông báo", f"Chưa có file báo cáo Tong_hop_van_ban.xlsx tại thư mục:\n{folder_path}")

    def log(self, text: str, tag: str = "info"):
        self.msg_queue.put(("log", (text, tag)))
        try:
            log_file = os.path.join(self.data_dir, "qlvb_debug.log")
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%H:%M:%S')}] {text}\n")
        except Exception:
            pass

    def set_status(self, text: str, state: str = "auto"):
        """Gửi cập nhật trạng thái vào hàng đợi."""
        self.msg_queue.put(("status", (text, state)))

    def _update_status_ui(self, text: str, state: str):
        """Cập nhật giao diện trạng thái và badge phản hồi tức thì."""
        self.current_status_text = text
        self.current_status_state = state

        # 1. Cập nhật Text mô tả
        self.lbl_status_msg.config(text=text)

        # 2. Cập nhật Badge Trạng thái
        if state == "done":
            badge_text = "✅ ĐÃ XONG"
            badge_bg = "#DCFCE7"
            badge_fg = "#15803D"
            badge_border = "#86EFAC"
        elif state == "processing":
            badge_text = "⏳ ĐANG XỬ LÝ..."
            badge_bg = "#FEF9C3"
            badge_fg = "#A16207"
            badge_border = "#FDE047"
        elif state == "error":
            badge_text = "⚠️ CÓ LỖI"
            badge_bg = "#FEE2E2"
            badge_fg = "#B91C1C"
            badge_border = "#FCA5A5"
        elif state == "warning":
            badge_text = "⚠️ CHỜ THAO TÁC"
            badge_bg = "#FEF3C7"
            badge_fg = "#B45309"
            badge_border = "#FCD34D"
        elif state == "stopped":
            badge_text = "⏹ ĐÃ DỪNG"
            badge_bg = "#FEE2E2"
            badge_fg = "#991B1B"
            badge_border = "#F87171"
        else:
            badge_text = "● SẴN SÀNG"
            badge_bg = "#F1F5F9"
            badge_fg = "#475569"
            badge_border = "#CBD5E1"

        self.lbl_status_badge.config(
            text=badge_text,
            bg=badge_bg,
            fg=badge_fg,
            relief="flat",
            bd=0
        )
        self.lbl_global_badge.config(
            text=badge_text,
            bg=badge_bg,
            fg=badge_fg,
            relief="flat",
            bd=0
        )

        # Cập nhật nút số dòng log
        self.btn_open_log.config(text=f"📋 Xem nhật ký chi tiết ({len(self.log_history)} dòng) ↗")

        # Cập nhật vào cửa sổ popup log nếu đang mở
        if self.log_dialog and tk.Toplevel.winfo_exists(self.log_dialog):
            self.log_dialog.update_status(text, state)

    def _pump_messages(self):
        while not self.msg_queue.empty():
            msg_type, val = self.msg_queue.get()

            if msg_type == "log":
                if isinstance(val, tuple):
                    msg_text, tag = val
                else:
                    msg_text, tag = val, "info"

                if tag == "info":
                    if "[OK]" in msg_text or "[THÀNH CÔNG]" in msg_text:
                        tag = "success"
                    elif "[!]" in msg_text or "[LỖI" in msg_text:
                        tag = "error"
                    elif "[+]" in msg_text:
                        tag = "header"
                    elif ">>>" in msg_text:
                        tag = "warning"

                timestamp = time.strftime("%H:%M:%S")
                log_entry = (timestamp, msg_text, tag)
                self.log_history.append(log_entry)

                # Cập nhật số dòng log trên nút
                self.btn_open_log.config(text=f"📋 Xem nhật ký chi tiết ({len(self.log_history)} dòng) ↗")

                # Bơm trực tiếp vào cửa sổ log nếu đang mở
                if self.log_dialog and tk.Toplevel.winfo_exists(self.log_dialog):
                    self.log_dialog.append_log(timestamp, msg_text, tag)

            elif msg_type == "status":
                if isinstance(val, tuple):
                    text, state = val
                else:
                    text, state = val, "auto"

                text_lower = text.lower()
                if state == "auto":
                    if any(w in text_lower for w in ["lỗi", "error", "thất bại", "không tìm thấy"]):
                        state = "error"
                    elif any(w in text_lower for w in ["đang", "chờ", "quét", "bắt đầu", "chuẩn bị"]):
                        state = "processing"
                    elif any(w in text_lower for w in ["đã ", "xong", "tìm thấy", "thành công", "hoàn tất", "sẵn sàng"]):
                        state = "done"
                    else:
                        state = "done"

                self._update_status_ui(text, state)

            elif msg_type == "progress":
                cur, total = val
                self.progress_bar["maximum"] = total
                self.progress_bar["value"] = cur

            elif msg_type == "test_gemini_done":
                if len(val) == 4:
                    success, ans_or_err, chosen_model, available_models = val
                elif len(val) == 3:
                    success, ans_or_err, auto_switched = val
                    chosen_model = "gemini-2.5-flash" if auto_switched else ""
                    available_models = []
                else:
                    success, ans_or_err = val
                    chosen_model = ""
                    available_models = []

                if hasattr(self, "btn_test_gemini"):
                    self.btn_test_gemini.config(state="normal", text="⚡ Kiểm tra kết nối API")

                if available_models and hasattr(self, "cbo_model"):
                    self.cbo_model["values"] = available_models

                if chosen_model and hasattr(self, "cbo_model"):
                    self.cbo_model.set(chosen_model)
                    self.settings.setdefault("ai", {})["model"] = chosen_model
                    self.settings.setdefault("ai", {})["api_key"] = self.txt_set_apikey.get().strip()
                    self._save_settings()

                if success:
                    self.set_ai_badge("connected", f"🟢 AI: Sẵn sàng ({chosen_model.replace('gemini-', '')})")
                    self.log(f"[OK] Gemini phản hồi thành công (Mô hình: {chosen_model}): '{ans_or_err}'", "success")
                    self.set_status("Kiểm tra kết nối Gemini API thành công!", state="done")
                    model_count_str = f"\n\nĐã nạp {len(available_models)} mô hình khả dụng và tự động lưu cấu hình." if available_models else ""
                    messagebox.showinfo(
                        "Kết nối thành công",
                        f"✅ Gemini API hoạt động hoàn hảo!\n\n"
                        f"• Mô hình kích hoạt: {chosen_model}\n"
                        f"• Phản hồi thử nghiệm: {ans_or_err}"
                        f"{model_count_str}"
                    )
                else:
                    self.set_ai_badge("error", "🔴 AI: Lỗi kết nối")
                    self.log(f"[!] Lỗi kết nối Gemini API: {ans_or_err}", "error")
                    self.set_status("Lỗi kết nối Gemini API.", state="error")
                    messagebox.showerror("Lỗi kết nối", f"Không kết nối được Gemini API:\n\n{ans_or_err}")

            elif msg_type == "ai_health_done":
                success, model_used, err_msg = val
                m_short = model_used.replace("gemini-", "")
                if success:
                    self.set_ai_badge("connected", f"🟢 AI: Sẵn sàng ({m_short})")
                else:
                    self.set_ai_badge("error", "🔴 AI: Lỗi kết nối")

            elif msg_type == "finished":
                self.btn_s_start.config(state="normal")
                self.btn_s_stop.config(state="disabled")
                self.btn_b_start.config(state="normal")
                self.btn_b_stop.config(state="disabled")
                self.btn_b_load.config(state="normal")
                self.progress_bar["value"] = 0
                self._update_status_ui("Đã hoàn tất toàn bộ quá trình xử lý!", "done")
                self._set_single_step("3_done")
                self._set_batch_step("3_done")
                messagebox.showinfo("Hoàn tất", "Đã kết thúc quá trình xử lý văn bản!")
                self.on_h_refresh()

        self.after(100, self._pump_messages)

    def on_stop(self):
        if self.orchestrator:
            self.orchestrator.stop()
            self.log("[!] Đã gửi tín hiệu dừng tới hệ thống...", "warning")
            self.set_status("Đã dừng tiến trình.", state="stopped")

    def on_close_window(self):
        if self.orchestrator:
            self.orchestrator.stop()
        if self.browser_ctrl:
            self.browser_ctrl.close()
        try:
            cleanup_stale_temp_files(self.settings.get("output", {}).get("base_dir"))
        except Exception:
            pass
        self.destroy()


def launch_gui():
    _set_windows_app_id()
    app = QLVBApp()
    app.mainloop()


if __name__ == "__main__":
    launch_gui()

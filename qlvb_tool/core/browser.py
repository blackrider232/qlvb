import os
import sys
import json
import time
import queue
import tempfile
import subprocess
import threading
from pathlib import Path
from typing import Tuple, Optional, Any, List, Set, Callable, Dict


def _find_macos_chrome_executables() -> List[str]:
    """Trả về danh sách đường dẫn thực thi trình duyệt Chromium có sẵn trên macOS."""
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    return [p for p in candidates if os.path.exists(p)]

try:
    from playwright.sync_api import sync_playwright, BrowserContext, Page
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

try:
    import ctypes
    from ctypes import wintypes
    WINDOWS_API_AVAILABLE = True
    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    SW_HIDE = 0
    SW_SHOWNORMAL = 1
    SW_SHOW = 5
    SW_RESTORE = 9
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_APPWINDOW = 0x00040000
    WS_EX_NOACTIVATE = 0x08000000
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_FRAMECHANGED = 0x0020
    SWP_SHOWWINDOW = 0x0040
    SWP_HIDEWINDOW = 0x0080
    GWL_STYLE = -16
    WS_SYSMENU = 0x00080000
    WS_CAPTION = 0x00C00000
    GW_OWNER = 4
    SPI_GETWORKAREA = 0x0030

    if hasattr(user32, "GetWindowLongPtrW") and hasattr(user32, "SetWindowLongPtrW"):
        _win_get_long = user32.GetWindowLongPtrW
        _win_set_long = user32.SetWindowLongPtrW
    else:
        _win_get_long = user32.GetWindowLongW
        _win_set_long = user32.SetWindowLongW
    _win_get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    _win_get_long.restype = ctypes.c_ssize_t
    _win_set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _win_set_long.restype = ctypes.c_ssize_t
except Exception:
    WINDOWS_API_AVAILABLE = False

try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False

QLVB_BROWSER_FLAG = "--qlvb-managed-browser"


def _get_window_exstyle(hwnd: int) -> int:
    if not WINDOWS_API_AVAILABLE or not user32.IsWindow(hwnd):
        return 0
    try:
        return int(_win_get_long(hwnd, GWL_EXSTYLE))
    except Exception:
        return 0


def _set_window_exstyle(hwnd: int, style: int):
    if not WINDOWS_API_AVAILABLE or not user32.IsWindow(hwnd):
        return
    try:
        _win_set_long(hwnd, GWL_EXSTYLE, style)
    except Exception:
        pass


def _restore_taskbar_style(hwnd: int):
    """Khôi phục cờ Taskbar (WS_EX_APPWINDOW) và gỡ WS_EX_TOOLWINDOW cho cửa sổ."""
    if not WINDOWS_API_AVAILABLE or not user32.IsWindow(hwnd):
        return
    ex_style = _get_window_exstyle(hwnd)
    new_style = (ex_style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
    if new_style != ex_style:
        _set_window_exstyle(hwnd, new_style)


def _get_window_style(hwnd: int) -> int:
    if not WINDOWS_API_AVAILABLE or not user32.IsWindow(hwnd):
        return 0
    try:
        return int(_win_get_long(hwnd, GWL_STYLE))
    except Exception:
        return 0


def _get_window_class(hwnd: int) -> str:
    if not WINDOWS_API_AVAILABLE or not user32.IsWindow(hwnd):
        return ""
    try:
        cname = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cname, 256)
        return cname.value or ""
    except Exception:
        return ""


def _get_window_title(hwnd: int) -> str:
    if not WINDOWS_API_AVAILABLE or not user32.IsWindow(hwnd):
        return ""
    try:
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value or ""
    except Exception:
        return ""


def _is_main_browser_window(hwnd: int) -> bool:
    """Chỉ nhận cửa sổ trình duyệt Chrome/Edge thực thụ (loại trừ Chrome_WidgetWin_0, cửa sổ con/rỗng/không kích hoạt)."""
    if not WINDOWS_API_AVAILABLE or not user32.IsWindow(hwnd):
        return False
    if _get_window_class(hwnd) != "Chrome_WidgetWin_1":
        return False
    if user32.GetWindow(hwnd, GW_OWNER) != 0:
        return False
    if (_get_window_style(hwnd) & (WS_CAPTION | WS_SYSMENU)) != (WS_CAPTION | WS_SYSMENU):
        return False
    if _get_window_exstyle(hwnd) & WS_EX_NOACTIVATE:
        return False
    if not _get_window_title(hwnd).strip():
        return False
    return True


def _get_work_area() -> Tuple[int, int, int, int]:
    """Lấy vùng làm việc khả dụng (trừ Taskbar) dưới dạng (left, top, width, height)."""
    if not WINDOWS_API_AVAILABLE:
        return (0, 0, 1280, 800)
    try:
        rect = wintypes.RECT()
        if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w > 0 and h > 0:
                return (int(rect.left), int(rect.top), int(w), int(h))
    except Exception:
        pass
    sw = user32.GetSystemMetrics(0) or 1280
    sh = user32.GetSystemMetrics(1) or 800
    return (0, 0, int(sw), int(sh))


def get_browser_pids(profile_dir: Optional[str] = None, instance_tag: Optional[str] = None) -> Set[int]:
    """Tìm danh sách PID của Chrome/Edge thuộc riêng QLVB (ưu tiên instance_tag và profile chỉ định)."""
    if not PSUTIL_AVAILABLE:
        return set()
    prof_norm = os.path.abspath(os.path.expanduser(profile_dir)).lower() if profile_dir else ""
    prof_slash = prof_norm.replace("\\", "/") if prof_norm else ""
    instance_arg = f"--qlvb-instance={instance_tag}".lower() if instance_tag else ""

    exact_pids = set()
    matched_pids = set()
    for p in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            pname = (p.info.get('name') or "").lower()
            if not any(b in pname for b in ("chrome", "msedge", "chromium")):
                continue
            cmd = " ".join(p.info.get('cmdline') or []).lower()
            if not cmd:
                continue
            if instance_arg and instance_arg in cmd:
                exact_pids.add(p.info['pid'])
                continue
            if QLVB_BROWSER_FLAG in cmd:
                matched_pids.add(p.info['pid'])
            elif prof_norm and (prof_norm in cmd or (prof_slash and prof_slash in cmd)):
                matched_pids.add(p.info['pid'])
        except Exception:
            continue
    return exact_pids if exact_pids else matched_pids


def find_browser_hwnds(
    profile_dir: Optional[str] = None,
    instance_tag: Optional[str] = None,
    main_only: bool = True
) -> List[int]:
    """Tìm danh sách HWND cửa sổ Chrome/Edge thuộc QLVB đang chạy (mặc định chỉ lấy cửa sổ chính)."""
    if not WINDOWS_API_AVAILABLE:
        return []
    filter_by_pid = bool(profile_dir or instance_tag)
    target_pids = get_browser_pids(profile_dir, instance_tag=instance_tag) if filter_by_pid else set()
    if filter_by_pid and not target_pids:
        return []

    hwnds = []

    def enum_proc(hwnd, lparam):
        if not user32.IsWindow(hwnd):
            return True
        if main_only:
            if not _is_main_browser_window(hwnd):
                return True
        else:
            if "Chrome_WidgetWin" not in _get_window_class(hwnd):
                return True

        if filter_by_pid:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in target_pids:
                hwnds.append(hwnd)
        else:
            hwnds.append(hwnd)
        return True

    cb = WNDENUMPROC(enum_proc)
    user32.EnumWindows(cb, 0)

    def _priority_key(h: int) -> int:
        title = _get_window_title(h).lower()
        return 0 if ("quản lý văn bản" in title or "qlvb" in title) else 1

    hwnds.sort(key=_priority_key)
    return hwnds


def find_auxiliary_browser_hwnds(
    profile_dir: Optional[str] = None,
    instance_tag: Optional[str] = None
) -> List[int]:
    """Tìm các cửa sổ popup/flyout phụ (Download bubble, Downloads Hub...) đang hiện thuộc riêng tiến trình QLVB."""
    if not WINDOWS_API_AVAILABLE or not (profile_dir or instance_tag):
        return []
    target_pids = get_browser_pids(profile_dir, instance_tag=instance_tag)
    if not target_pids:
        return []

    hwnds = []

    def enum_proc(hwnd, lparam):
        if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
            return True
        cls = _get_window_class(hwnd)
        if cls not in ("Chrome_WidgetWin_1", "Chrome_WidgetWin_2"):
            return True
        if _is_main_browser_window(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in target_pids:
            hwnds.append(hwnd)
        return True

    cb = WNDENUMPROC(enum_proc)
    user32.EnumWindows(cb, 0)
    return hwnds


def ensure_silent_download_preferences(profile_dir: str) -> bool:
    """
    Ép cấu hình Preferences cho Chrome/Edge trước khi mở trình duyệt:
    - Tắt hỏi nơi lưu / nút xác nhận tải (Ask me what to do with each download)
    - Tắt Download Bubble (Chrome) và Downloads Hub popup (Edge)
    - Tắt SmartScreen/SafeBrowsing download warning và Quick View Office trên web
    - Cấp sẵn quyền tải nhiều file tự động (automatic_downloads) cho QLVB Hà Nội
    """
    if not profile_dir:
        return False
    try:
        prof_root = Path(profile_dir).expanduser().resolve()
        prof_root.mkdir(parents=True, exist_ok=True)
        default_dl_dir = str((Path(tempfile.gettempdir()) / "qlvb_browser_dl").resolve())
        os.makedirs(default_dl_dir, exist_ok=True)

        target_subdirs = [prof_root / "Default"]
        for entry in prof_root.iterdir():
            if entry.is_dir() and entry.name.startswith("Profile ") and entry not in target_subdirs:
                target_subdirs.append(entry)

        def _merge_dict(dst: dict, updates: dict):
            for k, v in updates.items():
                if isinstance(v, dict) and isinstance(dst.get(k), dict):
                    _merge_dict(dst[k], v)
                else:
                    dst[k] = v

        for sub in target_subdirs:
            sub.mkdir(parents=True, exist_ok=True)
            prefs_path = sub / "Preferences"
            data = {}
            if prefs_path.exists():
                try:
                    with open(prefs_path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                        if isinstance(loaded, dict):
                            data = loaded
                except Exception:
                    data = {}

            updates = {
                "download": {
                    "prompt_for_download": False,
                    "directory_upgrade": True,
                    "open_pdf_in_system_reader": False,
                    "bubble_enabled": False,
                    "default_directory": default_dl_dir,
                },
                "download_bubble": {
                    "partial_view_enabled": False,
                },
                "savefile": {
                    "default_directory": default_dl_dir,
                    "type": 0,
                },
                "browser": {
                    "show_hub_popup_on_download_start": False,
                },
                "edge": {
                    "quick_view_office_files_enabled": False,
                },
                "office": {
                    "quick_view_enabled": False,
                    "open_office_files_in_browser": False,
                },
                "plugins": {
                    "always_open_pdf_externally": True,
                },
                "safebrowsing": {
                    "enabled": False,
                    "enhanced": False,
                },
                "background_mode": {
                    "enabled": False,
                },
                "profile": {
                    "default_content_setting_values": {
                        "automatic_downloads": 1,
                        "popups": 1,
                    },
                    "content_settings": {
                        "exceptions": {
                            "automatic_downloads": {
                                "https://quanlyvanban.hanoi.gov.vn,*": {"last_modified": "0", "setting": 1},
                                "[*.]hanoi.gov.vn,*": {"last_modified": "0", "setting": 1},
                            },
                            "popups": {
                                "https://quanlyvanban.hanoi.gov.vn,*": {"last_modified": "0", "setting": 1},
                                "[*.]hanoi.gov.vn,*": {"last_modified": "0", "setting": 1},
                            },
                        }
                    },
                },
            }
            _merge_dict(data, updates)

            tmp_path = sub / f"Preferences.{os.getpid()}.qlvb_tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp_path, prefs_path)

        return True
    except Exception:
        return False


def center_and_popup_hwnds(hwnds: List[int], width: int = 560, height: int = 740):
    """Đặt vị trí cửa sổ Chrome chính về dạng pop-up ở giữa vùng làm việc và hiện trên Taskbar."""
    if not WINDOWS_API_AVAILABLE or not hwnds:
        return
    valid_hwnds = [h for h in hwnds if user32.IsWindow(h) and _is_main_browser_window(h)]
    if not valid_hwnds:
        return

    wa_x, wa_y, wa_w, wa_h = _get_work_area()
    w = min(width, max(420, int(wa_w * 0.9)))
    h = min(height, max(520, int(wa_h * 0.9)))
    x = wa_x + max(10, (wa_w - w) // 2)
    y = wa_y + max(10, (wa_h - h) // 2)

    for hwnd in valid_hwnds[:1]:
        try:
            _restore_taskbar_style(hwnd)
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetWindowPos(hwnd, 0, x, y, w, h, SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW)
            user32.ShowWindow(hwnd, SW_SHOW)
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass


def hide_browser_hwnds(hwnds: List[int]):
    """Ẩn hoàn toàn cửa sổ Chrome/Edge (và popup phụ) khỏi màn hình, Taskbar và Alt+Tab."""
    if not WINDOWS_API_AVAILABLE or not hwnds:
        return
    for hwnd in hwnds:
        try:
            if not user32.IsWindow(hwnd):
                continue
            user32.ShowWindow(hwnd, SW_HIDE)
            ex_style = _get_window_exstyle(hwnd)
            new_style = (ex_style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
            if new_style != ex_style:
                _set_window_exstyle(hwnd, new_style)
            user32.SetWindowPos(
                hwnd,
                0,
                -32000,
                -32000,
                0,
                0,
                SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_HIDEWINDOW
            )
            user32.ShowWindow(hwnd, SW_HIDE)
        except Exception:
            pass


class BrowserController:
    """
    Điều khiển trình duyệt Google Chrome / Microsoft Edge qua Playwright.
    Sử dụng một Worker Thread chuyên trách để đảm bảo 100% Thread-Safety cho GUI Tkinter.
    Hỗ trợ chế độ Pop-up đăng nhập gọn gàng và tự động ẩn hoàn toàn vào chạy ngầm.
    """

    def __init__(
        self,
        profile_dir: str = "~/.qlvb_project_profile",
        channel: str = "chrome",
        headless: bool = False,
        timeout_ms: int = 30000
    ):
        self.profile_dir = str(Path(profile_dir).expanduser().resolve())
        self.channel = channel
        self.headless = headless
        self.timeout_ms = timeout_ms

        self.playwright = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self.is_hidden: bool = False
        self._context_closed: bool = False
        self._instance_tag: str = f"{os.getpid()}_{id(self)}"

        self._window_lock = threading.Lock()
        self._watcher_lock = threading.Lock()
        self._watcher_active: bool = False
        self._watcher_thread: Optional[threading.Thread] = None

        self._hide_guard_event = threading.Event()
        self._stop_guard: bool = False
        self._guard_thread = threading.Thread(target=self._hide_guard_loop, daemon=True)
        self._guard_thread.start()

        self._cmd_queue = queue.Queue()
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()

    def _hide_guard_loop(self):
        """Canh gác ngầm: tự động ẩn lại nếu Chrome/Edge mở popup/Downloads Hub/hiện icon dưới Taskbar khi is_hidden=True."""
        while not self._stop_guard:
            self._hide_guard_event.wait(timeout=0.5)
            if self._stop_guard:
                break
            with self._window_lock:
                if self.is_hidden and self.context and WINDOWS_API_AVAILABLE:
                    try:
                        hwnds = find_browser_hwnds(self.profile_dir, instance_tag=self._instance_tag, main_only=True)
                        to_hide = []
                        for hwnd in hwnds:
                            if not user32.IsWindow(hwnd):
                                continue
                            ex_style = _get_window_exstyle(hwnd)
                            if (
                                user32.IsWindowVisible(hwnd)
                                or (ex_style & WS_EX_APPWINDOW)
                                or not (ex_style & WS_EX_TOOLWINDOW)
                            ):
                                to_hide.append(hwnd)
                        aux_hwnds = find_auxiliary_browser_hwnds(self.profile_dir, instance_tag=self._instance_tag)
                        for aux_h in aux_hwnds:
                            if aux_h not in to_hide:
                                to_hide.append(aux_h)
                        if to_hide:
                            hide_browser_hwnds(to_hide)
                    except Exception:
                        pass
            if self.is_hidden:
                time.sleep(0.2)

    def _worker_loop(self):
        """Vòng lặp chuyên trách duy trì kết nối Playwright trên 1 thread duy nhất."""
        while True:
            task = self._cmd_queue.get()
            if task is None:
                break
            func, args, kwargs, reply_q = task
            try:
                res = func(*args, **kwargs)
                reply_q.put((True, res))
            except Exception as e:
                reply_q.put((False, e))

    def run_task(self, func, *args, timeout: float = 60.0, **kwargs) -> Any:
        """Gửi task vào worker thread của Playwright và chờ kết quả an toàn."""
        if threading.current_thread() == self._worker_thread:
            return func(*args, **kwargs)
        reply_q = queue.Queue()
        self._cmd_queue.put((func, args, kwargs, reply_q))
        success, val = reply_q.get(timeout=timeout)
        if success:
            return val
        raise val

    def _reset_dead_context(self):
        """Đưa trạng thái trình duyệt về sạch khi cửa sổ Chrome bị người dùng đóng."""
        self._context_closed = True
        self.context = None
        self.page = None
        self.is_hidden = False
        self._hide_guard_event.clear()

    def _is_alive_impl(self) -> bool:
        """Kiểm tra xem BrowserContext và ít nhất 1 tab còn mở hay không (chạy trên worker thread)."""
        if not self.context or self._context_closed:
            return False
        try:
            pages = self.context.pages
            alive_pages = [p for p in pages if not getattr(p, "is_closed", lambda: False)()]
            if alive_pages:
                return True
            self._reset_dead_context()
            return False
        except Exception:
            self._reset_dead_context()
            return False

    def is_alive(self) -> bool:
        """Kiểm tra an toàn xem phiên trình duyệt còn sống hay đã bị đóng."""
        if not self.context or self._context_closed:
            return False
        try:
            return bool(self.run_task(self._is_alive_impl, timeout=10.0))
        except Exception:
            return False

    def start(self, target_url: str = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi", start_hidden: bool = False) -> Tuple[Optional[BrowserContext], Optional[Page]]:
        """Khởi động trình duyệt trên worker thread."""
        return self.run_task(self._start_impl, target_url, start_hidden, timeout=45.0)

    def _start_impl(self, target_url: str, start_hidden: bool = False):
        if not PLAYWRIGHT_AVAILABLE:
            raise ImportError("Cần cài đặt playwright: pip install playwright && playwright install")

        if self._is_alive_impl():
            alive_pages = [p for p in self.context.pages if not getattr(p, "is_closed", lambda: False)()]
            self.page = alive_pages[0]
            relaunch_needed = False
            if target_url:
                try:
                    self.page.goto(target_url, timeout=self.timeout_ms)
                except Exception as e:
                    if "closed" in str(e).lower():
                        self._reset_dead_context()
                        relaunch_needed = True
            if not relaunch_needed:
                if start_hidden:
                    self.hide_browser()
                else:
                    self.show_browser(as_popup=True)
                return self.context, self.page
        elif self.context is not None or self._context_closed:
            self._reset_dead_context()

        if not self.playwright:
            self.playwright = sync_playwright().start()

        # Cấu hình cửa sổ Pop-up nhỏ gọn 560x740, không hiện thanh thông báo automation/download bubble và không khôi phục session cũ
        args = [
            "--window-size=560,740",
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--hide-crash-restore-bubble",
            "--disable-session-crashed-bubble",
            "--no-restore-session-state",
            "--disable-background-mode",
            "--disable-popup-blocking",
            "--safebrowsing-disable-download-protection",
            "--safebrowsing-disable-auto-update",
            "--disable-client-side-phishing-detection",
            "--suppress-message-centers",
            "--disable-features=InsecureDownloadWarnings,DownloadBubble,DownloadBubbleV2,msDownloadsHub,msEdgeDownloadsHub",
            QLVB_BROWSER_FLAG,
            f"--qlvb-instance={self._instance_tag}",
            "--disk-cache-size=52428800",
        ]
        if start_hidden:
            args.append("--window-position=-32000,-32000")

        ensure_silent_download_preferences(self.profile_dir)

        channels = [self.channel]
        if self.channel == "chrome":
            channels.append("msedge")
        elif self.channel == "msedge":
            channels.append("chrome")

        def _launch_persistent(ch_name: Optional[str], use_sandbox: bool, executable_path: Optional[str] = None):
            opts = {
                "user_data_dir": self.profile_dir,
                "headless": self.headless,
                "chromium_sandbox": use_sandbox,
                "accept_downloads": True,
                "no_viewport": True,
                "ignore_default_args": ["--enable-automation"],
                "args": args,
            }
            if ch_name:
                opts["channel"] = ch_name
            if executable_path:
                opts["executable_path"] = executable_path
            return self.playwright.chromium.launch_persistent_context(**opts)

        for ch in list(channels) + [None]:
            for use_sandbox in (True, False):
                try:
                    self.context = _launch_persistent(ch, use_sandbox)
                    break
                except Exception:
                    continue
            if self.context:
                break

        if not self.context and sys.platform == "darwin":
            for exe_path in _find_macos_chrome_executables():
                for use_sandbox in (True, False):
                    try:
                        self.context = _launch_persistent(None, use_sandbox, executable_path=exe_path)
                        break
                    except Exception:
                        continue
                if self.context:
                    break

        self._context_closed = False
        self.context.set_default_timeout(self.timeout_ms)

        # Chặn trang gọi window.close()
        self.context.add_init_script("""
        try { window.close = function() { console.log('Chặn window.close()'); }; } catch(e) {}
        """)

        def _on_ctx_close(_ctx=None):
            self._reset_dead_context()

        try:
            self.context.on("close", _on_ctx_close)
        except Exception:
            pass

        def _on_ctx_page(new_p):
            if self.is_hidden:
                try:
                    self.hide_browser()
                except Exception:
                    pass

        self.context.on("page", _on_ctx_page)

        pages = self.context.pages
        self.page = pages[0] if pages else self.context.new_page()
        if len(pages) > 1:
            for extra_p in pages[1:]:
                try:
                    extra_p.close()
                except Exception:
                    pass

        # Cấp sẵn quyền tải nhiều file tự động qua CDP cho tên miền QLVB
        try:
            cdp = self.context.new_cdp_session(self.page)
            try:
                cdp.send("Browser.grantPermissions", {
                    "origin": "https://quanlyvanban.hanoi.gov.vn",
                    "permissions": ["automaticDownloads"]
                })
            finally:
                try:
                    cdp.detach()
                except Exception:
                    pass
        except Exception:
            pass

        if start_hidden:
            self.hide_browser()

        if target_url:
            try:
                self.page.goto(target_url, timeout=self.timeout_ms)
            except Exception:
                pass
            if not start_hidden:
                try:
                    self.page.bring_to_front()
                except Exception:
                    pass

        time.sleep(0.3)
        if start_hidden:
            self.hide_browser()
        else:
            self.show_browser(as_popup=True)

        return self.context, self.page

    def _fit_login_popup_impl(self) -> bool:
        """Căn chỉnh CSS và kích thước cửa sổ Chrome vừa khít khung đăng nhập QLVB (chỉ chạy trên worker thread)."""
        if not self._is_alive_impl():
            return False
        try:
            page = self._get_current_page_impl()
        except Exception:
            page = self.page
        if not page:
            return False

        try:
            metrics = page.evaluate("""() => {
                const loginBox = document.querySelector('.wrap-login .box-login');
                const loginForm = document.querySelector('#form_login_qlvb');
                const pw = document.querySelector("input[type='password']");
                if (!pw || (!loginBox && !loginForm)) {
                    return null;
                }
                const style = pw.getBoundingClientRect();
                if (style.width === 0 && style.height === 0) {
                    return null;
                }

                let styleEl = document.getElementById('qlvb-login-crop-style');
                if (!styleEl) {
                    styleEl = document.createElement('style');
                    styleEl.id = 'qlvb-login-crop-style';
                    styleEl.textContent = `
                        html, body { overflow: auto !important; }
                        .wrap-login {
                            min-height: 100vh !important;
                            height: auto !important;
                            display: flex !important;
                            align-items: safe center !important;
                            justify-content: center !important;
                            padding: 12px !important;
                        }
                        .wrap-login .login-canvas {
                            width: 100% !important;
                            height: auto !important;
                            min-height: 0 !important;
                            align-items: safe center !important;
                            justify-content: center !important;
                        }
                        .wrap-login .box-login {
                            width: 100% !important;
                            max-width: 470px !important;
                            margin: 0 auto !important;
                        }
                        .wrap-login .box-login .wrap {
                            padding: 20px 26px !important;
                            border-width: 6px !important;
                            border-radius: 22px !important;
                        }
                        .wrap-login .box-login .head {
                            margin-bottom: 12px !important;
                            row-gap: 6px !important;
                        }
                        .wrap-login .box-login .head img {
                            height: 46px !important;
                        }
                        .wrap-login .box-login .form-group {
                            margin-bottom: 10px !important;
                        }
                        .wrap-login .box-login .app-link {
                            display: none !important;
                        }
                    `;
                    document.head.appendChild(styleEl);
                }

                const box = document.querySelector('.box-login .wrap')
                    || document.querySelector('.box-login')
                    || loginForm;
                if (!box) {
                    return null;
                }
                void box.offsetHeight;
                const rect = box.getBoundingClientRect();
                const chromeW = Math.max(16, (window.outerWidth || 0) - (window.innerWidth || 0));
                const chromeH = Math.max(76, (window.outerHeight || 0) - (window.innerHeight || 0));

                const userInput = document.getElementById('userName');
                if (userInput && !userInput.value) {
                    try { userInput.focus(); } catch (e) {}
                }

                return {
                    boxW: Math.ceil(rect.width),
                    boxH: Math.ceil(rect.height),
                    chromeW: Math.ceil(chromeW),
                    chromeH: Math.ceil(chromeH),
                    availLeft: Math.round(window.screen.availLeft || 0),
                    availTop: Math.round(window.screen.availTop || 0),
                    availW: Math.round(window.screen.availWidth || 1280),
                    availH: Math.round(window.screen.availHeight || 800)
                };
            }""")
        except Exception:
            return False

        if not metrics or not isinstance(metrics, dict):
            return False

        try:
            avail_w = max(640, int(metrics.get("availW") or 1280))
            avail_h = max(480, int(metrics.get("availH") or 800))
            avail_left = int(metrics.get("availLeft") or 0)
            avail_top = int(metrics.get("availTop") or 0)
            box_w = int(metrics.get("boxW") or 460)
            box_h = int(metrics.get("boxH") or 540)
            chrome_w = int(metrics.get("chromeW") or 16)
            chrome_h = int(metrics.get("chromeH") or 88)

            pad_x = 36
            pad_y = 32
            target_w = min(int(avail_w * 0.92), max(460, box_w + pad_x + chrome_w))
            target_h = min(int(avail_h * 0.92), max(520, box_h + pad_y + chrome_h))
            target_left = avail_left + max(0, (avail_w - target_w) // 2)
            target_top = avail_top + max(0, (avail_h - target_h) // 2)

            cdp = self.context.new_cdp_session(page)
            try:
                win_info = cdp.send("Browser.getWindowForTarget")
                win_id = win_info.get("windowId") if isinstance(win_info, dict) else None
                if win_id is not None:
                    cur_state = (win_info.get("bounds") or {}).get("windowState", "normal")
                    if cur_state != "normal":
                        cdp.send("Browser.setWindowBounds", {
                            "windowId": win_id,
                            "bounds": {"windowState": "normal"}
                        })
                    cdp.send("Browser.setWindowBounds", {
                        "windowId": win_id,
                        "bounds": {
                            "left": int(target_left),
                            "top": int(target_top),
                            "width": int(target_w),
                            "height": int(target_h),
                            "windowState": "normal"
                        }
                    })
                    return True
            finally:
                try:
                    cdp.detach()
                except Exception:
                    pass
        except Exception:
            return False

        return False

    def fit_login_popup(self) -> bool:
        """Căn chỉnh kích thước cửa sổ Pop-up vừa khít ô đăng nhập QLVB."""
        if not self.context or self._context_closed:
            return False
        try:
            return bool(self.run_task(self._fit_login_popup_impl, timeout=10.0))
        except Exception:
            return False

    def _restore_desktop_bounds_impl(self) -> bool:
        """Khôi phục kích thước desktop tiêu chuẩn (1280x900) để form Tra cứu QLVB không bị co hẹp như pop-up đăng nhập."""
        if not self._is_alive_impl():
            return False
        try:
            page = self._get_current_page_impl()
        except Exception:
            page = self.page
        if not page:
            return False
        try:
            page.evaluate("""() => {
                const st = document.getElementById('qlvb-login-crop-style');
                if (st) st.remove();
            }""")
        except Exception:
            pass

        try:
            cdp = self.context.new_cdp_session(page)
            try:
                win_info = cdp.send("Browser.getWindowForTarget")
                win_id = win_info.get("windowId") if isinstance(win_info, dict) else None
                if win_id is not None:
                    bounds = (win_info.get("bounds") or {}) if isinstance(win_info, dict) else {}
                    cur_w = int(bounds.get("width") or 0)
                    cur_h = int(bounds.get("height") or 0)
                    if cur_w < 1100 or cur_h < 760:
                        new_bounds = {
                            "width": 1280,
                            "height": 900,
                        }
                        if self.is_hidden:
                            new_bounds["left"] = -32000
                            new_bounds["top"] = -32000
                        cdp.send("Browser.setWindowBounds", {
                            "windowId": win_id,
                            "bounds": new_bounds
                        })
                    if self.is_hidden:
                        hwnds = find_browser_hwnds(self.profile_dir, instance_tag=self._instance_tag, main_only=True)
                        aux_hwnds = find_auxiliary_browser_hwnds(self.profile_dir, instance_tag=self._instance_tag)
                        hide_browser_hwnds(hwnds + aux_hwnds)
                    return True
            finally:
                try:
                    cdp.detach()
                except Exception:
                    pass
        except Exception:
            return False
        return False

    def _cdp_set_window_state_impl(self, state: str) -> bool:
        """Đổi trạng thái cửa sổ Chrome (minimized/normal) qua CDP trên worker thread."""
        if not self._is_alive_impl():
            return False
        try:
            page = self._get_current_page_impl()
        except Exception:
            page = self.page
        if not page:
            return False

        cdp = None
        try:
            cdp = self.context.new_cdp_session(page)
            win_info = cdp.send("Browser.getWindowForTarget")
            win_id = win_info.get("windowId") if isinstance(win_info, dict) else None
            if win_id is not None:
                cdp.send("Browser.setWindowBounds", {
                    "windowId": win_id,
                    "bounds": {"windowState": state}
                })
                if state == "normal":
                    try:
                        page.bring_to_front()
                    except Exception:
                        pass
                return True
        except Exception:
            return False
        finally:
            if cdp is not None:
                try:
                    cdp.detach()
                except Exception:
                    pass
        return False

    def _cdp_set_window_state(self, state: str) -> bool:
        """Gọi đổi trạng thái cửa sổ Chrome qua CDP an toàn từ mọi luồng."""
        if not self.context or self._context_closed:
            return False
        try:
            return bool(self.run_task(self._cdp_set_window_state_impl, state, timeout=5.0))
        except Exception:
            return False

    def _macos_activate_browser(self):
        """Đưa tiến trình Chrome lên trước trên macOS (best-effort)."""
        if sys.platform != "darwin":
            return
        try:
            pids = get_browser_pids(self.profile_dir, instance_tag=self._instance_tag)
            if pids:
                pid = next(iter(pids))
                script = f'tell application "System Events" to set frontmost of (first process whose unix id is {int(pid)}) to true'
            else:
                script = 'tell application "Google Chrome" to activate'
            subprocess.run(
                ["osascript", "-e", script],
                timeout=2,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    def hide_browser(self):
        """Ẩn hoàn toàn cửa sổ Chrome/Edge và popup phụ vào tiến trình chạy ngầm."""
        with self._window_lock:
            self.is_hidden = True
            hwnds = find_browser_hwnds(self.profile_dir, instance_tag=self._instance_tag, main_only=True)
            aux_hwnds = find_auxiliary_browser_hwnds(self.profile_dir, instance_tag=self._instance_tag)
            hide_browser_hwnds(hwnds + aux_hwnds)
            self._hide_guard_event.set()
        if not WINDOWS_API_AVAILABLE and sys.platform == "darwin":
            self._cdp_set_window_state("minimized")

    def show_browser(self, as_popup: bool = True):
        """Hiển thị lại trình duyệt Chrome/Edge (dưới dạng Pop-up ở giữa màn hình)."""
        hwnds = []
        with self._window_lock:
            self._hide_guard_event.clear()
            self.is_hidden = False
            hwnds = find_browser_hwnds(self.profile_dir, instance_tag=self._instance_tag, main_only=True)
            if as_popup:
                center_and_popup_hwnds(hwnds, width=560, height=740)
            else:
                if WINDOWS_API_AVAILABLE:
                    wa_x, wa_y, wa_w, wa_h = _get_work_area()
                    w = min(1280, max(800, int(wa_w * 0.9)))
                    h = min(860, max(600, int(wa_h * 0.9)))
                    x = wa_x + max(10, (wa_w - w) // 2)
                    y = wa_y + max(10, (wa_h - h) // 2)
                    for hwnd in hwnds[:1]:
                        try:
                            if not user32.IsWindow(hwnd):
                                continue
                            _restore_taskbar_style(hwnd)
                            user32.ShowWindow(hwnd, SW_RESTORE)
                            user32.SetWindowPos(hwnd, 0, x, y, w, h, SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW)
                            user32.ShowWindow(hwnd, SW_SHOW)
                            user32.SetForegroundWindow(hwnd)
                        except Exception:
                            pass

        if not WINDOWS_API_AVAILABLE and sys.platform == "darwin":
            self._cdp_set_window_state("normal")

        if as_popup and self.context and not self._context_closed:
            self.fit_login_popup()
            if hwnds and WINDOWS_API_AVAILABLE:
                try:
                    if user32.IsWindow(hwnds[0]):
                        user32.SetForegroundWindow(hwnds[0])
                except Exception:
                    pass
            elif not WINDOWS_API_AVAILABLE and sys.platform == "darwin":
                self._macos_activate_browser()
        elif not WINDOWS_API_AVAILABLE and sys.platform == "darwin":
            self._macos_activate_browser()

    def toggle_browser(self) -> bool:
        """Đảo trạng thái Ẩn/Hiện của trình duyệt. Trả về True nếu đang ẩn, False nếu đang hiện."""
        if self.is_hidden:
            self.show_browser(as_popup=True)
            return False
        else:
            self.hide_browser()
            return True

    def get_current_page(self) -> Page:
        """Lấy tab trình duyệt đang hoạt động (active / focused page)."""
        return self.run_task(self._get_current_page_impl, timeout=15.0)

    def _get_current_page_impl(self) -> Page:
        if not self._is_alive_impl():
            self._reset_dead_context()
            self._start_impl("https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi", start_hidden=False)
            return self.page

        pages = [p for p in self.context.pages if not getattr(p, "is_closed", lambda: False)()]
        if not pages:
            try:
                self.page = self.context.new_page()
                return self.page
            except Exception:
                self._reset_dead_context()
                self._start_impl("https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi", start_hidden=False)
                return self.page

        # 1. Tìm tab có tiêu đề hoặc URL chứa 'tra cứu' hoặc có form tra cứu
        for p in reversed(pages):
            try:
                title = (p.title() or "").lower()
                url = (p.url or "").lower()
                if "tra cứu" in title or "m4708" in url or "tfbm5b5x" in url or "tracuu" in url:
                    self.page = p
                    return p
                if p.locator("#txt_trichyeu, #dt_basic, #btnClickLoading").count() > 0:
                    self.page = p
                    return p
            except Exception:
                continue

        # 2. Tìm tab có domain quanlyvanban.hanoi.gov.vn
        for p in reversed(pages):
            try:
                url = (p.url or "").lower()
                if "quanlyvanban.hanoi.gov.vn" in url and "about:blank" not in url:
                    self.page = p
                    return p
            except Exception:
                continue

        # 3. Mặc định lấy tab cuối cùng
        self.page = pages[-1] if pages else self.context.new_page()
        return self.page

    def is_logged_in(self) -> bool:
        """Kiểm tra xem người dùng đã đăng nhập vào hệ thống thành công chưa."""
        if not self.is_alive():
            return False
        try:
            return self.run_task(self._is_logged_in_impl, timeout=15.0)
        except Exception:
            return False

    def _is_logged_in_impl(self) -> bool:
        if self.context is not None and not self._is_alive_impl():
            return False
        try:
            page = self._get_current_page_impl()
        except Exception:
            return False
        if not page:
            return False
        try:
            url = page.url.lower()
            if "quanlyvanban.hanoi.gov.vn" not in url:
                return False

            if "dangnhap" in url or "login" in url or "sso" in url or "auth" in url:
                return False

            has_pw = page.locator("input[type='password']:visible").count() > 0
            if has_pw:
                return False

            has_expired = page.evaluate("""() => {
                const text = document.body ? document.body.innerText.toLowerCase() : '';
                return text.includes('hết hạn phiên') || text.includes('phiên làm việc đã kết thúc') || text.includes('vui lòng đăng nhập lại');
            }""")
            if has_expired:
                return False

            return True
        except Exception:
            return False

    def wait_for_login(self, timeout: float = 300.0, poll_interval: float = 1.0, on_tick: Optional[Callable[[int], None]] = None) -> bool:
        """
        Chờ người dùng đăng nhập thành công.
        Khi nhận diện đã đăng nhập, tự động ẩn trình duyệt vào chạy ngầm và trả về True.
        """
        start_time = time.time()
        if not self.is_alive():
            return False
        try:
            if self.is_logged_in():
                self.hide_browser()
                return True
        except Exception:
            pass

        self.show_browser(as_popup=True)

        elapsed = 0
        while time.time() - start_time < timeout:
            if not self.is_alive():
                return False
            time.sleep(poll_interval)
            elapsed += int(poll_interval)
            if not self.is_alive():
                return False
            if on_tick:
                try:
                    on_tick(elapsed)
                except Exception:
                    pass
            try:
                if self.is_logged_in():
                    time.sleep(0.5)
                    self.hide_browser()
                    return True
            except Exception:
                if not self.is_alive():
                    return False

        return False

    def start_login_watcher(
        self,
        on_success: Optional[Callable[[], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_closed: Optional[Callable[[], None]] = None
    ):
        """Khởi chạy luồng theo dõi đăng nhập ngầm. Tự động ẩn cửa sổ ngay khi đăng nhập xong."""
        with self._watcher_lock:
            if self._watcher_active and self._watcher_thread and self._watcher_thread.is_alive():
                self.show_browser(as_popup=True)
                return self._watcher_thread
            self._watcher_active = True

        def _watcher():
            try:
                if not self.is_alive():
                    if on_closed:
                        on_closed()
                    return

                if on_status:
                    on_status("Đang mở Pop-up đăng nhập...")
                self.show_browser(as_popup=True)

                try:
                    if self.is_logged_in():
                        self.hide_browser()
                        if on_success:
                            on_success()
                        return
                except Exception:
                    pass

                if on_status:
                    on_status("Đang chờ đăng nhập trên cửa sổ Pop-up...")

                while True:
                    if not self.is_alive():
                        if on_closed:
                            on_closed()
                        break
                    time.sleep(1.0)
                    if not self.is_alive():
                        if on_closed:
                            on_closed()
                        break
                    try:
                        if self.is_logged_in():
                            time.sleep(0.5)
                            self.hide_browser()
                            if on_success:
                                on_success()
                            break
                    except Exception:
                        if not self.is_alive():
                            if on_closed:
                                on_closed()
                        break
            finally:
                with self._watcher_lock:
                    self._watcher_active = False

        t = threading.Thread(target=_watcher, daemon=True)
        self._watcher_thread = t
        t.start()
        return t

    def check_tra_cuu_and_count(
        self,
        kw: str = "",
        so_kh: str = "",
        co_quan: str = "",
        from_d: str = "",
        to_d: str = ""
    ) -> Tuple[bool, int]:
        """Tự động mở mục Tra cứu, điền form, tìm kiếm và trả về (thành_công, số_lượng)."""
        return self.run_task(self._check_tra_cuu_and_count_impl, kw, so_kh, co_quan, from_d, to_d, timeout=60.0)

    def _check_tra_cuu_and_count_impl(
        self,
        kw: str = "",
        so_kh: str = "",
        co_quan: str = "",
        from_d: str = "",
        to_d: str = ""
    ) -> Tuple[bool, int]:
        from .search import SearchEngine
        self._restore_desktop_bounds_impl()
        page = self._get_current_page_impl()
        se = SearchEngine(page)
        in_tra_cuu = se.navigate_to_tra_cuu()
        if not in_tra_cuu:
            return False, 0

        if hasattr(se, "execute_search"):
            se.execute_search(keyword=kw, so_ky_hieu=so_kh, co_quan=co_quan, from_date=from_d, to_date=to_d, timeout_sec=15.0)
        else:
            se.fill_search_form(keyword=kw, so_ky_hieu=so_kh, co_quan=co_quan, from_date=from_d, to_date=to_d)
            snap = se.capture_search_snapshot()
            se.trigger_search()
            se.wait_for_search_results(snap, timeout_sec=15.0)
        cnt = se.get_search_results_count()
        return True, cnt

    def check_tra_cuu_and_collect_rows(
        self,
        kw: str = "",
        so_kh: str = "",
        co_quan: str = "",
        from_d: str = "",
        to_d: str = "",
        max_pages: int = 5
    ) -> Tuple[bool, int, List[Dict[str, Any]], bool]:
        """Tự động mở mục Tra cứu, tìm kiếm và thu thập danh sách văn bản (tối đa max_pages) để đối chiếu."""
        return self.run_task(
            self._check_tra_cuu_and_collect_rows_impl,
            kw, so_kh, co_quan, from_d, to_d, max_pages,
            timeout=90.0
        )

    def _check_tra_cuu_and_collect_rows_impl(
        self,
        kw: str = "",
        so_kh: str = "",
        co_quan: str = "",
        from_d: str = "",
        to_d: str = "",
        max_pages: int = 5
    ) -> Tuple[bool, int, List[Dict[str, Any]], bool]:
        from .search import SearchEngine
        self._restore_desktop_bounds_impl()
        page = self._get_current_page_impl()
        se = SearchEngine(page)
        in_tra_cuu = se.navigate_to_tra_cuu()
        if not in_tra_cuu:
            return False, 0, [], False

        if hasattr(se, "execute_search"):
            se.execute_search(keyword=kw, so_ky_hieu=so_kh, co_quan=co_quan, from_date=from_d, to_date=to_d, timeout_sec=15.0)
        else:
            se.fill_search_form(keyword=kw, so_ky_hieu=so_kh, co_quan=co_quan, from_date=from_d, to_date=to_d)
            snap = se.capture_search_snapshot()
            se.trigger_search()
            se.wait_for_search_results(snap, timeout_sec=15.0)
        se.ensure_page_size_100()
        se.wait_for_table_loaded(timeout_sec=3.0)

        total_cnt = se.get_search_results_count()
        collected: List[Dict[str, Any]] = []
        for page_idx in range(max(1, max_pages)):
            page_rows = se.parse_current_table_rows()
            if not page_rows:
                break
            collected.extend(page_rows)
            if total_cnt > 0 and len(collected) >= total_cnt:
                break
            if page_idx + 1 >= max_pages:
                break
            if not se.go_to_next_page():
                break
            se.wait_for_table_loaded(timeout_sec=4.0)

        reported = max(total_cnt, len(collected))
        truncated = bool(total_cnt > len(collected) and len(collected) > 0)
        return True, reported, collected, truncated

    def close(self):
        """Đóng an toàn phiên Playwright."""
        self._stop_guard = True
        self.is_hidden = False
        self._hide_guard_event.set()
        def _close():
            try:
                if self.context:
                    self.context.close()
                if self.playwright:
                    self.playwright.stop()
            except Exception:
                pass
        try:
            self.run_task(_close, timeout=10.0)
        except Exception:
            pass
        self._cmd_queue.put(None)

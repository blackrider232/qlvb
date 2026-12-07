import os
import subprocess
import sys


def is_macos() -> bool:
    """Trả về True nếu đang chạy trên macOS (Darwin)."""
    return sys.platform == "darwin"


def is_windows() -> bool:
    """Trả về True nếu đang chạy trên Windows."""
    return sys.platform.startswith("win")


def get_ui_font_family() -> str:
    """Trả về tên font hệ thống phù hợp cho Tkinter trên từng hệ điều hành."""
    if is_macos():
        return "Helvetica Neue"
    if is_windows():
        return "Segoe UI"
    return "DejaVu Sans"


def get_app_data_dir(app_name: str = "QLVB_SCE", fallback_dir: str = "") -> str:
    """
    Trả về thư mục lưu dữ liệu/cấu hình có quyền ghi cho ứng dụng đóng gói.
    Trên macOS khi chạy từ gói .app (frozen), lưu vào ~/Library/Application Support/<app_name>
    thay vì ghi vào bên trong bundle .app.
    """
    if is_macos() and getattr(sys, "frozen", False):
        data_dir = os.path.join(os.path.expanduser("~"), "Library", "Application Support", app_name)
        os.makedirs(data_dir, exist_ok=True)
        return data_dir
    return fallback_dir


def get_default_downloads_dir(fallback_dir: str = "") -> str:
    """
    Trả về thư mục tải về mặc định an toàn cho từng hệ điều hành.
    Trên macOS khi chạy từ .app, dùng ~/Downloads/QLVB_Downloads.
    """
    if is_macos() and getattr(sys, "frozen", False):
        return os.path.join(os.path.expanduser("~"), "Downloads", "QLVB_Downloads")
    return fallback_dir


def open_path_in_os(path: str) -> bool:
    """Mở file hoặc thư mục bằng trình quản lý/ứng dụng mặc định của hệ điều hành."""
    if not path or not os.path.exists(path):
        return False

    if is_windows():
        os.startfile(path)
        return True

    cmd = ["open", path] if is_macos() else ["xdg-open", path]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True

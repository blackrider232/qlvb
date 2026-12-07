import os
import sys
import argparse
from pathlib import Path

# Đảm bảo console Windows in tiếng Việt UTF-8 không lỗi
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Thêm thư mục ứng dụng vào sys.path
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

from core.projects import load_projects_from_excel, create_sample_projects_excel
from core.db import Database
from core.naming import NameFormatter
from core.summarizer import DocumentSummarizer
from core.downloader import Downloader
from core.browser import BrowserController
from core.search import SearchEngine
from core.orchestrator import QLVBOrchestrator


def self_check():
    """Kiểm tra môi trường và thư viện."""
    print("=== KIỂM TRA MÔI TRƯỜNG QLVB TOOL ===")
    checks = [
        ("Python version", sys.version),
        ("Playwright", "playwright"),
        ("OpenPyXL", "openpyxl"),
        ("PyMuPDF (fitz)", "fitz"),
        ("PyYAML", "yaml"),
        ("Requests", "requests"),
        ("Pillow (PIL)", "PIL"),
        ("Google GenAI SDK", "google.genai")
    ]
    for label, mod_name in checks:
        if label == "Python version":
            print(f"  [OK] {label}: {mod_name}")
            continue
        try:
            __import__(mod_name)
            print(f"  [OK] {label}")
        except Exception as e:
            print(f"  [THIẾU] {label} ({e}) -> Cài đặt: pip install -r requirements.txt")


def main():
    parser = argparse.ArgumentParser(description="Công cụ tìm kiếm và tải văn bản theo dự án thu hút đầu tư (Hà Nội)")
    parser.add_argument("--search", type=str, default="", help="Từ khóa trích yếu cần tìm (chế độ tra cứu đơn lẻ)")
    parser.add_argument("--number", type=str, default="", help="Số ký hiệu văn bản cần tìm (chế độ tra cứu đơn lẻ)")
    parser.add_argument("--agency", type=str, default="", help="Cơ quan / đơn vị ban hành (chế độ tra cứu đơn lẻ)")
    parser.add_argument("--from-date", type=str, default="", help="Từ ngày (dd/mm/yyyy)")
    parser.add_argument("--to-date", type=str, default="", help="Đến ngày (dd/mm/yyyy)")
    parser.add_argument("--projects", type=str, default="danh_sach_du_an.xlsx", help="Đường dẫn file Excel danh sách dự án")
    parser.add_argument("--out", type=str, default="./downloads", help="Thư mục gốc lưu văn bản tải về")
    parser.add_argument("--api-key", type=str, default="", help="Gemini API Key (nếu muốn dùng AI tóm tắt)")
    parser.add_argument("--ai-mode", type=str, default="full", choices=["full", "metadata_only", "off"], help="Chế độ tóm tắt AI")
    parser.add_argument("--init-template", action="store_true", help="Tạo file Excel mẫu danh_sach_du_an_mau.xlsx")
    parser.add_argument("--require-doc-date", action=argparse.BooleanOptionalAction, default=True, help="Chỉ tải các văn bản nào đã có ngày văn bản trên hệ thống (mặc định: True)")
    parser.add_argument("--selfcheck", action="store_true", help="Kiểm tra môi trường thư viện")
    parser.add_argument("--gui", action="store_true", help="Mở giao diện ứng dụng Desktop")
    parser.add_argument("--web", action="store_true", help="Khởi chạy Local Agent & mở giao diện Web App")
    parser.add_argument("--port", type=int, default=8765, help="Cổng Local Agent cho Web App (mặc định: 8765)")

    args = parser.parse_args()

    if args.selfcheck:
        self_check()
        return

    if args.init_template:
        out_tpl = os.path.join(APP_DIR, "danh_sach_du_an_mau.xlsx")
        create_sample_projects_excel(out_tpl)
        print(f"[OK] Đã tạo file Excel mẫu tại: {out_tpl}")
        return

    if args.web:
        from web_agent import launch_web_agent
        launch_web_agent(port=args.port)
        return

    if args.gui or len(sys.argv) == 1:
        # Chạy giao diện
        try:
            from gui import launch_gui
            launch_gui()
            return
        except ImportError as e:
            print(f"[!] Không mở được giao diện: {e}. Đang chuyển sang chế độ dòng lệnh.")

    # Chạy CLI: Kiểm tra chế độ tra cứu đơn lẻ hay theo dự án
    is_single_mode = bool(args.search or args.number or args.agency or args.from_date or args.to_date)
    projects = []
    if not is_single_mode:
        if not os.path.exists(args.projects):
            print(f"[!] Không tìm thấy file danh sách dự án: {args.projects}")
            print("    -> Bạn có thể tạo file mẫu bằng lệnh: python main.py --init-template")
            return
        projects = load_projects_from_excel(args.projects)
        print(f"[+] Đã đọc {len(projects)} dự án từ {args.projects}")
    else:
        print(f"[+] Chạy chế độ tra cứu đơn lẻ: Trích yếu='{args.search}', Số='{args.number}', Cơ quan='{args.agency}', Từ='{args.from_date}', Đến='{args.to_date}'")

    base_out = os.path.abspath(args.out)
    os.makedirs(base_out, exist_ok=True)

    db_path = os.path.join(base_out, "index.db")
    db = Database(db_path)

    user_config_dir = os.path.join(APP_DIR, "config")
    config_dir = user_config_dir if os.path.isdir(user_config_dir) else os.path.join(BUNDLE_DIR, "config")
    formatter = NameFormatter(config_dir=config_dir)

    api_key = args.api_key or os.environ.get("GEMINI_API_KEY", "")
    summarizer = DocumentSummarizer(api_key=api_key, mode=args.ai_mode)

    print("[+] Đang khởi động trình duyệt Chrome/Edge...")
    browser = BrowserController()
    context, page = browser.start()

    downloader = Downloader(context=context)
    search_engine = SearchEngine(page=page)

    orchestrator = QLVBOrchestrator(
        db=db,
        search_engine=search_engine,
        downloader=downloader,
        summarizer=summarizer,
        formatter=formatter,
        base_dir=base_out,
        require_doc_date=args.require_doc_date
    )

    try:
        # Mở trang QLVB
        target_url = "https://quanlyvanban.hanoi.gov.vn/qlvbdh/main?lang=vi"
        page.goto(target_url)

        print("\n>>> Vui lòng ĐĂNG NHẬP THỦ CÔNG trên cửa sổ trình duyệt (nhập captcha nếu có).")
        input(">>> Khi đã đăng nhập xong, nhấn Enter tại đây để tiếp tục...\n")
        search_engine.navigate_to_tra_cuu()

        if is_single_mode:
            orchestrator.run_single_search(
                keyword=args.search,
                so_ky_hieu=args.number,
                co_quan=args.agency,
                from_date=args.from_date,
                to_date=args.to_date,
                target_dir=base_out
            )
        else:
            orchestrator.run_projects(projects)

    finally:
        browser.close()
        db.close()
        print("\n[OK] Đã hoàn tất công việc.")


if __name__ == "__main__":
    main()

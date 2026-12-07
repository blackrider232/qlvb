import os
import sys
import subprocess
import shutil
import zipfile

# Đảm bảo console Windows in tiếng Việt UTF-8 không lỗi charmap
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
RELEASE_DIR = os.path.join(CURRENT_DIR, "release")


def build():
    print("==================================================================")
    print("  BẮT ĐẦU ĐÓNG GÓI ỨNG DỤNG QLVB THÀNH BẢN PORTABLE WINDOWS (.EXE)")
    print("==================================================================")

    # 1. Kiểm tra PyInstaller
    try:
        import PyInstaller
        print(f"[OK] Đã tìm thấy PyInstaller (phiên bản: {PyInstaller.__version__})")
    except ImportError:
        print("[!] Chưa cài đặt PyInstaller. Đang cài đặt: pip install pyinstaller...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    dist_dir = os.path.join(CURRENT_DIR, "dist")
    build_dir = os.path.join(CURRENT_DIR, "build")
    output_exe_name = "QLVB_HaNoi.exe"

    main_script = os.path.join(CURRENT_DIR, "main.py")
    config_dir = os.path.join(CURRENT_DIR, "config")
    assets_dir = os.path.join(CURRENT_DIR, "assets")
    icon_file = os.path.join(CURRENT_DIR, "app_icon.ico")
    version_file = os.path.join(CURRENT_DIR, "version_info.txt")

    # Đảm bảo icon tồn tại từ logo SCE chính thức
    if not os.path.exists(icon_file):
        print("[!] Đang tạo app_icon.ico từ logo SCE...")
        try:
            from PIL import Image
            src_sce_icon = os.path.join(assets_dir, "app-icon-512.png")
            if os.path.exists(src_sce_icon):
                img = Image.open(src_sce_icon).convert("RGBA")
            else:
                img = Image.open(os.path.join(assets_dir, "sce_logo.png")).convert("RGBA")
            ico_sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]
            img.save(icon_file, format="ICO", sizes=ico_sizes)
            print("[OK] Đã tạo app_icon.ico từ logo SCE thành công.")
        except Exception as e:
            print(f"[!] Không tạo được icon: {e}")

    # Tham số PyInstaller toàn diện để tự động chạy độc lập không cần cài đặt bất kỳ thứ gì
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name", "QLVB_HaNoi",
        f"--add-data={config_dir}{os.pathsep}config",
        f"--add-data={assets_dir}{os.pathsep}assets",
        f"--add-data={icon_file}{os.pathsep}.",
        "--collect-all", "playwright",
        "--collect-all", "pymupdf",
        "--collect-all", "google.genai",
        "--collect-all", "openpyxl",
        "--collect-all", "pydantic",
        "--collect-all", "PIL",
        "--collect-all", "psutil",
        "--hidden-import=yaml",
        "--hidden-import=psutil",
        "--hidden-import=requests",
        "--hidden-import=sqlite3",
        "--hidden-import=tkinter",
        "--exclude-module=pytest",
        "--exclude-module=unittest",
        "--exclude-module=IPython",
        "--exclude-module=jupyter",
        "--windowed",  # Giao diện trực quan không hiện màn hình đen cmd
    ]

    if os.path.exists(icon_file):
        cmd.extend(["--icon", icon_file])

    if os.path.exists(version_file):
        cmd.extend(["--version-file", version_file])

    cmd.append(main_script)

    print("\n[+] Đang tiến hành đóng gói (quá trình mất khoảng 1-2 phút)...")
    print(f"    Lệnh: {' '.join(cmd)}\n")

    ret = subprocess.call(cmd, cwd=CURRENT_DIR)

    if ret == 0:
        os.makedirs(RELEASE_DIR, exist_ok=True)
        built_exe = os.path.join(dist_dir, output_exe_name)
        target_root_exe = os.path.join(RELEASE_DIR, output_exe_name)

        if os.path.exists(built_exe):
            shutil.copy2(built_exe, target_root_exe)
            file_size_mb = os.path.getsize(target_root_exe) / (1024 * 1024)

            # Tạo file mẫu nếu chưa có ở thư mục hiện tại
            sample_excel = os.path.join(CURRENT_DIR, "danh_sach_du_an_mau.xlsx")
            if not os.path.exists(sample_excel):
                try:
                    from core.projects import create_sample_projects_excel
                    create_sample_projects_excel(sample_excel)
                except Exception:
                    pass

            # Đóng gói thêm file ZIP Portable để người dùng tiện chia sẻ cho máy khác
            zip_name = "QLVB_HaNoi_Portable.zip"
            zip_target = os.path.join(RELEASE_DIR, zip_name)
            print(f"\n[+] Đang nén bộ Portable vào file ZIP: {zip_target}...")
            with zipfile.ZipFile(zip_target, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(target_root_exe, arcname="QLVB_HaNoi.exe")
                if os.path.exists(sample_excel):
                    zf.write(sample_excel, arcname="danh_sach_du_an_mau.xlsx")
                doc_file = os.path.join(CURRENT_DIR, "HUONG_DAN.txt")
                if os.path.exists(doc_file):
                    zf.write(doc_file, arcname="HUONG_DAN_SU_DUNG.txt")

            zip_size_mb = os.path.getsize(zip_target) / (1024 * 1024)

            print(f"\n==================================================================")
            print(f" [THÀNH CÔNG] ĐÃ ĐÓNG GÓI HOÀN TẤT PHẦN MỀM PORTABLE WINDOWS!")
            print(f"==================================================================")
            print(f" 1. File chạy trực tiếp:")
            print(f"    -> {target_root_exe} ({file_size_mb:.1f} MB)")
            print(f"    (Cách dùng: Chỉ cần bấm đúp chuột vào file này là chạy)")
            print(f"")
            print(f" 2. File nén Portable (tiện sao chép/gửi qua Zalo/Email/USB):")
            print(f"    -> {zip_target} ({zip_size_mb:.1f} MB)")
            print(f"    (Bao gồm: File .exe + File Excel mẫu + Bản hướng dẫn)")
            print(f"==================================================================\n")
    else:
        print(f"\n[!] Quá trình đóng gói gặp lỗi (exit code: {ret})")


if __name__ == "__main__":
    build()

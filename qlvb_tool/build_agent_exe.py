import os
import sys
import subprocess
import shutil

if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(CURRENT_DIR)


def build_agent():
    print("==================================================================")
    print("  ĐÓNG GÓI QLVB_Web_Agent.exe CHO HỆ THỐNG WEB APP QLVB (SCE)")
    print("==================================================================")

    dist_dir = os.path.join(CURRENT_DIR, "dist")
    output_exe_name = "QLVB_Web_Agent.exe"

    agent_script = os.path.join(CURRENT_DIR, "web_agent.py")
    config_dir = os.path.join(CURRENT_DIR, "config")
    icon_file = os.path.join(CURRENT_DIR, "app_icon.ico")
    if not os.path.exists(icon_file):
        icon_file = os.path.join(ROOT_DIR, "app_icon.ico")
    version_file = os.path.join(CURRENT_DIR, "agent_version_info.txt")

    sample_excel = os.path.join(ROOT_DIR, "danh_sach_du_an_mau.xlsx")
    if not os.path.exists(sample_excel):
        try:
            sys.path.insert(0, CURRENT_DIR)
            from core.projects import create_sample_projects_excel
            create_sample_projects_excel(sample_excel)
        except Exception:
            pass

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", "QLVB_Web_Agent",
        f"--add-data={config_dir}{os.pathsep}config",
    ]

    for root_asset in [
        "index.html",
        "manifest.json",
        "sw.js",
        "logo-192.png",
        "app-icon-192.png",
        "danh_sach_du_an_mau.xlsx",
        "app_icon.ico"
    ]:
        asset_path = os.path.join(ROOT_DIR, root_asset)
        if os.path.exists(asset_path):
            cmd.append(f"--add-data={asset_path}{os.pathsep}.")

    cmd.extend([
        "--collect-all", "playwright",
        "--collect-all", "psutil",
        "--hidden-import=psutil",
        "--hidden-import=fitz",
        "--hidden-import=pymupdf",
        "--hidden-import=openpyxl",
        "--hidden-import=yaml",
        "--hidden-import=requests",
        "--hidden-import=sqlite3",
        "--hidden-import=tkinter",
        "--exclude-module=numpy",
        "--exclude-module=pandas",
        "--exclude-module=onnxruntime",
        "--exclude-module=pymupdf.layout",
        "--exclude-module=PIL",
        "--exclude-module=google.genai",
        "--exclude-module=pydantic",
        "--exclude-module=cryptography",
        "--exclude-module=pytest",
        "--exclude-module=IPython",
        "--exclude-module=jupyter",
    ])

    if os.path.exists(icon_file):
        cmd.extend(["--icon", icon_file])

    if os.path.exists(version_file):
        cmd.extend(["--version-file", version_file])

    cmd.append(agent_script)

    print("\n[+] Đang chạy PyInstaller đóng gói QLVB_Web_Agent.exe...")
    ret = subprocess.call(cmd, cwd=CURRENT_DIR)

    if ret == 0:
        built_exe = os.path.join(dist_dir, output_exe_name)
        target_root_exe = os.path.join(ROOT_DIR, output_exe_name)
        if os.path.exists(built_exe):
            shutil.copy2(built_exe, target_root_exe)
            size_mb = os.path.getsize(target_root_exe) / (1024 * 1024)
            print("\n==================================================================")
            print(f" [THÀNH CÔNG] ĐÃ TẠO FILE AGENT EXE: {target_root_exe} ({size_mb:.1f} MB)")
            print("==================================================================\n")
        else:
            print("[!] Không tìm thấy file exe đầu ra trong dist/")
            sys.exit(1)
    else:
        print(f"\n[!] Đóng gói thất bại (exit code: {ret})")
        sys.exit(ret)


if __name__ == "__main__":
    build_agent()

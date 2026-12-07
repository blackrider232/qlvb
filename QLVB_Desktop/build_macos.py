import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))


def _get_arch_label() -> str:
    m = (platform.machine() or "").lower()
    if m in ("arm64", "aarch64"):
        return "arm64"
    if m in ("x86_64", "amd64"):
        return "x86_64"
    return m or "universal"


def _build_icns(png_path: str, icns_path: str) -> bool:
    """Tạo file .icns chuẩn macOS từ PNG bằng sips + iconutil (dự phòng Pillow)."""
    if not os.path.exists(png_path):
        return False

    iconset_dir = tempfile.mkdtemp(prefix="qlvb_iconset_")
    iconset_path = os.path.join(iconset_dir, "AppIcon.iconset")
    os.makedirs(iconset_path, exist_ok=True)
    try:
        sizes = [
            (16, "icon_16x16.png"),
            (32, "icon_16x16@2x.png"),
            (32, "icon_32x32.png"),
            (64, "icon_32x32@2x.png"),
            (128, "icon_128x128.png"),
            (256, "icon_128x128@2x.png"),
            (256, "icon_256x256.png"),
            (512, "icon_256x256@2x.png"),
            (512, "icon_512x512.png"),
        ]
        for sz, fname in sizes:
            subprocess.check_call(
                ["sips", "-z", str(sz), str(sz), png_path, "--out", os.path.join(iconset_path, fname)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        shutil.copy2(png_path, os.path.join(iconset_path, "icon_512x512@2x.png"))
        subprocess.check_call(
            ["iconutil", "-c", "icns", iconset_path, "-o", icns_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return os.path.exists(icns_path)
    except Exception:
        try:
            from PIL import Image
            img = Image.open(png_path).convert("RGBA")
            img.save(icns_path, format="ICNS")
            return os.path.exists(icns_path)
        except Exception:
            return False
    finally:
        shutil.rmtree(iconset_dir, ignore_errors=True)


def build():
    if sys.platform != "darwin":
        print("[!] build_macos.py chỉ chạy trực tiếp trên macOS (Darwin).")
        print("    -> Trên Windows, hãy push lên GitHub để GitHub Actions tự đóng gói bản macOS (.dmg).")
        sys.exit(1)

    print("==================================================================")
    print("  BẮT ĐẦU ĐÓNG GÓI QLVB DESKTOP CHO MACOS (.APP & .DMG)")
    print("==================================================================")

    try:
        import PyInstaller
        print(f"[OK] Đã tìm thấy PyInstaller ({PyInstaller.__version__})")
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    dist_dir = os.path.join(CURRENT_DIR, "dist")
    release_dir = os.path.join(CURRENT_DIR, "release")
    os.makedirs(release_dir, exist_ok=True)

    main_script = os.path.join(CURRENT_DIR, "main.py")
    config_dir = os.path.join(CURRENT_DIR, "config")
    assets_dir = os.path.join(CURRENT_DIR, "assets")
    icns_file = os.path.join(CURRENT_DIR, "app_icon.icns")
    src_png = os.path.join(assets_dir, "app-icon-512.png")
    if not os.path.exists(src_png):
        src_png = os.path.join(assets_dir, "sce_logo.png")
    _build_icns(src_png, icns_file)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name", "QLVB_HaNoi",
        "--osx-bundle-identifier", "vn.hanoi.sce.qlvb.desktop",
        f"--add-data={config_dir}{os.pathsep}config",
        f"--add-data={assets_dir}{os.pathsep}assets",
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
    ]
    if os.path.exists(icns_file):
        cmd.extend(["--icon", icns_file])
    cmd.append(main_script)

    ret = subprocess.call(cmd, cwd=CURRENT_DIR)
    if ret != 0:
        print(f"[!] PyInstaller thất bại (exit code: {ret})")
        sys.exit(ret)

    app_bundle = os.path.join(dist_dir, "QLVB_HaNoi.app")
    if not os.path.exists(app_bundle):
        print("[!] Không tìm thấy dist/QLVB_HaNoi.app")
        sys.exit(1)

    # Ký ad-hoc để macOS không báo hỏng ứng dụng
    subprocess.call(["codesign", "--force", "--deep", "--sign", "-", app_bundle])

    arch = _get_arch_label()
    dmg_path = os.path.join(release_dir, f"QLVB_HaNoi_macOS_{arch}.dmg")
    if os.path.exists(dmg_path):
        os.remove(dmg_path)

    staging = tempfile.mkdtemp(prefix="qlvb_dmg_desktop_")
    try:
        shutil.copytree(app_bundle, os.path.join(staging, "QLVB_HaNoi.app"), symlinks=True)
        os.symlink("/Applications", os.path.join(staging, "Applications"))

        sample_excel = os.path.join(CURRENT_DIR, "danh_sach_du_an_mau.xlsx")
        if os.path.exists(sample_excel):
            shutil.copy2(sample_excel, os.path.join(staging, "danh_sach_du_an_mau.xlsx"))
        guide_file = os.path.join(CURRENT_DIR, "HUONG_DAN_MACOS.txt")
        if os.path.exists(guide_file):
            shutil.copy2(guide_file, os.path.join(staging, "HUONG_DAN_MACOS.txt"))

        dmg_ret = subprocess.call([
            "hdiutil", "create",
            "-volname", "QLVB HaNoi SCE",
            "-srcfolder", staging,
            "-ov", "-format", "UDZO",
            dmg_path,
        ])
        if dmg_ret != 0 or not os.path.exists(dmg_path):
            zip_path = os.path.join(release_dir, f"QLVB_HaNoi_macOS_{arch}.zip")
            print(f"[!] hdiutil không tạo được .dmg, chuyển sang đóng gói .zip: {zip_path}")
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for root_d, _, files in os.walk(app_bundle):
                    for fn in files:
                        fp = os.path.join(root_d, fn)
                        zf.write(fp, arcname=os.path.relpath(fp, dist_dir))
                if os.path.exists(guide_file):
                    zf.write(guide_file, arcname="HUONG_DAN_MACOS.txt")
        else:
            size_mb = os.path.getsize(dmg_path) / (1024 * 1024)
            print(f"[THÀNH CÔNG] Đã đóng gói: {dmg_path} ({size_mb:.1f} MB)")
    finally:
        shutil.rmtree(staging, ignore_errors=True)


if __name__ == "__main__":
    build()

# QLVB Desktop — Không gian phát triển phần mềm trên máy tính

Thư mục độc lập tập trung phát triển phiên bản ứng dụng máy tính Windows (**Desktop GUI & CLI**) cho công cụ Quản lý & Tải Văn bản Điều hành Hà Nội (QLVB - SCE).

## 1. Cấu trúc thư mục

```text
QLVB_Desktop/
├── main.py                     # Điểm khởi chạy chính (Desktop GUI & CLI)
├── gui.py                      # Giao diện đồ họa Tkinter
├── build_exe.py                # Đóng gói thành file .exe và bản Portable ZIP
├── Chay_QLVB_Desktop.bat       # Chạy nhanh bản release hoặc mã nguồn GUI
├── requirements.txt            # Danh sách thư viện Python cần thiết
├── app_icon.ico                # Biểu tượng ứng dụng Windows
├── danh_sach_du_an_mau.xlsx    # File Excel danh sách dự án mẫu
├── HUONG_DAN.txt               # Tài liệu hướng dẫn sử dụng
├── core/                       # Các module xử lý lõi (browser, search, downloader, summarizer, naming, db...)
├── config/                     # Cấu hình YAML (settings, cơ quan viết tắt, loại văn bản)
├── assets/                     # Tài nguyên hình ảnh, logo SCE, icon
├── tests/                      # Bộ kiểm thử đơn vị (unittest)
├── downloads/                  # Thư mục lưu văn bản tải về khi chạy thử nghiệm
└── release/                    # Nơi chứa QLVB_HaNoi.exe và QLVB_HaNoi_Portable.zip sau khi build
```

## 2. Chạy trong môi trường phát triển (Dev Mode)

- Mở terminal tại thư mục `QLVB_Desktop` và cài đặt thư viện (nếu chưa cài):
  ```powershell
  pip install -r requirements.txt
  ```
- Kiểm tra môi trường và thư viện:
  ```powershell
  python main.py --selfcheck
  ```
- Chạy giao diện Desktop:
  ```powershell
  python main.py --gui
  ```
  Hoặc bấm đúp file `Chay_QLVB_Desktop.bat`.

## 3. Chạy kiểm thử (Unit Tests)

```powershell
python -m unittest discover -s tests -v
```

## 4. Đóng gói bản chạy độc lập Windows (.exe)

```powershell
python build_exe.py
```

Kết quả đóng gói (`QLVB_HaNoi.exe` và `QLVB_HaNoi_Portable.zip`) sẽ được xuất vào thư mục `release/`.

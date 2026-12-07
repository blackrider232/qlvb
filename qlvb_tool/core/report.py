import os
from typing import List, Dict, Any

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False


def generate_excel_report(records: List[Dict[str, Any]], output_path: str):
    """
    Tạo báo cáo Excel tổng hợp văn bản các dự án với định dạng chuẩn, có liên kết mở file trực tiếp.
    """
    if not OPENPYXL_AVAILABLE:
        return

    wb = openpyxl.Workbook()
    # Sheet 1: Tổng hợp tất cả
    ws_all = wb.active
    ws_all.title = "Tất cả văn bản"

    headers = [
        "STT", "Mã DA", "Tên dự án", "Từ khóa khớp",
        "Ngày ban hành", "Loại VB", "Cơ quan ban hành",
        "Số ký hiệu", "Trích yếu gốc", "Tóm tắt cốt lõi",
        "File chính", "Số file", "Trạng thái", "Ngày ghi nhận"
    ]

    header_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    thin_border = Border(
        left=Side(style='thin', color='E0E0E0'),
        right=Side(style='thin', color='E0E0E0'),
        top=Side(style='thin', color='E0E0E0'),
        bottom=Side(style='thin', color='E0E0E0')
    )

    for c_idx, h in enumerate(headers, start=1):
        cell = ws_all.cell(1, c_idx, h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = align_center

    # Ghi dữ liệu
    for r_idx, rec in enumerate(records, start=2):
        row_vals = [
            r_idx - 1,
            rec.get("project_id", ""),
            rec.get("project_name", ""),
            rec.get("keyword_matched", ""),
            rec.get("ngay_ban_hanh", ""),
            rec.get("loai_van_ban", ""),
            rec.get("co_quan_ban_hanh", ""),
            rec.get("so_ky_hieu", ""),
            rec.get("trich_yeu_goc", ""),
            rec.get("tom_tat_ai", ""),
            os.path.basename(rec.get("file_path", "")),
            rec.get("file_count", 1),
            rec.get("status", "Đã tải"),
            rec.get("added_at", "")
        ]

        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws_all.cell(r_idx, c_idx, val)
            cell.font = Font(name="Arial", size=9)
            cell.border = thin_border

            # Căn lề
            if c_idx in [1, 2, 5, 6, 7, 12, 13, 14]:
                cell.alignment = align_center
            else:
                cell.alignment = align_left

            # Thêm Hyperlink vào tên file
            if c_idx == 11 and rec.get("file_path") and os.path.exists(rec["file_path"]):
                cell.hyperlink = rec["file_path"]
                cell.font = Font(name="Arial", size=9, color="0563C1", underline="single")

    # Tự chỉnh độ rộng
    widths = [6, 10, 25, 20, 14, 14, 18, 16, 45, 35, 30, 8, 12, 18]
    for idx, w in enumerate(widths, start=1):
        ws_all.column_dimensions[get_column_letter(idx)].width = w

    ws_all.freeze_panes = "A2"

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    wb.save(output_path)

import os
import re
from typing import List, Dict, Any, Optional

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False


class Project:
    def __init__(
        self,
        project_id: str,
        name: str,
        keywords: List[str],
        from_date: str = "",
        to_date: str = "",
        active: bool = True
    ):
        self.project_id = str(project_id).strip()
        self.name = str(name).strip()
        self.keywords = [k.strip() for k in keywords if k.strip()]
        self.from_date = str(from_date).strip()
        self.to_date = str(to_date).strip()
        self.active = active

    def __repr__(self):
        return f"<Project {self.project_id}: {self.name} ({len(self.keywords)} keywords)>"


def load_projects_from_excel(file_path: str) -> List[Project]:
    """Đọc danh sách dự án từ file Excel (.xlsx)."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Không tìm thấy file danh sách dự án: {file_path}")

    if not OPENPYXL_AVAILABLE:
        raise ImportError("Cần cài đặt openpyxl: pip install openpyxl")

    wb = openpyxl.load_workbook(file_path, data_only=True)
    ws = wb.active

    headers = {}
    projects: List[Project] = []

    # Đọc dòng tiêu đề (tìm hàng đầu tiên có chữ 'dự án' hoặc 'mã')
    header_row_idx = None
    for r in range(1, min(10, ws.max_row + 1)):
        row_vals = [str(ws.cell(r, c).value or "").strip().lower() for c in range(1, ws.max_column + 1)]
        if any("dự án" in v or "du an" in v or "từ khóa" in v or "tu khoa" in v for v in row_vals):
            header_row_idx = r
            for c, val in enumerate(row_vals, start=1):
                headers[val] = c
            break

    if not header_row_idx:
        # Mặc định lấy hàng 1
        header_row_idx = 1
        row_vals = [str(ws.cell(1, c).value or "").strip().lower() for c in range(1, ws.max_column + 1)]
        for c, val in enumerate(row_vals, start=1):
            headers[val] = c

    def find_col(*aliases) -> Optional[int]:
        for alias in aliases:
            for h, col_idx in headers.items():
                if alias in h:
                    return col_idx
        return None

    col_id = find_col("mã da", "ma da", "mã dự án", "ma du an", "mã", "id") or 1
    col_name = find_col("tên dự án", "ten du an", "tên", "dự án") or 2
    col_kw = find_col("từ khóa", "tu khoa", "keyword") or 3
    col_from = find_col("từ ngày", "tu ngay", "bắt đầu", "from")
    col_to = find_col("đến ngày", "den ngay", "kết thúc", "to")
    col_act = find_col("kích hoạt", "bật", "chọn", "active")

    for r in range(header_row_idx + 1, ws.max_row + 1):
        p_id = ws.cell(r, col_id).value
        p_name = ws.cell(r, col_name).value
        p_kw = ws.cell(r, col_kw).value

        if not p_name and not p_kw:
            continue

        p_id_str = str(p_id or f"DA{len(projects)+1:02d}").strip()
        p_name_str = str(p_name or p_id_str).strip()

        # Tách các từ khóa qua dấu ; hoặc , hoặc xuống dòng
        raw_kw = str(p_kw or "").strip()
        kw_list = [k.strip() for k in re.split(r"[;\n,]+", raw_kw) if k.strip()]
        if not kw_list and p_name_str:
            kw_list = [p_name_str]

        from_d = str(ws.cell(r, col_from).value or "").strip() if col_from else ""
        to_d = str(ws.cell(r, col_to).value or "").strip() if col_to else ""

        # Chuẩn hóa ngày nếu là datetime object
        for d_field, val in [("from", ws.cell(r, col_from).value if col_from else None),
                             ("to", ws.cell(r, col_to).value if col_to else None)]:
            if hasattr(val, "strftime"):
                if d_field == "from":
                    from_d = val.strftime("%d/%m/%Y")
                else:
                    to_d = val.strftime("%d/%m/%Y")

        active = True
        if col_act:
            val_act = str(ws.cell(r, col_act).value or "").strip().lower()
            if val_act in ["0", "false", "no", "tắt", "tat", "k"]:
                active = False

        projects.append(Project(
            project_id=p_id_str,
            name=p_name_str,
            keywords=kw_list,
            from_date=from_d,
            to_date=to_d,
            active=active
        ))

    return projects


def create_sample_projects_excel(file_path: str):
    """Tạo file Excel mẫu danh sách dự án với định dạng chuyên nghiệp."""
    if not OPENPYXL_AVAILABLE:
        raise ImportError("Cần cài đặt openpyxl: pip install openpyxl")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Danh mục dự án"

    # Định dạng header
    headers = [
        "Mã DA",
        "Tên dự án thu hút đầu tư",
        "Từ khóa tìm kiếm (ngăn cách bằng dấu chấm phẩy ;)",
        "Từ ngày (dd/mm/yyyy)",
        "Đến ngày (dd/mm/yyyy)",
        "Kích hoạt (x)"
    ]

    header_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    thin_border = Border(
        left=Side(style='thin', color='D9D9D9'),
        right=Side(style='thin', color='D9D9D9'),
        top=Side(style='thin', color='D9D9D9'),
        bottom=Side(style='thin', color='D9D9D9')
    )

    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(1, col_idx, h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = align_center

    # Dữ liệu mẫu thực tế tại Hà Nội
    sample_data = [
        ("DA01", "Khu đô thị Tây Hồ Tây", "Tây Hồ Tây; Starlake; THT Development", "01/01/2020", "", "x"),
        ("DA02", "Trung tâm Logistics Gia Lâm", "logistics Gia Lâm; ICD Gia Lâm; cảng cạn Gia Lâm", "01/01/2021", "", "x"),
        ("DA03", "Khu công nghệ cao Hòa Lạc", "Hòa Lạc; công nghệ cao Hòa Lạc; CNC Hòa Lạc", "01/01/2020", "", "x"),
        ("DA04", "Công viên phần mềm Đông Anh", "công viên phần mềm; phần mềm Đông Anh", "01/01/2022", "", "x"),
        ("DA05", "Tổ hợp thương mại dịch vụ Ba Đình", "36 Cát Linh; thương mại Ba Đình", "01/01/2023", "", "x"),
    ]

    for row_idx, row_vals in enumerate(sample_data, start=2):
        for col_idx, val in enumerate(row_vals, start=1):
            cell = ws.cell(row_idx, col_idx, val)
            cell.font = Font(name="Arial", size=10)
            cell.border = thin_border
            if col_idx in [1, 4, 5, 6]:
                cell.alignment = align_center
            else:
                cell.alignment = align_left

    # Tự chỉnh độ rộng cột
    col_widths = [12, 35, 55, 20, 20, 15]
    for idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = width

    ws.freeze_panes = "A2"
    os.makedirs(os.path.dirname(os.path.abspath(file_path)), exist_ok=True)
    wb.save(file_path)

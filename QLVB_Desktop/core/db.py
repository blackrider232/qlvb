import sqlite3
import os
import datetime
from typing import Optional, Dict, List, Any


class Database:
    """Quản lý cơ sở dữ liệu SQLite theo dõi văn bản, khử trùng và hỗ trợ chạy định kỳ."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_tables()

    def _init_tables(self):
        with self.conn:
            self.conn.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                docid TEXT PRIMARY KEY,
                so_ky_hieu TEXT,
                ngay_ban_hanh TEXT,
                loai_van_ban TEXT,
                co_quan_ban_hanh TEXT,
                trich_yeu_goc TEXT,
                tom_tat_ai TEXT,
                confidence_ai REAL,
                main_file_path TEXT,
                file_count INTEGER DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            )
            """)

            self.conn.execute("""
            CREATE TABLE IF NOT EXISTS project_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT,
                project_name TEXT,
                keyword_matched TEXT,
                docid TEXT,
                status TEXT,
                file_path TEXT,
                added_at TEXT,
                UNIQUE(project_id, docid)
            )
            """)

            self.conn.execute("""
            CREATE TABLE IF NOT EXISTS document_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                docid TEXT,
                file_hash TEXT,
                file_name TEXT,
                file_type TEXT,
                file_size INTEGER,
                is_main INTEGER DEFAULT 0,
                relative_path TEXT,
                UNIQUE(docid, file_name)
            )
            """)

            self.conn.execute("""
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                start_time TEXT,
                end_time TEXT,
                mode TEXT,
                total_projects INTEGER DEFAULT 0,
                total_docs_found INTEGER DEFAULT 0,
                new_docs_downloaded INTEGER DEFAULT 0,
                status TEXT
            )
            """)

    def has_document(self, docid: str) -> bool:
        if not docid:
            return False
        cur = self.conn.cursor()
        cur.execute("SELECT 1 FROM documents WHERE docid = ?", (str(docid),))
        return cur.fetchone() is not None

    def get_document(self, docid: str) -> Optional[Dict[str, Any]]:
        cur = self.conn.cursor()
        cur.execute("SELECT * FROM documents WHERE docid = ?", (str(docid),))
        row = cur.fetchone()
        return dict(row) if row else None

    def save_document(
        self,
        docid: str,
        so_ky_hieu: str = "",
        ngay_ban_hanh: str = "",
        loai_van_ban: str = "",
        co_quan_ban_hanh: str = "",
        trich_yeu_goc: str = "",
        tom_tat_ai: str = "",
        confidence_ai: float = 1.0,
        main_file_path: str = "",
        file_count: int = 0
    ):
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.conn:
            self.conn.execute("""
            INSERT INTO documents (
                docid, so_ky_hieu, ngay_ban_hanh, loai_van_ban,
                co_quan_ban_hanh, trich_yeu_goc, tom_tat_ai, confidence_ai,
                main_file_path, file_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(docid) DO UPDATE SET
                so_ky_hieu = COALESCE(NULLIF(excluded.so_ky_hieu, ''), documents.so_ky_hieu),
                ngay_ban_hanh = COALESCE(NULLIF(excluded.ngay_ban_hanh, ''), documents.ngay_ban_hanh),
                loai_van_ban = COALESCE(NULLIF(excluded.loai_van_ban, ''), documents.loai_van_ban),
                co_quan_ban_hanh = COALESCE(NULLIF(excluded.co_quan_ban_hanh, ''), documents.co_quan_ban_hanh),
                tom_tat_ai = COALESCE(NULLIF(excluded.tom_tat_ai, ''), documents.tom_tat_ai),
                confidence_ai = excluded.confidence_ai,
                main_file_path = COALESCE(NULLIF(excluded.main_file_path, ''), documents.main_file_path),
                file_count = excluded.file_count,
                updated_at = excluded.updated_at
            """, (
                str(docid), so_ky_hieu, ngay_ban_hanh, loai_van_ban,
                co_quan_ban_hanh, trich_yeu_goc, tom_tat_ai, confidence_ai,
                main_file_path, file_count, now, now
            ))

    def link_project_document(
        self,
        project_id: str,
        project_name: str,
        keyword_matched: str,
        docid: str,
        file_path: str = "",
        status: str = "Đã tải"
    ):
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.conn:
            self.conn.execute("""
            INSERT INTO project_documents (
                project_id, project_name, keyword_matched, docid, file_path, status, added_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_id, docid) DO UPDATE SET
                file_path = excluded.file_path,
                status = excluded.status
            """, (str(project_id), project_name, keyword_matched, str(docid), file_path, status, now))

    def record_file(
        self,
        docid: str,
        file_hash: str,
        file_name: str,
        file_type: str,
        file_size: int,
        is_main: bool,
        relative_path: str
    ):
        with self.conn:
            self.conn.execute("""
            INSERT OR REPLACE INTO document_files (
                docid, file_hash, file_name, file_type, file_size, is_main, relative_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (str(docid), file_hash, file_name, file_type, file_size, 1 if is_main else 0, relative_path))

    def get_files_by_docid(self, docid: str) -> List[Dict[str, Any]]:
        """Lấy tất cả các file (chính và phụ lục) của một văn bản."""
        cur = self.conn.cursor()
        cur.execute("SELECT * FROM document_files WHERE docid = ?", (str(docid),))
        return [dict(row) for row in cur.fetchall()]

    def get_history_documents(self, keyword: str = "", limit: int = 500) -> List[Dict[str, Any]]:
        """Tra cứu lịch sử văn bản đã lưu trong DB theo từ khóa."""
        cur = self.conn.cursor()
        query = """
        SELECT 
            d.docid,
            d.so_ky_hieu,
            d.ngay_ban_hanh,
            d.loai_van_ban,
            d.co_quan_ban_hanh,
            d.trich_yeu_goc,
            d.tom_tat_ai,
            d.main_file_path,
            d.file_count,
            d.created_at,
            GROUP_CONCAT(DISTINCT p.project_name) as projects
        FROM documents d
        LEFT JOIN project_documents p ON d.docid = p.docid
        """
        params = []
        if keyword:
            query += " WHERE d.so_ky_hieu LIKE ? OR d.trich_yeu_goc LIKE ? OR d.tom_tat_ai LIKE ? OR d.co_quan_ban_hanh LIKE ? OR p.project_name LIKE ?"
            like_kw = f"%{keyword}%"
            params.extend([like_kw, like_kw, like_kw, like_kw, like_kw])
        query += " GROUP BY d.docid ORDER BY d.created_at DESC LIMIT ?"
        params.append(limit)
        cur.execute(query, params)
        return [dict(row) for row in cur.fetchall()]

    def get_all_records_for_report(self) -> List[Dict[str, Any]]:
        cur = self.conn.cursor()
        cur.execute("""
        SELECT 
            p.project_id,
            p.project_name,
            p.keyword_matched,
            d.docid,
            d.so_ky_hieu,
            d.ngay_ban_hanh,
            d.loai_van_ban,
            d.co_quan_ban_hanh,
            d.trich_yeu_goc,
            d.tom_tat_ai,
            d.confidence_ai,
            p.file_path,
            d.file_count,
            p.status,
            p.added_at
        FROM project_documents p
        JOIN documents d ON p.docid = d.docid
        ORDER BY p.project_id, d.ngay_ban_hanh DESC
        """)
        return [dict(row) for row in cur.fetchall()]

    def close(self):
        if self.conn:
            self.conn.close()

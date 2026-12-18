"""Integrasi Oracle Database untuk menyimpan language pack ke CONTENT.LANGUAGE_CONTENT_DATA."""

import json
import logging
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from dotenv import load_dotenv

from .client import format_bytes

logger = logging.getLogger(__name__)

_SQL_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")
DEFAULT_ORACLE_PORT = 1521
DEFAULT_ORACLE_SCHEMA = "CONTENT"
DEFAULT_ORACLE_TABLE = "LANGUAGE_CONTENT_DATA"
DEFAULT_ORACLE_APP_TABLE = "APPLICATION_DATA"
DEFAULT_AUDIT_USER = "SYSTEM"
NEW_ROW_VERSION = 1
MAVERICK_PROJECT_KEYWORD = "maverick"


def is_maverick_name(name: str) -> bool:
    """Cek apakah nama project atau nama file termasuk project Maverick (case-insensitive)."""
    return MAVERICK_PROJECT_KEYWORD in name.strip().lower()


def ensure_maverick_target(
    json_path: Path,
    project_names: Optional[list[str]] = None,
) -> None:
    """
    Batasi fitur insert/update Oracle DB saat ini hanya untuk project Maverick
    (misalnya Maverick R5, Maverick R6, atau file Maverick_*.json).
    """
    if project_names is not None:
        non_maverick = [name for name in project_names if not is_maverick_name(name)]
        if not project_names or non_maverick:
            joined = ", ".join(project_names) or "-"
            raise ValueError(
                "Insert/update Oracle DB saat ini hanya diizinkan untuk project Maverick "
                f"(project terpilih: '{joined}')."
            )

    if not is_maverick_name(json_path.stem):
        raise ValueError(
            "Insert/update Oracle DB saat ini hanya diizinkan untuk file project Maverick "
            f"(nama file '{json_path.name}' tidak mengandung 'Maverick')."
        )


def _import_oracledb() -> Any:
    """Import library `oracledb` secara lazy agar jelas jika belum terpasang."""
    try:
        import oracledb  # type: ignore[import-not-found]
    except ImportError as e:
        raise RuntimeError(
            "Library 'oracledb' belum terpasang. "
            "Jalankan 'pip install -r requirements.txt' atau 'pip install oracledb'."
        ) from e
    return oracledb


def _validate_identifier(name: str, label: str) -> str:
    cleaned = name.strip()
    if not _SQL_IDENTIFIER_RE.match(cleaned):
        raise ValueError(
            f"{label} Oracle tidak valid: '{name}'. "
            "Hanya huruf, angka, '_', '$', dan '#' yang diperbolehkan."
        )
    return cleaned.upper()


class OracleConfig:
    """Konfigurasi koneksi dan kolom audit Oracle DB dari file .env."""

    def __init__(self) -> None:
        load_dotenv()

        self.user: str = self._require_env("ORACLE_USER")
        self.password: str = self._require_env("ORACLE_PASSWORD")
        self.dsn: str = self._build_dsn()

        raw_schema = os.getenv("ORACLE_SCHEMA", "").strip() or DEFAULT_ORACLE_SCHEMA
        raw_table = os.getenv("ORACLE_TABLE", "").strip() or DEFAULT_ORACLE_TABLE
        self.schema: str = _validate_identifier(raw_schema, "ORACLE_SCHEMA")
        self.table: str = _validate_identifier(raw_table, "ORACLE_TABLE")

        raw_app_schema = os.getenv("ORACLE_APP_SCHEMA", "").strip() or self.schema
        raw_app_table = os.getenv("ORACLE_APP_TABLE", "").strip() or DEFAULT_ORACLE_APP_TABLE
        self.app_schema: str = _validate_identifier(raw_app_schema, "ORACLE_APP_SCHEMA")
        self.app_table: str = _validate_identifier(raw_app_table, "ORACLE_APP_TABLE")

        self.created_by: str = os.getenv("ORACLE_CREATED_BY", "").strip() or DEFAULT_AUDIT_USER
        self.updated_by: str = os.getenv("ORACLE_UPDATED_BY", "").strip() or DEFAULT_AUDIT_USER

    @property
    def full_table_name(self) -> str:
        return f"{self.schema}.{self.table}"

    @property
    def full_app_table_name(self) -> str:
        return f"{self.app_schema}.{self.app_table}"

    @staticmethod
    def _require_env(key: str) -> str:
        value = os.getenv(key, "").strip()
        if not value:
            raise ValueError(
                f"Variabel lingkungan Oracle wajib tidak ditemukan atau kosong: '{key}'. "
                "Pastikan file .env sudah dikonfigurasi."
            )
        return value

    @classmethod
    def _build_dsn(cls) -> str:
        explicit_dsn = os.getenv("ORACLE_DSN", "").strip()
        if explicit_dsn:
            return explicit_dsn

        host = cls._require_env("ORACLE_HOST")
        raw_port = os.getenv("ORACLE_PORT", "").strip() or str(DEFAULT_ORACLE_PORT)
        if not raw_port.isdigit():
            raise ValueError(f"ORACLE_PORT harus berupa angka, bukan '{raw_port}'.")
        port = int(raw_port)

        service_name = os.getenv("ORACLE_SERVICE_NAME", "").strip()
        if service_name:
            return f"{host}:{port}/{service_name}"

        sid = os.getenv("ORACLE_SID", "").strip()
        if sid:
            return (
                f"(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST={host})(PORT={port}))"
                f"(CONNECT_DATA=(SID={sid})))"
            )

        raise ValueError(
            "Konfigurasi tujuan Oracle belum lengkap: isi ORACLE_DSN atau "
            "kombinasi ORACLE_HOST + ORACLE_SERVICE_NAME (atau ORACLE_SID) di .env."
        )

    def __repr__(self) -> str:
        return (
            f"OracleConfig(user='{self.user}', dsn='{self.dsn}', "
            f"table='{self.full_table_name}', created_by='{self.created_by}', "
            f"updated_by='{self.updated_by}')"
        )


def validate_language_pack_json(json_path: Path) -> tuple[dict[str, Any], bytes]:
    """
    Baca dan validasi file JSON language pack lalu kembalikan (dict_data, utf8_bytes).
    """
    if not json_path.exists() or not json_path.is_file():
        raise FileNotFoundError(f"File JSON tidak ditemukan: '{json_path}'")

    try:
        raw_text = json_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as e:
        raise ValueError(f"File '{json_path}' bukan UTF-8 yang valid: {e}") from e

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as e:
        raise ValueError(f"File '{json_path}' bukan JSON yang valid: {e}") from e

    if not isinstance(parsed, dict) or not parsed:
        raise ValueError(
            f"Isi JSON pada '{json_path}' harus berupa object tidak kosong "
            "berformat {'id-ID': {...}, 'en-ID': {...}}."
        )

    payload_bytes = json.dumps(parsed, ensure_ascii=False).encode("utf-8")
    return parsed, payload_bytes


def format_insert_preview(preview: dict[str, Any]) -> str:
    """Format ringkasan preview sebelum eksekusi INSERT ke Oracle DB."""
    languages: dict[str, int] = preview.get("languages", {})
    lang_lines = "\n".join(
        f"    • {lang}: {count:,} key" for lang, count in languages.items()
    )
    if not lang_lines:
        lang_lines = "    • (tidak ada detail key per bahasa)"

    app_table = preview.get("app_table")
    app_info_lines = []
    if app_table:
        app_rows = preview.get("app_row_count")
        current_app_ver = preview.get("current_app_language_version")
        app_err = preview.get("app_table_error")
        app_info_lines.append(f"  Tabel App Data   : {app_table}")
        if app_err:
            app_info_lines.append(f"  LANGUAGE_PACK_VER: ⚠️  Gagal baca ({app_err})")
        else:
            ver_display = current_app_ver if current_app_ver is not None else "-"
            rows_note = f" ({app_rows} row)" if app_rows is not None else ""
            app_info_lines.append(
                f"  LANGUAGE_PACK_VER: {ver_display} → {preview['next_language_version']}{rows_note}"
            )
    app_block = ("\n" + "\n".join(app_info_lines)) if app_info_lines else ""

    return (
        "\n"
        + "=" * 60
        + "\n  PREVIEW INSERT LANGUAGE PACK KE ORACLE DB\n"
        + "=" * 60
        + f"\n  File JSON        : {preview['file_path']}"
        + f"\n  Ukuran BLOB      : {format_bytes(preview['payload_bytes'])}"
        + f"\n  Tabel Insert     : {preview['table']}"
        + f"\n  LANGUAGE_VERSION : {preview['last_language_version']} → {preview['next_language_version']}"
        + f"\n  VERSION          : {preview['version']}"
        + f"\n  CREATED_BY       : {preview['created_by']}"
        + f"\n  UPDATED_BY       : {preview['updated_by']}"
        + "\n  TIME             : SYSTIMESTAMP"
        + app_block
        + "\n  Bahasa & Key     :\n"
        + lang_lines
        + "\n"
        + "=" * 60
    )


def format_connection_test_result(result: dict[str, Any]) -> str:
    """Format hasil uji koneksi Oracle DB agar mudah dibaca di terminal."""
    lines = [
        "\n" + "=" * 60,
        "  HASIL TEST KONEKSI ORACLE DB",
        "=" * 60,
        f"  Status Koneksi   : ✅ Berhasil ({result['latency_ms']:.1f} ms)",
        f"  DSN / Tujuan     : {result['dsn']}",
        f"  Database         : {result.get('db_name') or '-'} (Oracle {result.get('db_version') or '-'})",
        f"  Session User     : {result.get('session_user') or result['user']}",
        f"  Tabel Content    : {result['table']}",
    ]
    if result.get("table_accessible"):
        lines.append(
            f"  Akses Content    : ✅ Dapat diakses "
            f"(LANGUAGE_VERSION terakhir: {result['latest_language_version']})"
        )
    else:
        lines.append(
            f"  Akses Content    : ⚠️  Koneksi DB OK, tetapi gagal mengakses tabel: {result.get('table_error')}"
        )

    if result.get("app_table"):
        lines.append(f"  Tabel App Data   : {result['app_table']}")
        if result.get("app_table_accessible"):
            lines.append(
                f"  Akses App Data   : ✅ Dapat diakses "
                f"(LANGUAGE_PACK_VERSION saat ini: {result.get('current_app_language_version')}, "
                f"{result.get('app_row_count', 0)} row)"
            )
        else:
            lines.append(
                f"  Akses App Data   : ⚠️  Gagal mengakses tabel: {result.get('app_table_error')}"
            )

    lines.append("=" * 60)
    return "\n".join(lines)


class OracleLanguagePackRepository:
    """Repository untuk membaca versi terakhir dan menyisipkan language pack BLOB ke Oracle."""

    def __init__(self, config: OracleConfig, oracledb_module: Optional[Any] = None):
        self.config = config
        self._oracledb = oracledb_module

    def _driver(self) -> Any:
        if self._oracledb is None:
            self._oracledb = _import_oracledb()
        return self._oracledb

    @contextmanager
    def connect(self) -> Iterator[Any]:
        driver = self._driver()
        conn = driver.connect(
            user=self.config.user,
            password=self.config.password,
            dsn=self.config.dsn,
        )
        try:
            yield conn
        finally:
            conn.close()

    def get_latest_language_version(self, conn: Any) -> int:
        """Ambil nilai LANGUAGE_VERSION terakhir dari tabel target (0 jika tabel kosong)."""
        sql = f"SELECT NVL(MAX(LANGUAGE_VERSION), 0) FROM {self.config.full_table_name}"
        with conn.cursor() as cursor:
            cursor.execute(sql)
            row = cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    def get_application_language_info(self, conn: Any) -> tuple[int, Optional[int]]:
        """Ambil jumlah row dan LANGUAGE_PACK_VERSION saat ini dari tabel APPLICATION_DATA."""
        sql = (
            f"SELECT COUNT(*), MAX(LANGUAGE_PACK_VERSION) "
            f"FROM {self.config.full_app_table_name}"
        )
        with conn.cursor() as cursor:
            cursor.execute(sql)
            row = cursor.fetchone()
        row_count = int(row[0]) if row and row[0] is not None else 0
        current_ver = int(row[1]) if row and len(row) > 1 and row[1] is not None else None
        return row_count, current_ver

    def _update_application_data_version(self, conn: Any, language_version: int) -> int:
        """Update LANGUAGE_PACK_VERSION pada tabel APPLICATION_DATA dalam transaksi aktif."""
        update_sql = (
            f"UPDATE {self.config.full_app_table_name} "
            "SET LANGUAGE_PACK_VERSION = :language_version"
        )
        with conn.cursor() as cursor:
            cursor.execute(update_sql, {"language_version": language_version})
            updated_rows = cursor.rowcount
        if isinstance(updated_rows, int) and updated_rows == 0:
            raise RuntimeError(
                f"Tidak ada row yang diperbarui di {self.config.full_app_table_name}. "
                "Pastikan tabel APPLICATION_DATA sudah memiliki minimal 1 row."
            )
        return int(updated_rows) if isinstance(updated_rows, int) else 1

    def update_application_language_version(self, language_version: int) -> int:
        """Update kolom LANGUAGE_PACK_VERSION di APPLICATION_DATA ke versi tertentu."""
        with self.connect() as conn:
            try:
                updated_rows = self._update_application_data_version(conn, language_version)
                conn.commit()
                logger.info(
                    f"✅ Berhasil UPDATE {self.config.full_app_table_name} "
                    f"(LANGUAGE_PACK_VERSION={language_version}, {updated_rows} row)."
                )
                return updated_rows
            except Exception:
                conn.rollback()
                raise

    def test_connection(self) -> dict[str, Any]:
        """Uji koneksi ke Oracle DB serta akses baca ke tabel content & application data."""
        started = time.perf_counter()
        with self.connect() as conn:
            latency_ms = (time.perf_counter() - started) * 1000
            with conn.cursor() as cursor:
                cursor.execute("SELECT USER, SYS_CONTEXT('USERENV', 'DB_NAME') FROM DUAL")
                meta_row = cursor.fetchone()

            session_user = str(meta_row[0]) if meta_row and meta_row[0] is not None else self.config.user
            db_name = str(meta_row[1]) if meta_row and len(meta_row) > 1 and meta_row[1] is not None else None
            db_version = getattr(conn, "version", None)

            table_accessible = False
            latest_version: Optional[int] = None
            table_error: Optional[str] = None
            try:
                latest_version = self.get_latest_language_version(conn)
                table_accessible = True
            except Exception as e:
                table_error = str(e)

            app_table_accessible = False
            app_row_count: Optional[int] = None
            current_app_ver: Optional[int] = None
            app_table_error: Optional[str] = None
            try:
                app_row_count, current_app_ver = self.get_application_language_info(conn)
                app_table_accessible = True
            except Exception as e:
                app_table_error = str(e)

        return {
            "dsn": self.config.dsn,
            "user": self.config.user,
            "session_user": session_user,
            "db_name": db_name,
            "db_version": str(db_version) if db_version else None,
            "table": self.config.full_table_name,
            "table_accessible": table_accessible,
            "latest_language_version": latest_version,
            "table_error": table_error,
            "app_table": self.config.full_app_table_name,
            "app_table_accessible": app_table_accessible,
            "app_row_count": app_row_count,
            "current_app_language_version": current_app_ver,
            "app_table_error": app_table_error,
            "latency_ms": latency_ms,
        }

    def preview_insert(
        self,
        json_path: Path,
        project_names: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Validasi file JSON Maverick dan ambil versi terakhir dari DB untuk preview."""
        ensure_maverick_target(json_path, project_names=project_names)
        data, payload_bytes = validate_language_pack_json(json_path)
        languages = {
            str(lang): (len(entries) if isinstance(entries, dict) else 0)
            for lang, entries in data.items()
        }

        app_row_count: Optional[int] = None
        current_app_ver: Optional[int] = None
        app_table_error: Optional[str] = None
        with self.connect() as conn:
            last_version = self.get_latest_language_version(conn)
            try:
                app_row_count, current_app_ver = self.get_application_language_info(conn)
            except Exception as e:
                app_table_error = str(e)

        return {
            "file_path": json_path,
            "table": self.config.full_table_name,
            "last_language_version": last_version,
            "next_language_version": last_version + 1,
            "version": NEW_ROW_VERSION,
            "created_by": self.config.created_by,
            "updated_by": self.config.updated_by,
            "app_table": self.config.full_app_table_name,
            "app_row_count": app_row_count,
            "current_app_language_version": current_app_ver,
            "app_table_error": app_table_error,
            "languages": languages,
            "payload_bytes": len(payload_bytes),
            "_payload_bytes_data": payload_bytes,
        }

    def insert_language_pack(
        self,
        json_path: Path,
        payload_bytes: Optional[bytes] = None,
        max_retries: int = 3,
        update_application_data: bool = True,
        project_names: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """
        Insert row baru ke LANGUAGE_CONTENT_DATA dengan LANGUAGE_VERSION = terakhir + 1,
        lalu update LANGUAGE_PACK_VERSION di APPLICATION_DATA dalam 1 transaksi atomik.
        Khusus untuk project Maverick.
        """
        ensure_maverick_target(json_path, project_names=project_names)
        if payload_bytes is None:
            _, payload_bytes = validate_language_pack_json(json_path)

        driver = self._driver()
        insert_sql = (
            f"INSERT INTO {self.config.full_table_name} ("
            "LANGUAGE_VERSION, LANGUAGE_PACK, VERSION, "
            "UPDATED_BY, UPDATED_TIME, CREATED_BY, CREATED_TIME"
            ") VALUES ("
            ":language_version, :language_pack, :version, "
            ":updated_by, SYSTIMESTAMP, :created_by, SYSTIMESTAMP"
            ")"
        )

        with self.connect() as conn:
            for attempt in range(1, max_retries + 1):
                next_version = self.get_latest_language_version(conn) + 1
                try:
                    with conn.cursor() as cursor:
                        cursor.setinputsizes(language_pack=driver.DB_TYPE_BLOB)
                        cursor.execute(
                            insert_sql,
                            {
                                "language_version": next_version,
                                "language_pack": payload_bytes,
                                "version": NEW_ROW_VERSION,
                                "updated_by": self.config.updated_by,
                                "created_by": self.config.created_by,
                            },
                        )
                    updated_app_rows = (
                        self._update_application_data_version(conn, next_version)
                        if update_application_data
                        else 0
                    )
                    conn.commit()
                    logger.info(
                        f"✅ Berhasil INSERT ke {self.config.full_table_name} "
                        f"(LANGUAGE_VERSION={next_version}, VERSION={NEW_ROW_VERSION}, "
                        f"ukuran={format_bytes(len(payload_bytes))}) "
                        f"dan UPDATE {self.config.full_app_table_name} "
                        f"(LANGUAGE_PACK_VERSION={next_version}, {updated_app_rows} row)."
                    )
                    return {
                        "table": self.config.full_table_name,
                        "language_version": next_version,
                        "version": NEW_ROW_VERSION,
                        "created_by": self.config.created_by,
                        "updated_by": self.config.updated_by,
                        "payload_bytes": len(payload_bytes),
                        "app_table": self.config.full_app_table_name,
                        "updated_app_rows": updated_app_rows,
                    }
                except Exception as e:
                    conn.rollback()
                    is_unique_conflict = "ORA-00001" in str(e)
                    if is_unique_conflict and attempt < max_retries:
                        logger.warning(
                            f"⚠️  Konflik LANGUAGE_VERSION={next_version} (ORA-00001), "
                            f"mencoba ulang ({attempt}/{max_retries})..."
                        )
                        continue
                    raise

        raise RuntimeError("Gagal menyisipkan data ke Oracle DB setelah percobaan ulang.")

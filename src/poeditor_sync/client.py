"""Client HTTP untuk berinteraksi dengan POEditor API v2."""

import logging
import sys
import time
from typing import Any, Callable, Optional, TextIO

import requests

from .config import (
    FORMAT_TO_EXTENSION,
    POEDITOR_API_BASE_URL,
    REQUEST_TIMEOUT_SECONDS,
    RETRY_ATTEMPTS,
    RETRY_DELAY_SECONDS,
    POEditorConfig,
)

logger = logging.getLogger(__name__)


def format_bytes(num_bytes: int) -> str:
    """Format ukuran byte menjadi B, KB, MB, atau GB yang mudah dibaca."""
    size = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} B" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


def _supports_unicode_bar(stream: TextIO) -> bool:
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        "█░".encode(encoding)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def render_progress_line(
    downloaded: int,
    total: Optional[int],
    width: int = 24,
    unicode_blocks: bool = True,
    step: int = 0,
) -> str:
    """Bangun string satu baris progress bar untuk unduhan file."""
    if total and total > 0:
        ratio = min(downloaded / total, 1.0)
        filled = int(width * ratio)
        fill_char, empty_char = ("█", "░") if unicode_blocks else ("#", "-")
        bar = fill_char * filled + empty_char * (width - filled)
        pct = ratio * 100
        return f"     [{bar}] {pct:5.1f}% ({format_bytes(downloaded)} / {format_bytes(total)})"

    spinner_frames = "|/-\\"
    spinner = spinner_frames[step % len(spinner_frames)]
    return f"     [{spinner}] Mengunduh... {format_bytes(downloaded)}"


class POEditorClient:
    """Client untuk berinteraksi dengan POEditor API v2."""

    def __init__(
        self,
        config: POEditorConfig,
        show_progress: bool = True,
        progress_stream: Optional[TextIO] = None,
    ):
        self.config = config
        self.show_progress = show_progress
        self.progress_stream = progress_stream
        self._projects_cache: Optional[list[dict[str, Any]]] = None
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "POEditorDownloader/1.0 (Python)"})

    def _post(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Kirim POST request ke endpoint POEditor API dengan retry logic."""
        url = f"{POEDITOR_API_BASE_URL}/{endpoint}"
        full_payload = {"api_token": self.config.api_token, **payload}

        last_exception: Optional[Exception] = None
        for attempt in range(1, RETRY_ATTEMPTS + 1):
            try:
                logger.debug(f"[Request] POST {url} | Percobaan {attempt}/{RETRY_ATTEMPTS}")
                response = self.session.post(
                    url,
                    data=full_payload,
                    timeout=REQUEST_TIMEOUT_SECONDS,
                )
                response.raise_for_status()

                json_response = response.json()
                api_status = json_response.get("response", {}).get("status")
                if api_status != "success":
                    api_message = json_response.get("response", {}).get("message", "Unknown error")
                    api_code = json_response.get("response", {}).get("code", "")
                    hint = self._build_error_hint(api_message)
                    raise ValueError(
                        f"POEditor API error: {api_message} "
                        f"(HTTP status: {api_status}, code: {api_code})"
                        f"{hint}"
                    )

                return json_response

            except (requests.ConnectionError, requests.Timeout) as e:
                last_exception = e
                logger.warning(
                    f"Koneksi gagal (percobaan {attempt}/{RETRY_ATTEMPTS}): {e}. "
                    f"Mencoba ulang dalam {RETRY_DELAY_SECONDS} detik..."
                )
                if attempt < RETRY_ATTEMPTS:
                    time.sleep(RETRY_DELAY_SECONDS)

            except requests.HTTPError as e:
                raise requests.HTTPError(
                    f"HTTP error dari server POEditor: {e.response.status_code} - {e.response.text}"
                ) from e

        assert last_exception is not None
        raise last_exception

    @staticmethod
    def _build_error_hint(api_message: str) -> str:
        msg_lower = api_message.lower()
        if "permission" in msg_lower or "unauthorized" in msg_lower:
            return (
                "\n  KEMUNGKINAN PENYEBAB:"
                "\n  1. POEDITOR_API_TOKEN salah atau sudah kadaluarsa."
                "\n     → Buat token baru di: https://poeditor.com/account/api"
                "\n  2. POEDITOR_PROJECT_ID tidak dimiliki oleh token tersebut."
                "\n     → Pastikan Project ID berasal dari akun yang sama dengan token."
                "\n  3. Token berasal dari sub-akun/anggota tim tanpa akses ke project ini."
                "\n     → Minta admin untuk memberikan akses API ke project tersebut."
            )
        if "invalid" in msg_lower and "token" in msg_lower:
            return (
                "\n  KEMUNGKINAN PENYEBAB: API token tidak valid."
                "\n  → Periksa nilai POEDITOR_API_TOKEN di file .env Anda."
                "\n  → Dapatkan token di: https://poeditor.com/account/api"
            )
        if "not found" in msg_lower or "project" in msg_lower:
            return (
                "\n  KEMUNGKINAN PENYEBAB: Project ID tidak ditemukan."
                "\n  → Periksa nilai POEDITOR_PROJECT_ID di file .env Anda."
                "\n  → Temukan Project ID di Dashboard > Project > Settings."
            )
        return ""

    def get_projects(self, refresh: bool = False) -> list[dict[str, Any]]:
        """Ambil daftar semua project yang dapat diakses oleh API token."""
        if self._projects_cache is None or refresh:
            response = self._post("projects/list", {})
            self._projects_cache = response.get("result", {}).get("projects", [])
        return self._projects_cache

    def get_project_name(self, project_id: Optional[str] = None) -> Optional[str]:
        """Cari nama project berdasarkan project_id (default: config.project_id)."""
        target_id = str(project_id or self.config.project_id or "").strip()
        if not target_id:
            return None
        projects = self.get_projects()
        for project in projects:
            if str(project.get("id", "")) == target_id:
                name = project.get("name")
                return str(name) if name else None
        return None

    def verify_credentials(self, require_project_id: bool = True) -> bool:
        """Verifikasi bahwa API token valid dan (jika diminta) project ID dapat diakses."""
        logger.info("Memverifikasi kredensial API...")
        try:
            projects = self.get_projects()
        except ValueError as e:
            logger.error(f"❌ Token API tidak valid atau ditolak server.\n  Detail: {e}")
            return False
        except (requests.ConnectionError, requests.Timeout) as e:
            logger.error(f"❌ Tidak dapat terhubung ke api.poeditor.com: {e}")
            return False

        if not projects:
            logger.warning(
                "⚠️  Token valid, tetapi tidak ada project yang terdaftar di akun ini.\n"
                "   → Pastikan project sudah dibuat di https://poeditor.com"
            )
            return False

        if not require_project_id:
            logger.info(f"✅ Token API valid. Ditemukan {len(projects)} project di akun ini.")
            return True

        project_ids_in_account = [str(p.get("id", "")) for p in projects]
        if self.config.project_id not in project_ids_in_account:
            logger.error(
                f"❌ Project ID '{self.config.project_id}' TIDAK ditemukan di akun ini.\n"
                f"   Project yang tersedia di akun ini:\n"
                + "\n".join(
                    f"   • ID: {p.get('id')}  |  Nama: {p.get('name')}"
                    for p in projects
                )
                + "\n   → Gunakan salah satu ID di atas, atau pastikan token dan project"
                  " berasal dari akun yang sama."
            )
            return False

        project_name = next(
            (p.get("name") for p in projects if str(p.get("id")) == self.config.project_id),
            "Unknown",
        )
        logger.info(
            f"✅ Kredensial valid. Project ditemukan: '{project_name}' (ID: {self.config.project_id})"
        )
        return True

    def get_project_languages(self) -> list[dict[str, Any]]:
        """Ambil daftar semua bahasa yang terdaftar dalam project."""
        logger.info(f"Mengambil daftar bahasa untuk project ID: {self.config.project_id}...")
        response = self._post("languages/list", {"id": self.config.project_id})
        languages = response.get("result", {}).get("languages", [])
        logger.info(f"Ditemukan {len(languages)} bahasa dalam project.")
        return languages

    def export_language(
        self,
        language_code: str,
        export_type: Optional[str] = None,
        fallback_language: Optional[str] = None,
        filters: Optional[list[str]] = None,
        tags: Optional[list[str]] = None,
    ) -> str:
        """Ekspor language pack untuk satu bahasa tertentu dan kembalikan URL sementara."""
        resolved_export_type = (export_type or self.config.export_type).lower()
        if resolved_export_type not in FORMAT_TO_EXTENSION:
            raise ValueError(
                f"Format ekspor tidak valid: '{resolved_export_type}'. "
                f"Pilihan yang tersedia: {list(FORMAT_TO_EXTENSION.keys())}"
            )

        payload: dict[str, Any] = {
            "id": self.config.project_id,
            "language": language_code,
            "type": resolved_export_type,
        }
        if fallback_language:
            payload["fallback_language"] = fallback_language
        if filters:
            payload["filters[]"] = filters
        if tags:
            payload["tags[]"] = tags

        logger.info(f"  → Meminta ekspor untuk bahasa: '{language_code}' (format: {resolved_export_type})")
        response = self._post("projects/export", payload)
        download_url = response.get("result", {}).get("url", "")
        if not download_url:
            raise ValueError(
                f"URL unduhan tidak ditemukan dalam respons API untuk bahasa '{language_code}'."
            )
        return download_url

    def download_file(
        self,
        url: str,
        progress_callback: Optional[Callable[[int, Optional[int]], None]] = None,
    ) -> bytes:
        """Unduh file dari URL sementara POEditor CDN dengan progress bar streaming."""
        try:
            response = self.session.get(url, timeout=REQUEST_TIMEOUT_SECONDS, stream=True)
            response.raise_for_status()

            raw_length = response.headers.get("Content-Length", "").strip()
            total_bytes: Optional[int] = (
                int(raw_length) if raw_length.isdigit() and int(raw_length) > 0 else None
            )

            stream = self.progress_stream or sys.stdout
            unicode_ok = _supports_unicode_bar(stream)
            buffer = bytearray()
            downloaded = 0
            step = 0

            for chunk in response.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                buffer.extend(chunk)
                downloaded += len(chunk)
                step += 1
                if progress_callback:
                    progress_callback(downloaded, total_bytes)
                if self.show_progress:
                    line = render_progress_line(
                        downloaded, total_bytes, unicode_blocks=unicode_ok, step=step
                    )
                    stream.write(f"\r{line}")
                    stream.flush()

            if self.show_progress and downloaded > 0:
                final_line = render_progress_line(
                    downloaded, total_bytes or downloaded, unicode_blocks=unicode_ok, step=step
                )
                stream.write(f"\r{final_line}\n")
                stream.flush()

            return bytes(buffer)
        except requests.HTTPError as e:
            raise requests.HTTPError(
                f"Gagal mengunduh file dari CDN: {e.response.status_code}"
            ) from e

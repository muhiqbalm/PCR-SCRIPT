"""Konfigurasi dan konstanta untuk integrasi POEditor API v2."""

import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

POEDITOR_API_BASE_URL = "https://api.poeditor.com/v2"
REQUEST_TIMEOUT_SECONDS = 30
RETRY_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 2
DEFAULT_LOG_FILE = Path("logs/poeditor_download.log")
DEFAULT_LANGUAGE_MAPPING: dict[str, str] = {
    "id": "id-ID",
    "en": "en-ID",
    "en-us": "en-ID",
}

FORMAT_TO_EXTENSION: dict[str, str] = {
    "json": ".json",
    "key_value_json": ".json",
    "po": ".po",
    "pot": ".pot",
    "mo": ".mo",
    "xls": ".xls",
    "xlsx": ".xlsx",
    "apple_strings": ".strings",
    "android_strings": ".xml",
    "xlf": ".xlf",
    "xliff": ".xliff",
    "properties": ".properties",
    "strings": ".strings",
    "ts": ".ts",
    "resx": ".resx",
}


def parse_language_mapping(raw_mapping: str) -> dict[str, str]:
    """
    Parse string pemetaan bahasa berformat 'asal:target,asal2:target2'.
    Contoh: 'id:id-ID,en:en-ID' -> {'id': 'id-ID', 'en': 'en-ID'}.
    """
    mapping: dict[str, str] = {}
    for pair in raw_mapping.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if ":" not in pair:
            raise ValueError(
                f"Format pemetaan bahasa tidak valid: '{pair}'. "
                "Gunakan format 'kode_asal:kode_target', contoh: 'id:id-ID,en:en-ID'."
            )
        source, target = (part.strip() for part in pair.split(":", 1))
        if not source or not target:
            raise ValueError(
                f"Format pemetaan bahasa tidak valid: '{pair}'. "
                "Kode asal dan target tidak boleh kosong."
            )
        mapping[source] = target
    return mapping


class POEditorConfig:
    """
    Memuat dan memvalidasi konfigurasi POEditor dari file .env.
    Melempar ValueError jika variabel wajib tidak ditemukan.
    """

    def __init__(self, require_project_id: bool = True):
        load_dotenv()

        self.api_token: str = self._require_env("POEDITOR_API_TOKEN")
        self.project_id: str = (
            self._require_env("POEDITOR_PROJECT_ID")
            if require_project_id
            else os.getenv("POEDITOR_PROJECT_ID", "").strip()
        )

        self.export_type: str = os.getenv("POEDITOR_EXPORT_TYPE", "key_value_json").lower()
        self.output_dir: Path = Path(os.getenv("POEDITOR_OUTPUT_DIR", "language_packs"))

        raw_languages = os.getenv("POEDITOR_LANGUAGES", "").strip()
        self.languages: list[str] = (
            [lang.strip() for lang in raw_languages.split(",") if lang.strip()]
            if raw_languages
            else []
        )

        raw_merged_file = os.getenv("POEDITOR_MERGED_FILE", "").strip()
        self.merged_output_file: Optional[Path] = (
            Path(raw_merged_file) if raw_merged_file else None
        )

        self.language_mapping: dict[str, str] = parse_language_mapping(
            os.getenv("POEDITOR_LANGUAGE_MAP", "")
        )

        if self.export_type not in FORMAT_TO_EXTENSION:
            raise ValueError(
                f"Format ekspor tidak valid: '{self.export_type}'. "
                f"Pilihan yang tersedia: {list(FORMAT_TO_EXTENSION.keys())}"
            )

    @staticmethod
    def _require_env(key: str) -> str:
        """Ambil nilai dari environment. Lempar error jika tidak ada atau kosong."""
        value = os.getenv(key, "").strip()
        if not value:
            raise ValueError(
                f"Variabel lingkungan wajib tidak ditemukan atau kosong: '{key}'. "
                "Pastikan file .env sudah dikonfigurasi dengan benar."
            )
        return value

    def __repr__(self) -> str:
        masked_token = self.api_token[:4] + "****" + self.api_token[-4:]
        return (
            f"POEditorConfig("
            f"api_token='{masked_token}', "
            f"project_id='{self.project_id}', "
            f"export_type='{self.export_type}', "
            f"output_dir='{self.output_dir}', "
            f"languages={self.languages or 'ALL'})"
        )

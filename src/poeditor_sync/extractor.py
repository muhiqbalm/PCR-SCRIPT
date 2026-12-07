"""Fungsi unduh, ekstrak, dan penggabungan localization POEditor."""

import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import requests

from .client import POEditorClient
from .config import FORMAT_TO_EXTENSION, POEditorConfig

logger = logging.getLogger(__name__)


def prepare_output_directory(output_dir: Path) -> None:
    """Buat direktori output jika belum ada."""
    output_dir.mkdir(parents=True, exist_ok=True)
    logger.info(f"Direktori output: '{output_dir.resolve()}'")


def save_language_file(
    content: bytes,
    language_code: str,
    export_type: str,
    output_dir: Path,
) -> Path:
    """Simpan konten language pack ke file `<language_code>.<ext>`."""
    extension = FORMAT_TO_EXTENSION.get(export_type, ".bin")
    file_path = output_dir / f"{language_code}{extension}"

    file_path.write_bytes(content)
    file_size_kb = len(content) / 1024
    logger.info(f"     ✅ Tersimpan: '{file_path}' ({file_size_kb:.1f} KB)")
    return file_path


def print_summary(results: dict[str, str]) -> None:
    """Cetak ringkasan hasil unduhan ke konsol."""
    success_count = sum(1 for v in results.values() if v == "success")
    failed_count = len(results) - success_count

    print("\n" + "=" * 60)
    print("  RINGKASAN HASIL UNDUHAN LANGUAGE PACK")
    print("=" * 60)
    print(f"  Total bahasa diproses : {len(results)}")
    print(f"  Berhasil              : {success_count}")
    print(f"  Gagal                 : {failed_count}")
    print("-" * 60)
    for lang, status in results.items():
        icon = "✅" if status == "success" else "❌"
        print(f"  {icon} [{lang}] {status}")
    print("=" * 60 + "\n")


def parse_localization_json(content: bytes | str) -> dict[str, Any]:
    """
    Parse konten ekspor JSON POEditor menjadi dictionary key-value.
    Mendukung `key_value_json` (object) maupun `json` (array of {term, definition}).
    """
    if isinstance(content, bytes):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise ValueError(f"Konten bukan UTF-8 yang valid: {e}") from e
    else:
        text = content

    if not text.strip():
        return {}

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Gagal mem-parse JSON localization: {e}") from e

    if isinstance(parsed, dict):
        return parsed

    if isinstance(parsed, list):
        result: dict[str, Any] = {}
        for item in parsed:
            if not isinstance(item, dict):
                raise ValueError("Item dalam array JSON POEditor harus berupa object.")
            term = item.get("term")
            if term is None or term == "":
                continue
            definition = item.get("definition", "")
            result[str(term)] = "" if definition is None else definition
        return result

    raise ValueError(
        f"Struktur JSON localization tidak didukung: {type(parsed).__name__}. "
        "Harapkan JSON object atau array POEditor."
    )


def extract_localization(
    client: POEditorClient,
    language_code: str,
    export_type: str = "key_value_json",
    fallback_language: Optional[str] = None,
    filters: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Ekstrak data localization untuk satu bahasa dari POEditor menjadi dictionary Python."""
    if export_type.lower() not in {"key_value_json", "json"}:
        raise ValueError(
            f"extract_localization hanya mendukung format JSON ('key_value_json' atau 'json'), "
            f"bukan '{export_type}'."
        )

    download_url = client.export_language(
        language_code=language_code,
        export_type=export_type,
        fallback_language=fallback_language,
        filters=filters,
        tags=tags,
    )
    logger.info(f"     → Mengunduh dan mengekstrak JSON untuk '{language_code}'...")
    raw_content = client.download_file(download_url)
    return parse_localization_json(raw_content)


def merge_localizations(
    localizations: dict[str, dict[str, Any]],
    language_mapping: Optional[dict[str, str]] = None,
) -> dict[str, dict[str, Any]]:
    """
    Gabungkan dictionary localization per bahasa menjadi format:
    {"id-ID": {...}, "en-ID": {...}}
    """
    mapping = language_mapping or {}
    lower_mapping = {k.lower(): v for k, v in mapping.items()}
    merged: dict[str, dict[str, Any]] = {}

    for source_code, entries in localizations.items():
        target_code = mapping.get(
            source_code,
            lower_mapping.get(source_code.lower(), source_code),
        )
        if target_code not in merged:
            merged[target_code] = {}
        merged[target_code].update(entries)

    return merged


def sanitize_filename(name: str, fallback: str = "localization") -> str:
    """
    Bersihkan nama project agar aman dijadikan nama file lintas OS (khususnya Windows).
    Contoh: 'PCR / Mobile App' -> 'PCR_Mobile_App'.
    """
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name.strip())
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip(" ._")
    return cleaned or fallback


def build_project_output_path(
    output_dir: Path,
    project_name: Optional[str] = None,
    project_id: Optional[str] = None,
    extension: str = ".json",
) -> Path:
    """Bangun path file output JSON berdasarkan nama project (fallback ke ID / localization)."""
    fallback = f"project_{project_id}" if project_id else "localization"
    stem = sanitize_filename(project_name or "", fallback=fallback)
    ext = extension if extension.startswith(".") else f".{extension}"
    return output_dir / f"{stem}{ext}"


def build_multi_project_output_path(
    output_dir: Path,
    project_names: list[str],
    extension: str = ".json",
) -> Path:
    """Bangun path file output JSON dari gabungan beberapa nama project."""
    parts = [sanitize_filename(name, fallback="") for name in project_names]
    parts = [part for part in parts if part]
    stem = "_".join(parts) if parts else "merged_projects"
    ext = extension if extension.startswith(".") else f".{extension}"
    return output_dir / f"{stem}{ext}"


def _deep_merge_dicts(target: dict[str, Any], incoming: dict[str, Any]) -> int:
    """Gabungkan dict incoming ke target secara rekursif. Mengembalikan jumlah key yang tertimpa."""
    overwritten = 0
    for key, value in incoming.items():
        if key in target and isinstance(target[key], dict) and isinstance(value, dict):
            overwritten += _deep_merge_dicts(target[key], value)
        else:
            if key in target:
                overwritten += 1
            target[key] = value
    return overwritten


def merge_multi_project_localizations(
    project_localizations: list[dict[str, dict[str, Any]]],
) -> dict[str, dict[str, Any]]:
    """
    Gabungkan hasil localization dari beberapa project menjadi satu dictionary:
    {"id-ID": {...}, "en-ID": {...}}.
    Project berikutnya akan menimpa key yang sama jika terjadi duplikasi.
    """
    merged: dict[str, dict[str, Any]] = {}
    for proj_idx, per_lang in enumerate(project_localizations, start=1):
        for lang_code, entries in per_lang.items():
            if lang_code not in merged:
                merged[lang_code] = {}
            overwritten = _deep_merge_dicts(merged[lang_code], entries)
            if overwritten:
                logger.warning(
                    f"⚠️  Project #{proj_idx} menimpa {overwritten} key yang sama pada bahasa '{lang_code}'."
                )
    return merged


def save_merged_localization(merged_data: dict[str, dict[str, Any]], output_file: Path) -> Path:
    """Simpan hasil gabungan localization ke file JSON dengan indentasi rapi."""
    output_file.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(merged_data, ensure_ascii=False, indent=2) + "\n"
    output_file.write_text(serialized, encoding="utf-8")
    size_kb = len(serialized.encode("utf-8")) / 1024
    logger.info(f"✅ File gabungan localization tersimpan: '{output_file}' ({size_kb:.1f} KB)")
    return output_file


def merge_local_json_files(
    input_dir: Path,
    output_file: Optional[Path] = None,
    language_mapping: Optional[dict[str, str]] = None,
) -> dict[str, dict[str, Any]]:
    """Gabungkan seluruh file JSON bahasa di direktori lokal menjadi satu JSON."""
    if not input_dir.exists():
        raise FileNotFoundError(f"Direktori input tidak ditemukan: '{input_dir}'")

    resolved_output = output_file.resolve() if output_file else None
    per_language: dict[str, dict[str, Any]] = {}

    for json_path in sorted(input_dir.glob("*.json")):
        if resolved_output and json_path.resolve() == resolved_output:
            continue
        per_language[json_path.stem] = parse_localization_json(json_path.read_bytes())

    merged = merge_localizations(per_language, language_mapping=language_mapping)
    if output_file:
        save_merged_localization(merged, output_file)
    return merged


def resolve_target_languages(
    client: POEditorClient,
    configured_languages: list[str],
    override_languages: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """Tentukan daftar bahasa target dari override argumen, konfigurasi .env, atau API."""
    chosen = override_languages if override_languages is not None else configured_languages
    if chosen:
        logger.info(f"Mode: Bahasa spesifik → {chosen}")
        return [{"code": code, "name": code} for code in chosen]

    all_languages = client.get_project_languages()
    logger.info(f"Mode: Semua bahasa dalam project ({len(all_languages)} bahasa)")
    return all_languages


def extract_and_merge_localizations(
    config: POEditorConfig,
    client: POEditorClient,
    languages: Optional[list[str]] = None,
    language_mapping: Optional[dict[str, str]] = None,
    export_type: str = "key_value_json",
    output_file: Optional[Path] = None,
    fallback_language: Optional[str] = None,
    filters: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    skip_failed: bool = False,
) -> dict[str, dict[str, Any]]:
    """Ekstrak localization dari POEditor lalu gabungkan menjadi satu JSON terpadu."""
    target_languages = resolve_target_languages(client, config.languages, languages)
    if not target_languages:
        logger.warning("Tidak ada bahasa yang ditemukan untuk diekstrak.")
        return {}

    per_language: dict[str, dict[str, Any]] = {}
    total = len(target_languages)

    for idx, lang in enumerate(target_languages, start=1):
        lang_code = lang.get("code", "unknown")
        lang_name = lang.get("name", lang_code)
        logger.info(f"[{idx}/{total}] Mengekstrak: {lang_name} ({lang_code})")
        try:
            per_language[lang_code] = extract_localization(
                client=client,
                language_code=lang_code,
                export_type=export_type,
                fallback_language=fallback_language,
                filters=filters,
                tags=tags,
            )
            logger.info(
                f"     ✅ Berhasil ekstrak {len(per_language[lang_code])} key untuk '{lang_code}'"
            )
        except Exception as e:
            if skip_failed:
                logger.error(f"     ❌ Gagal mengekstrak '{lang_code}' (dilewati): {e}")
                continue
            raise RuntimeError(
                f"Gagal mengekstrak localization untuk bahasa '{lang_code}': {e}"
            ) from e

    effective_mapping = language_mapping if language_mapping is not None else config.language_mapping
    merged = merge_localizations(per_language, language_mapping=effective_mapping)

    if output_file:
        save_merged_localization(merged, output_file)

    return merged


def extract_and_merge_projects(
    config: POEditorConfig,
    client: POEditorClient,
    project_specs: list[dict[str, Any]],
    language_mapping: Optional[dict[str, str]] = None,
    export_type: str = "key_value_json",
    output_file: Optional[Path] = None,
    fallback_language: Optional[str] = None,
    filters: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    skip_failed: bool = False,
) -> dict[str, dict[str, Any]]:
    """
    Ekstrak localization dari beberapa project POEditor lalu gabungkan menjadi 1 JSON.

    Args:
        project_specs: List dict berisi minimal {"id": "<project_id>"} dan opsional
                       "name" serta "languages" (list[str] atau None untuk semua bahasa).
    """
    if not project_specs:
        return {}

    prev_project_id = config.project_id
    per_project_results: list[dict[str, dict[str, Any]]] = []

    try:
        total_projects = len(project_specs)
        for idx, spec in enumerate(project_specs, start=1):
            project_id = str(spec["id"])
            project_name = spec.get("name") or project_id
            project_languages = spec.get("languages")

            config.project_id = project_id
            logger.info("=" * 60)
            logger.info(f"Project [{idx}/{total_projects}]: {project_name} (ID: {project_id})")
            logger.info("=" * 60)

            project_data = extract_and_merge_localizations(
                config=config,
                client=client,
                languages=project_languages,
                language_mapping=language_mapping,
                export_type=export_type,
                output_file=None,
                fallback_language=fallback_language,
                filters=filters,
                tags=tags,
                skip_failed=skip_failed,
            )
            per_project_results.append(project_data)
    finally:
        config.project_id = prev_project_id

    merged = merge_multi_project_localizations(per_project_results)
    if output_file:
        save_merged_localization(merged, output_file)

    return merged


def run_download(
    config: POEditorConfig,
    client: POEditorClient,
    fallback_language: Optional[str] = None,
    filters: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
) -> dict[str, str]:
    """Orkestrasi unduhan file language pack per bahasa."""
    prepare_output_directory(config.output_dir)
    target_languages = resolve_target_languages(client, config.languages)
    if not target_languages:
        logger.warning("Tidak ada bahasa yang ditemukan untuk diunduh.")
        return {}

    results: dict[str, str] = {}
    total = len(target_languages)
    start_time = datetime.now()

    logger.info(f"\nMulai unduhan pada {start_time.strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("-" * 60)

    for idx, lang in enumerate(target_languages, start=1):
        lang_code = lang.get("code", "unknown")
        lang_name = lang.get("name", lang_code)
        logger.info(f"[{idx}/{total}] Memproses: {lang_name} ({lang_code})")

        try:
            download_url = client.export_language(
                language_code=lang_code,
                fallback_language=fallback_language,
                filters=filters,
                tags=tags,
            )
            logger.info("     → Mengunduh dari URL CDN...")
            file_content = client.download_file(download_url)
            save_language_file(
                content=file_content,
                language_code=lang_code,
                export_type=config.export_type,
                output_dir=config.output_dir,
            )
            results[lang_code] = "success"
        except ValueError as e:
            logger.error(f"     ❌ Error validasi untuk '{lang_code}': {e}")
            results[lang_code] = f"failed: {e}"
        except requests.HTTPError as e:
            logger.error(f"     ❌ HTTP error untuk '{lang_code}': {e}")
            results[lang_code] = f"failed: HTTP error - {e}"
        except requests.ConnectionError as e:
            logger.error(f"     ❌ Koneksi terputus untuk '{lang_code}': {e}")
            results[lang_code] = f"failed: connection error - {e}"
        except requests.Timeout:
            logger.error(f"     ❌ Request timeout untuk '{lang_code}'.")
            results[lang_code] = "failed: request timeout"
        except OSError as e:
            logger.error(f"     ❌ Gagal menyimpan file untuk '{lang_code}': {e}")
            results[lang_code] = f"failed: file write error - {e}"
        except Exception as e:
            logger.exception(f"     ❌ Error tak terduga untuk '{lang_code}': {e}")
            results[lang_code] = f"failed: unexpected error - {e}"

    duration = (datetime.now() - start_time).total_seconds()
    logger.info(f"\nSelesai dalam {duration:.2f} detik.")
    return results

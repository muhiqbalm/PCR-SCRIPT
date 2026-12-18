"""Antarmuka CLI dan menu interaktif POEditor Localization Manager."""

import argparse
from datetime import datetime
import logging
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from .client import POEditorClient, format_bytes
from .config import (
    DEFAULT_LANGUAGE_MAPPING,
    DEFAULT_LOG_FILE,
    POEditorConfig,
    parse_language_mapping,
)
from .extractor import (
    build_multi_project_output_path,
    build_project_output_path,
    extract_and_merge_localizations,
    extract_and_merge_projects,
    merge_local_json_files,
    print_summary,
    run_download,
)
from .oracle_db import (
    OracleConfig,
    OracleLanguagePackRepository,
    ensure_maverick_target,
    format_connection_test_result,
    format_insert_preview,
    is_maverick_name,
)

logger = logging.getLogger(__name__)


def configure_logging(log_file: Path = DEFAULT_LOG_FILE) -> None:
    """Konfigurasi logging ke stdout dan file log di folder logs/."""
    root_logger = logging.getLogger()
    if root_logger.handlers:
        return
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )


def select_project(
    client: POEditorClient,
    config: POEditorConfig,
    input_func=input,
    print_func=print,
    title: str = "DAFTAR PROJECT POEDITOR TERSEDIA",
) -> Optional[dict[str, Any]]:
    """Tampilkan daftar project POEditor yang tersedia dan minta pengguna memilih."""
    projects = client.get_projects()
    if not projects:
        print_func("⚠️  Tidak ada project yang tersedia di akun POEditor ini.")
        return None

    default_idx: Optional[int] = None
    print_func("\n" + "-" * 60)
    print_func(f"  {title}")
    print_func("-" * 60)
    for idx, project in enumerate(projects, start=1):
        pid = str(project.get("id", ""))
        name = project.get("name", "Unknown")
        is_default = bool(config.project_id and pid == config.project_id)
        if is_default:
            default_idx = idx
        marker = " (default .env)" if is_default else ""
        print_func(f"  {idx}. [{pid}] {name}{marker}")
    print_func("  0. Kembali ke menu utama")
    print_func("-" * 60)

    while True:
        prompt_text = (
            f"Pilih nomor project [Enter = {default_idx}]: "
            if default_idx is not None
            else "Pilih nomor project: "
        )
        choice = input_func(prompt_text).strip()

        if choice == "" and default_idx is not None:
            return projects[default_idx - 1]
        if choice == "0":
            return None
        if choice.isdigit():
            idx = int(choice)
            if 1 <= idx <= len(projects):
                return projects[idx - 1]

        print_func("❌ Pilihan tidak valid. Masukkan nomor project yang tersedia (atau 0 untuk batal).")


def select_languages_prompt(
    client: POEditorClient,
    input_func=input,
    print_func=print,
) -> list[str]:
    """Tampilkan daftar bahasa project dan izinkan pengguna memilih semua atau sebagian."""
    available = client.get_project_languages()
    if not available:
        print_func("⚠️  Project ini belum memiliki bahasa terdaftar.")
        return []

    print_func("\nDaftar bahasa pada project:")
    for idx, lang in enumerate(available, start=1):
        code = lang.get("code", "")
        name = lang.get("name", code)
        pct = lang.get("percentage", 0)
        print_func(f"  {idx}. [{code}] {name} ({pct:.1f}%)")

    all_codes = [str(lang.get("code", "")) for lang in available if lang.get("code")]
    code_map = {code.lower(): code for code in all_codes}

    while True:
        raw = input_func(
            "Pilih bahasa (Enter = semua, atau nomor/kode pisah koma, misal 1,2 atau id-ID,en-ID): "
        ).strip()
        if not raw:
            return all_codes

        selected: list[str] = []
        valid = True
        for token in (part.strip() for part in raw.split(",") if part.strip()):
            if token.isdigit():
                idx = int(token)
                if 1 <= idx <= len(available):
                    code = str(available[idx - 1].get("code", ""))
                    if code and code not in selected:
                        selected.append(code)
                    continue
            elif token.lower() in code_map:
                code = code_map[token.lower()]
                if code not in selected:
                    selected.append(code)
                continue

            print_func(f"❌ Bahasa '{token}' tidak ditemukan di project ini.")
            valid = False
            break

        if valid and selected:
            return selected


def _prompt_language_mapping(
    default_mapping: dict[str, str],
    input_func=input,
    print_func=print,
) -> dict[str, str]:
    """Minta pemetaan kode bahasa opsional dari pengguna (Enter = pakai default)."""
    default_hint = (
        ",".join(f"{k}:{v}" for k, v in default_mapping.items())
        if default_mapping
        else "tidak ada"
    )
    while True:
        raw = input_func(
            f"Pemetaan kode bahasa [Enter = {default_hint} | 'none' = tanpa pemetaan]: "
        ).strip()
        if not raw:
            return dict(default_mapping)
        if raw.lower() in {"none", "-"}:
            return {}
        try:
            return parse_language_mapping(raw)
        except ValueError as e:
            print_func(f"❌ {e}")


def select_local_json_file(
    output_dir: Path,
    input_func=input,
    print_func=print,
    only_maverick: bool = True,
) -> Optional[Path]:
    """Tampilkan daftar file JSON di direktori output dan minta pengguna memilih satu file."""
    all_json_files = (
        sorted(output_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if output_dir.exists()
        else []
    )
    json_files = (
        [p for p in all_json_files if is_maverick_name(p.stem)]
        if only_maverick
        else all_json_files
    )
    hidden_count = len(all_json_files) - len(json_files)

    print_func("\n" + "-" * 60)
    title_suffix = " (KHUSUS MAVERICK)" if only_maverick else ""
    print_func(f"  DAFTAR FILE JSON DI '{output_dir}'{title_suffix}")
    print_func("-" * 60)
    if json_files:
        for idx, file_path in enumerate(json_files, start=1):
            stat = file_path.stat()
            modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            print_func(f"  {idx}. {file_path.name} ({format_bytes(stat.st_size)} | {modified})")
    else:
        empty_msg = (
            "  (Belum ada file JSON Maverick di direktori ini)"
            if only_maverick
            else "  (Belum ada file .json di direktori ini)"
        )
        print_func(empty_msg)
    if hidden_count > 0:
        print_func(f"  ℹ️  {hidden_count} file non-Maverick disembunyikan (belum didukung untuk DB).")
    print_func("  0. Kembali ke menu utama")
    print_func("-" * 60)

    while True:
        choice = input_func(
            "Pilih nomor file (atau masukkan path file JSON manual): "
        ).strip()
        if choice == "0":
            return None
        if not choice:
            print_func("❌ Pilihan tidak boleh kosong.")
            continue
        if choice.isdigit():
            idx = int(choice)
            if 1 <= idx <= len(json_files):
                return json_files[idx - 1]
            print_func("❌ Nomor file tidak valid.")
            continue

        manual_path = Path(choice)
        if manual_path.exists() and manual_path.is_file():
            if only_maverick and not is_maverick_name(manual_path.stem):
                print_func(
                    f"❌ File '{manual_path.name}' bukan project Maverick. "
                    "Insert ke Oracle DB saat ini hanya diizinkan untuk project Maverick."
                )
                continue
            return manual_path
        print_func(f"❌ File tidak ditemukan: '{manual_path}'.")


def prompt_and_insert_to_oracle(
    json_path: Path,
    input_func=input,
    print_func=print,
    oracle_repo_factory: Optional[Callable[[], OracleLanguagePackRepository]] = None,
    auto_confirm: bool = False,
    project_names: Optional[list[str]] = None,
) -> bool:
    """
    Validasi JSON Maverick, tampilkan preview insert (termasuk LANGUAGE_VERSION terbaru dari Oracle DB),
    lalu minta konfirmasi pengguna sebelum melakukan INSERT.
    """
    try:
        ensure_maverick_target(json_path, project_names=project_names)
        repo = (
            oracle_repo_factory()
            if oracle_repo_factory is not None
            else OracleLanguagePackRepository(OracleConfig())
        )
        preview = repo.preview_insert(json_path)
    except Exception as e:
        print_func(f"❌ Gagal menyiapkan preview Oracle DB: {e}")
        return False

    print_func(format_insert_preview(preview))

    if not auto_confirm:
        confirm = input_func("Lanjutkan INSERT ke Oracle DB? [y/N]: ").strip().lower()
        if confirm not in {"y", "yes", "ya"}:
            print_func("ℹ️  Insert ke Oracle DB dibatalkan.")
            return False

    try:
        result = repo.insert_language_pack(
            json_path,
            payload_bytes=preview.get("_payload_bytes_data"),
        )
        app_summary = (
            f" | {result['app_table']}.LANGUAGE_PACK_VERSION={result['language_version']} "
            f"({result.get('updated_app_rows', 0)} row)"
            if result.get("app_table")
            else ""
        )
        print_func(
            f"✅ Berhasil INSERT ke {result['table']} | "
            f"LANGUAGE_VERSION={result['language_version']} | VERSION={result['version']}"
            f"{app_summary}."
        )
        return True
    except Exception as e:
        print_func(f"❌ Gagal INSERT ke Oracle DB: {e}")
        return False


def test_oracle_connection(
    print_func=print,
    oracle_repo_factory: Optional[Callable[[], OracleLanguagePackRepository]] = None,
) -> bool:
    """Uji koneksi ke Oracle DB menggunakan konfigurasi di .env."""
    try:
        repo = (
            oracle_repo_factory()
            if oracle_repo_factory is not None
            else OracleLanguagePackRepository(OracleConfig())
        )
        result = repo.test_connection()
    except Exception as e:
        print_func(f"❌ Gagal terhubung ke Oracle DB: {e}")
        return False

    print_func(format_connection_test_result(result))
    return bool(result.get("table_accessible") and result.get("app_table_accessible", True))


def run_interactive_menu(
    config: POEditorConfig,
    client: POEditorClient,
    fallback_language: Optional[str] = None,
    filters: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    input_func=input,
    print_func=print,
    oracle_repo_factory: Optional[Callable[[], OracleLanguagePackRepository]] = None,
) -> None:
    """Jalankan menu interaktif CLI agar pengguna dapat memilih aksi dan project POEditor."""
    while True:
        print_func("\n" + "=" * 60)
        print_func("  POEditor Localization Manager — Menu Utama")
        print_func("=" * 60)
        print_func("  1. Extract & gabung localization ke satu JSON (1 project)")
        print_func("  2. Extract & gabung localization dari 2 project ke satu JSON")
        print_func("  3. Insert file JSON Maverick dari language_packs/ ke Oracle DB")
        print_func("  4. Test koneksi ke Oracle DB")
        print_func("  5. Lihat daftar project & bahasa")
        print_func("  6. Keluar")
        print_func("=" * 60)

        try:
            choice = input_func("Pilih menu [1-6]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print_func("\nKeluar dari program.")
            break

        if choice == "6":
            print_func("Terima kasih, sampai jumpa!")
            break

        if choice == "1":
            project = select_project(client, config, input_func=input_func, print_func=print_func)
            if not project:
                continue

            config.project_id = str(project.get("id", ""))
            print_func(f"→ Project dipilih: {project.get('name')} (ID: {config.project_id})")

            chosen_languages = select_languages_prompt(client, input_func=input_func, print_func=print_func)
            if not chosen_languages:
                continue

            default_mapping = config.language_mapping or dict(DEFAULT_LANGUAGE_MAPPING)
            lang_mapping = _prompt_language_mapping(
                default_mapping, input_func=input_func, print_func=print_func
            )
            default_output = config.merged_output_file or build_project_output_path(
                config.output_dir,
                project_name=project.get("name"),
                project_id=config.project_id,
            )
            raw_output = input_func(
                f"File JSON output [Enter = {default_output}]: "
            ).strip()
            output_file = Path(raw_output) if raw_output else default_output

            merge_export_type = (
                config.export_type
                if config.export_type in {"key_value_json", "json"}
                else "key_value_json"
            )
            try:
                merged = extract_and_merge_localizations(
                    config=config,
                    client=client,
                    languages=chosen_languages,
                    language_mapping=lang_mapping,
                    export_type=merge_export_type,
                    output_file=output_file,
                    fallback_language=fallback_language,
                    filters=filters,
                    tags=tags,
                )
                print_func(
                    f"✅ Berhasil ekstrak & gabung {len(merged)} bahasa "
                    f"({', '.join(merged.keys())}) ke '{output_file}'."
                )
                project_name = str(project.get("name", ""))
                if is_maverick_name(project_name) and is_maverick_name(output_file.stem):
                    ask_insert = input_func(
                        "Insert hasil JSON Maverick ini ke Oracle DB sekarang? [y/N]: "
                    ).strip().lower()
                    if ask_insert in {"y", "yes", "ya"}:
                        prompt_and_insert_to_oracle(
                            output_file,
                            input_func=input_func,
                            print_func=print_func,
                            oracle_repo_factory=oracle_repo_factory,
                            project_names=[project_name],
                        )
                else:
                    print_func(
                        f"ℹ️  Insert Oracle DB saat ini hanya aktif untuk project Maverick "
                        f"(project '{project_name}' belum didukung)."
                    )
            except Exception as e:
                print_func(f"❌ Gagal mengekstrak & menggabungkan localization: {e}")

        elif choice == "2":
            projects = client.get_projects()
            if len(projects) < 2:
                print_func("⚠️  Minimal dibutuhkan 2 project di akun POEditor untuk fitur ini.")
                continue

            project1 = select_project(
                client,
                config,
                input_func=input_func,
                print_func=print_func,
                title="PILIH PROJECT PERTAMA (1/2)",
            )
            if not project1:
                continue

            p1_id = str(project1.get("id", ""))
            p1_name = str(project1.get("name", p1_id))
            config.project_id = p1_id
            print_func(f"→ Project 1 dipilih: {p1_name} (ID: {p1_id})")
            p1_languages = select_languages_prompt(client, input_func=input_func, print_func=print_func)
            if not p1_languages:
                continue

            project2: Optional[dict[str, Any]] = None
            while True:
                candidate = select_project(
                    client,
                    config,
                    input_func=input_func,
                    print_func=print_func,
                    title="PILIH PROJECT KEDUA (2/2)",
                )
                if not candidate:
                    break
                if str(candidate.get("id", "")) == p1_id:
                    print_func("⚠️  Project kedua tidak boleh sama dengan project pertama. Pilih project lain.")
                    continue
                project2 = candidate
                break

            if not project2:
                continue

            p2_id = str(project2.get("id", ""))
            p2_name = str(project2.get("name", p2_id))
            config.project_id = p2_id
            print_func(f"→ Project 2 dipilih: {p2_name} (ID: {p2_id})")
            p2_languages = select_languages_prompt(client, input_func=input_func, print_func=print_func)
            if not p2_languages:
                continue

            default_mapping = config.language_mapping or dict(DEFAULT_LANGUAGE_MAPPING)
            lang_mapping = _prompt_language_mapping(
                default_mapping, input_func=input_func, print_func=print_func
            )
            default_output = config.merged_output_file or build_multi_project_output_path(
                config.output_dir,
                [p1_name, p2_name],
            )
            raw_output = input_func(
                f"File JSON output [Enter = {default_output}]: "
            ).strip()
            output_file = Path(raw_output) if raw_output else default_output

            merge_export_type = (
                config.export_type
                if config.export_type in {"key_value_json", "json"}
                else "key_value_json"
            )
            try:
                merged = extract_and_merge_projects(
                    config=config,
                    client=client,
                    project_specs=[
                        {"id": p1_id, "name": p1_name, "languages": p1_languages},
                        {"id": p2_id, "name": p2_name, "languages": p2_languages},
                    ],
                    language_mapping=lang_mapping,
                    export_type=merge_export_type,
                    output_file=output_file,
                    fallback_language=fallback_language,
                    filters=filters,
                    tags=tags,
                )
                print_func(
                    f"✅ Berhasil ekstrak & gabung 2 project ({p1_name} + {p2_name}) "
                    f"dengan {len(merged)} bahasa ({', '.join(merged.keys())}) ke '{output_file}'."
                )
                if (
                    is_maverick_name(p1_name)
                    and is_maverick_name(p2_name)
                    and is_maverick_name(output_file.stem)
                ):
                    ask_insert = input_func(
                        "Insert hasil JSON Maverick ini ke Oracle DB sekarang? [y/N]: "
                    ).strip().lower()
                    if ask_insert in {"y", "yes", "ya"}:
                        prompt_and_insert_to_oracle(
                            output_file,
                            input_func=input_func,
                            print_func=print_func,
                            oracle_repo_factory=oracle_repo_factory,
                            project_names=[p1_name, p2_name],
                        )
                else:
                    print_func(
                        f"ℹ️  Insert Oracle DB saat ini hanya aktif untuk project Maverick "
                        f"('{p1_name} + {p2_name}' belum didukung)."
                    )
            except Exception as e:
                print_func(f"❌ Gagal mengekstrak & menggabungkan 2 project: {e}")

        elif choice == "3":
            chosen_json = select_local_json_file(
                config.output_dir, input_func=input_func, print_func=print_func
            )
            if not chosen_json:
                continue
            prompt_and_insert_to_oracle(
                chosen_json,
                input_func=input_func,
                print_func=print_func,
                oracle_repo_factory=oracle_repo_factory,
            )

        elif choice == "4":
            test_oracle_connection(
                print_func=print_func,
                oracle_repo_factory=oracle_repo_factory,
            )

        elif choice == "5":
            project = select_project(client, config, input_func=input_func, print_func=print_func)
            if not project:
                continue
            config.project_id = str(project.get("id", ""))
            langs = client.get_project_languages()
            print_func(f"\nBahasa dalam project '{project.get('name')}' (ID: {config.project_id}):")
            if not langs:
                print_func("  (Belum ada bahasa terdaftar)")
            for lang in langs:
                pct = lang.get("percentage", 0)
                print_func(f"  • [{lang.get('code')}] {lang.get('name')} — {pct:.1f}%")

        else:
            print_func("❌ Pilihan menu tidak valid. Silakan pilih angka 1 sampai 6.")


def build_arg_parser() -> argparse.ArgumentParser:
    """Bangun parser argumen CLI."""
    parser = argparse.ArgumentParser(
        description="Unduh dan/atau ekstrak & gabungkan localization dari POEditor API v2."
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Jalankan unduhan langsung tanpa menu interaktif (menggunakan POEDITOR_PROJECT_ID di .env).",
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        help="Ekstrak localization dan gabungkan menjadi satu file JSON ({'id-ID': {}, 'en-ID': {}}).",
    )
    parser.add_argument(
        "--insert-db",
        type=Path,
        default=None,
        help="Insert file JSON language pack tertentu ke Oracle DB (dengan preview & konfirmasi).",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Lewati prompt konfirmasi saat menggunakan --insert-db.",
    )
    parser.add_argument(
        "--test-db",
        action="store_true",
        help="Uji koneksi ke Oracle DB dan akses tabel target sesuai konfigurasi .env.",
    )
    parser.add_argument(
        "--output-file",
        type=Path,
        default=None,
        help="Path file JSON gabungan (default: POEDITOR_MERGED_FILE atau <output_dir>/<nama_project>.json).",
    )
    parser.add_argument(
        "--languages",
        type=str,
        default=None,
        help="Override daftar kode bahasa, pisahkan dengan koma (contoh: id-ID,en-ID).",
    )
    parser.add_argument(
        "--lang-map",
        type=str,
        default=None,
        help="Pemetaan kode bahasa POEditor ke target key JSON (contoh: id:id-ID,en:en-ID).",
    )
    parser.add_argument(
        "--export-type",
        type=str,
        default=None,
        help="Format ekspor untuk mode --merge ('key_value_json' atau 'json').",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> None:
    """Titik masuk utama CLI."""
    configure_logging()
    args = build_arg_parser().parse_args(argv)
    if args.test_db:
        ok = test_oracle_connection()
        sys.exit(0 if ok else 1)
    if args.insert_db is not None:
        ok = prompt_and_insert_to_oracle(args.insert_db, auto_confirm=args.yes)
        sys.exit(0 if ok else 1)

    interactive_mode = not args.download and not args.merge

    logger.info("=" * 60)
    logger.info("  POEditor Language Pack Downloader")
    logger.info("=" * 60)

    try:
        config = POEditorConfig(require_project_id=not interactive_mode)
        logger.info(f"Konfigurasi dimuat: {config}")
    except ValueError as e:
        logger.critical(f"❌ Gagal memuat konfigurasi: {e}")
        sys.exit(1)

    client = POEditorClient(config)
    if not client.verify_credentials(require_project_id=not interactive_mode):
        logger.critical(
            "❌ Verifikasi kredensial gagal. Proses dihentikan.\n"
            "   Periksa nilai POEDITOR_API_TOKEN dan POEDITOR_PROJECT_ID di file .env Anda."
        )
        sys.exit(1)

    fallback_language: Optional[str] = None
    filters: Optional[list[str]] = None
    tags: Optional[list[str]] = None

    override_languages = (
        [lang.strip() for lang in args.languages.split(",") if lang.strip()]
        if args.languages is not None
        else None
    )
    override_mapping = (
        parse_language_mapping(args.lang_map)
        if args.lang_map is not None
        else None
    )

    if interactive_mode:
        if override_languages is not None:
            config.languages = override_languages
        if override_mapping is not None:
            config.language_mapping = override_mapping
        run_interactive_menu(
            config=config,
            client=client,
            fallback_language=fallback_language,
            filters=filters,
            tags=tags,
        )
        sys.exit(0)

    if args.merge:
        target_output = (
            args.output_file
            or config.merged_output_file
            or build_project_output_path(
                config.output_dir,
                project_name=client.get_project_name(),
                project_id=config.project_id,
            )
        )
        merge_export_type = (
            args.export_type
            or (config.export_type if config.export_type in {"key_value_json", "json"} else "key_value_json")
        )
        merge_mapping = (
            override_mapping
            if override_mapping is not None
            else (config.language_mapping or dict(DEFAULT_LANGUAGE_MAPPING))
        )
        try:
            merged = extract_and_merge_localizations(
                config=config,
                client=client,
                languages=override_languages,
                language_mapping=merge_mapping,
                export_type=merge_export_type,
                output_file=target_output,
                fallback_language=fallback_language,
                filters=filters,
                tags=tags,
            )
            logger.info(
                f"Selesai mengekstrak & menggabungkan {len(merged)} bahasa: {list(merged.keys())}"
            )
            sys.exit(0)
        except Exception as e:
            logger.critical(f"❌ Gagal mengekstrak & menggabungkan localization: {e}")
            sys.exit(1)

    if override_languages is not None:
        config.languages = override_languages

    results = run_download(
        config=config,
        client=client,
        fallback_language=fallback_language,
        filters=filters,
        tags=tags,
    )

    merged_target = args.output_file or config.merged_output_file
    if merged_target and config.export_type in {"key_value_json", "json"}:
        try:
            merge_local_json_files(
                input_dir=config.output_dir,
                output_file=merged_target,
                language_mapping=override_mapping if override_mapping is not None else config.language_mapping,
            )
        except Exception as e:
            logger.error(f"❌ Gagal menggabungkan file JSON lokal: {e}")
            sys.exit(1)

    print_summary(results)
    has_failures = any(v != "success" for v in results.values())
    sys.exit(1 if has_failures else 0)

"""Wrapper kompatibilitas untuk menjalankan CLI lewat `python poeditor_downloader.py`."""

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from poeditor_sync import (  # noqa: E402, F401
    FORMAT_TO_EXTENSION,
    OracleConfig,
    OracleLanguagePackRepository,
    POEditorClient,
    POEditorConfig,
    build_arg_parser,
    build_multi_project_output_path,
    build_project_output_path,
    ensure_maverick_target,
    extract_and_merge_localizations,
    extract_and_merge_projects,
    extract_localization,
    format_connection_test_result,
    format_insert_preview,
    is_maverick_name,
    main,
    merge_local_json_files,
    merge_localizations,
    merge_multi_project_localizations,
    parse_language_mapping,
    parse_localization_json,
    prepare_output_directory,
    print_summary,
    prompt_and_insert_to_oracle,
    run_download,
    run_interactive_menu,
    sanitize_filename,
    save_language_file,
    save_merged_localization,
    select_languages_prompt,
    select_local_json_file,
    select_project,
    test_oracle_connection,
    validate_language_pack_json,
)

if __name__ == "__main__":
    main()

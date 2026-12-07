"""Package POEditor Localization Manager."""

from .cli import build_arg_parser, configure_logging, main, run_interactive_menu, select_languages_prompt, select_project
from .client import POEditorClient
from .config import FORMAT_TO_EXTENSION, POEditorConfig, parse_language_mapping
from .extractor import (
    build_multi_project_output_path,
    build_project_output_path,
    extract_and_merge_localizations,
    extract_and_merge_projects,
    extract_localization,
    merge_local_json_files,
    merge_localizations,
    merge_multi_project_localizations,
    parse_localization_json,
    prepare_output_directory,
    print_summary,
    run_download,
    sanitize_filename,
    save_language_file,
    save_merged_localization,
)

__all__ = [
    "FORMAT_TO_EXTENSION",
    "POEditorClient",
    "POEditorConfig",
    "build_arg_parser",
    "build_multi_project_output_path",
    "build_project_output_path",
    "configure_logging",
    "extract_and_merge_localizations",
    "extract_and_merge_projects",
    "extract_localization",
    "main",
    "merge_local_json_files",
    "merge_localizations",
    "merge_multi_project_localizations",
    "parse_language_mapping",
    "parse_localization_json",
    "prepare_output_directory",
    "print_summary",
    "run_download",
    "run_interactive_menu",
    "sanitize_filename",
    "save_language_file",
    "save_merged_localization",
    "select_languages_prompt",
    "select_project",
]

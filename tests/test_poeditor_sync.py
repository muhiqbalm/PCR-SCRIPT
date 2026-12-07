import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import poeditor_downloader
from poeditor_sync import (
    POEditorClient,
    POEditorConfig,
    build_multi_project_output_path,
    build_project_output_path,
    extract_and_merge_localizations,
    extract_and_merge_projects,
    extract_localization,
    main,
    merge_local_json_files,
    merge_localizations,
    merge_multi_project_localizations,
    parse_language_mapping,
    parse_localization_json,
    run_interactive_menu,
    sanitize_filename,
    select_languages_prompt,
    select_project,
)
from poeditor_sync.client import format_bytes, render_progress_line


def make_test_config(
    output_dir: Path,
    require_project_id: bool = True,
    **env_overrides: str,
) -> POEditorConfig:
    env = {
        "POEDITOR_API_TOKEN": "test_token_1234567890",
        "POEDITOR_PROJECT_ID": "12345",
        "POEDITOR_EXPORT_TYPE": "key_value_json",
        "POEDITOR_OUTPUT_DIR": str(output_dir),
        "POEDITOR_LANGUAGES": "",
        "POEDITOR_MERGED_FILE": "",
        "POEDITOR_LANGUAGE_MAP": "",
    }
    env.update(env_overrides)
    with patch.dict(os.environ, env, clear=False):
        return POEditorConfig(require_project_id=require_project_id)


class TestPOEditorExtractAndMerge(unittest.TestCase):
    def test_backward_compatible_wrapper_exports(self):
        self.assertIs(poeditor_downloader.POEditorClient, POEditorClient)
        self.assertIs(poeditor_downloader.POEditorConfig, POEditorConfig)
        self.assertIs(
            poeditor_downloader.extract_and_merge_localizations,
            extract_and_merge_localizations,
        )

    def test_parse_language_mapping(self):
        self.assertEqual(parse_language_mapping(""), {})
        self.assertEqual(
            parse_language_mapping("id:id-ID, en:en-ID"),
            {"id": "id-ID", "en": "en-ID"},
        )
        with self.assertRaises(ValueError):
            parse_language_mapping("invalid_pair")
        with self.assertRaises(ValueError):
            parse_language_mapping("id:")

    def test_parse_localization_json_key_value_and_bom(self):
        raw = b'\xef\xbb\xbf{"greeting": "Halo", "nested": {"ok": "Ya"}}'
        parsed = parse_localization_json(raw)
        self.assertEqual(parsed, {"greeting": "Halo", "nested": {"ok": "Ya"}})

    def test_parse_localization_json_array_format(self):
        raw = json.dumps([
            {"term": "hello", "definition": "Halo"},
            {"term": "items", "definition": {"one": "1 item", "other": "%d item"}},
            {"term": "", "definition": "ignored"},
        ]).encode("utf-8")
        parsed = parse_localization_json(raw)
        self.assertEqual(
            parsed,
            {
                "hello": "Halo",
                "items": {"one": "1 item", "other": "%d item"},
            },
        )

    def test_parse_localization_json_empty_and_invalid(self):
        self.assertEqual(parse_localization_json(b"   "), {})
        with self.assertRaises(ValueError):
            parse_localization_json(b"{not-valid-json")
        with self.assertRaises(ValueError):
            parse_localization_json(b'"just a string"')

    def test_merge_localizations_direct_and_mapped(self):
        direct = merge_localizations(
            {
                "id-ID": {"hello": "Halo"},
                "en-ID": {"hello": "Hello"},
            }
        )
        self.assertEqual(
            direct,
            {
                "id-ID": {"hello": "Halo"},
                "en-ID": {"hello": "Hello"},
            },
        )

        mapped = merge_localizations(
            {
                "id": {"hello": "Halo"},
                "en-US": {"hello": "Hello"},
            },
            language_mapping={"id": "id-ID", "en-us": "en-ID"},
        )
        self.assertEqual(
            mapped,
            {
                "id-ID": {"hello": "Halo"},
                "en-ID": {"hello": "Hello"},
            },
        )

    def test_extract_localization_single_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_test_config(Path(tmp))
            client = POEditorClient(config)
            client.export_language = MagicMock(return_value="https://cdn.example/id-ID.json")
            client.download_file = MagicMock(
                return_value=json.dumps({"welcome": "Selamat datang"}).encode("utf-8")
            )

            data = extract_localization(client, "id-ID")
            self.assertEqual(data, {"welcome": "Selamat datang"})
            client.export_language.assert_called_once_with(
                language_code="id-ID",
                export_type="key_value_json",
                fallback_language=None,
                filters=None,
                tags=None,
            )

            with self.assertRaises(ValueError):
                extract_localization(client, "id-ID", export_type="po")

    def test_extract_and_merge_localizations_writes_expected_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            config = make_test_config(tmp_path)
            client = POEditorClient(config)

            client.get_project_languages = MagicMock(
                return_value=[
                    {"code": "id", "name": "Indonesian"},
                    {"code": "en", "name": "English"},
                ]
            )
            client.export_language = MagicMock(
                side_effect=lambda language_code, **kwargs: f"https://cdn.example/{language_code}.json"
            )
            payloads = {
                "https://cdn.example/id.json": json.dumps({"title": "Beranda"}).encode("utf-8"),
                "https://cdn.example/en.json": json.dumps({"title": "Home"}).encode("utf-8"),
            }
            client.download_file = MagicMock(side_effect=lambda url: payloads[url])

            output_file = tmp_path / "merged" / "localization.json"
            merged = extract_and_merge_localizations(
                config=config,
                client=client,
                language_mapping={"id": "id-ID", "en": "en-ID"},
                output_file=output_file,
            )

            expected = {
                "id-ID": {"title": "Beranda"},
                "en-ID": {"title": "Home"},
            }
            self.assertEqual(merged, expected)
            self.assertTrue(output_file.exists())
            self.assertEqual(json.loads(output_file.read_text(encoding="utf-8")), expected)

    def test_extract_and_merge_localizations_error_handling(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_test_config(Path(tmp))
            client = POEditorClient(config)
            client.get_project_languages = MagicMock(
                return_value=[
                    {"code": "id-ID", "name": "Indonesian"},
                    {"code": "en-ID", "name": "English"},
                ]
            )

            def fake_export(language_code, **kwargs):
                if language_code == "en-ID":
                    raise ValueError("Simulated API failure")
                return f"https://cdn.example/{language_code}.json"

            client.export_language = MagicMock(side_effect=fake_export)
            client.download_file = MagicMock(return_value=b'{"ok": "Ya"}')

            with self.assertRaises(RuntimeError):
                extract_and_merge_localizations(config=config, client=client, skip_failed=False)

            partial = extract_and_merge_localizations(config=config, client=client, skip_failed=True)
            self.assertEqual(partial, {"id-ID": {"ok": "Ya"}})

    def test_merge_local_json_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "id-ID.json").write_text('{"app": "Aplikasi"}', encoding="utf-8")
            (tmp_path / "en-ID.json").write_text('{"app": "Application"}', encoding="utf-8")
            merged_path = tmp_path / "localization.json"
            merged_path.write_text('{"stale": {}}', encoding="utf-8")

            merged = merge_local_json_files(tmp_path, output_file=merged_path)
            expected = {
                "en-ID": {"app": "Application"},
                "id-ID": {"app": "Aplikasi"},
            }
            self.assertEqual(merged, expected)
            self.assertEqual(json.loads(merged_path.read_text(encoding="utf-8")), expected)

    def test_cli_merge_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            output_file = tmp_path / "out.json"
            env = {
                "POEDITOR_API_TOKEN": "test_token_1234567890",
                "POEDITOR_PROJECT_ID": "12345",
                "POEDITOR_EXPORT_TYPE": "key_value_json",
                "POEDITOR_OUTPUT_DIR": str(tmp_path),
            }

            with (
                patch.dict(os.environ, env, clear=False),
                patch("poeditor_sync.cli.configure_logging"),
                patch.object(POEditorClient, "verify_credentials", return_value=True),
                patch.object(
                    POEditorClient,
                    "get_project_languages",
                    return_value=[{"code": "id-ID", "name": "Indonesian"}, {"code": "en-ID", "name": "English"}],
                ),
                patch.object(
                    POEditorClient,
                    "export_language",
                    side_effect=lambda language_code, **kwargs: f"https://cdn.example/{language_code}.json",
                ),
                patch.object(
                    POEditorClient,
                    "download_file",
                    side_effect=lambda url: (
                        b'{"hello": "Halo"}' if "id-ID" in url else b'{"hello": "Hello"}'
                    ),
                ),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    main(["--merge", "--output-file", str(output_file)])
                self.assertEqual(ctx.exception.code, 0)

            self.assertEqual(
                json.loads(output_file.read_text(encoding="utf-8")),
                {
                    "id-ID": {"hello": "Halo"},
                    "en-ID": {"hello": "Hello"},
                },
            )


class TestPOEditorInteractiveMenu(unittest.TestCase):
    def test_config_allows_missing_project_id_in_interactive_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "POEDITOR_API_TOKEN": "test_token_1234567890",
                "POEDITOR_PROJECT_ID": "",
                "POEDITOR_OUTPUT_DIR": tmp,
            }
            with patch.dict(os.environ, env, clear=False):
                with self.assertRaises(ValueError):
                    POEditorConfig(require_project_id=True)

                cfg = POEditorConfig(require_project_id=False)
                self.assertEqual(cfg.project_id, "")

                client = POEditorClient(cfg)
                client.get_projects = MagicMock(return_value=[{"id": 7717, "name": "PCR App"}])
                self.assertTrue(client.verify_credentials(require_project_id=False))

    def test_select_project_and_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_test_config(Path(tmp), POEDITOR_PROJECT_ID="202")
            client = POEditorClient(cfg)
            client.get_projects = MagicMock(
                return_value=[
                    {"id": 101, "name": "Project Alpha"},
                    {"id": 202, "name": "Project Beta"},
                ]
            )

            inputs = iter(["99", "1"])
            outputs: list[str] = []
            chosen = select_project(client, cfg, input_func=lambda _: next(inputs), print_func=outputs.append)
            self.assertEqual(chosen, {"id": 101, "name": "Project Alpha"})
            self.assertTrue(any("Pilihan tidak valid" in line for line in outputs))

            chosen_default = select_project(
                client, cfg, input_func=lambda _: "", print_func=lambda _: None
            )
            self.assertEqual(chosen_default, {"id": 202, "name": "Project Beta"})

            cancelled = select_project(
                client, cfg, input_func=lambda _: "0", print_func=lambda _: None
            )
            self.assertIsNone(cancelled)

    def test_select_languages_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_test_config(Path(tmp))
            client = POEditorClient(cfg)
            client.get_project_languages = MagicMock(
                return_value=[
                    {"code": "id-ID", "name": "Indonesian", "percentage": 100.0},
                    {"code": "en-ID", "name": "English", "percentage": 95.0},
                ]
            )

            all_selected = select_languages_prompt(
                client, input_func=lambda _: "", print_func=lambda _: None
            )
            self.assertEqual(all_selected, ["id-ID", "en-ID"])

            by_number = select_languages_prompt(
                client, input_func=lambda _: "2", print_func=lambda _: None
            )
            self.assertEqual(by_number, ["en-ID"])

            by_code = select_languages_prompt(
                client, input_func=lambda _: "id-ID", print_func=lambda _: None
            )
            self.assertEqual(by_code, ["id-ID"])

    def test_menu_option_1_extract_and_merge_with_project_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = make_test_config(tmp_path, require_project_id=False, POEDITOR_PROJECT_ID="")
            client = POEditorClient(cfg)
            client.get_projects = MagicMock(return_value=[{"id": 555, "name": "PCR Project"}])
            client.get_project_languages = MagicMock(
                return_value=[
                    {"code": "id", "name": "Indonesian", "percentage": 100.0},
                    {"code": "en", "name": "English", "percentage": 100.0},
                ]
            )
            client.export_language = MagicMock(
                side_effect=lambda language_code, **kwargs: f"https://cdn.example/{language_code}.json"
            )
            client.download_file = MagicMock(
                side_effect=lambda url: (
                    b'{"ok": "Ya"}' if "/id.json" in url else b'{"ok": "Yes"}'
                )
            )

            merged_out = tmp_path / "combined.json"
            # Tekan Enter pada pemetaan bahasa -> otomatis pakai default id:id-ID,en:en-ID
            answers = iter(["1", "1", "", "", str(merged_out), "4"])
            prompts_seen: list[str] = []

            def fake_input(prompt_text: str) -> str:
                prompts_seen.append(prompt_text)
                return next(answers)

            run_interactive_menu(
                config=cfg,
                client=client,
                input_func=fake_input,
                print_func=lambda _: None,
            )

            self.assertEqual(cfg.project_id, "555")
            self.assertTrue(any("id:id-ID,en:en-ID" in p for p in prompts_seen))
            self.assertEqual(
                json.loads(merged_out.read_text(encoding="utf-8")),
                {
                    "id-ID": {"ok": "Ya"},
                    "en-ID": {"ok": "Yes"},
                },
            )

            # Ketik 'none' -> tanpa pemetaan (pakai kode asli id & en)
            plain_out = tmp_path / "plain.json"
            answers_none = iter(["1", "1", "", "none", str(plain_out), "4"])
            run_interactive_menu(
                config=cfg,
                client=client,
                input_func=lambda _: next(answers_none),
                print_func=lambda _: None,
            )
            self.assertEqual(
                json.loads(plain_out.read_text(encoding="utf-8")),
                {
                    "id": {"ok": "Ya"},
                    "en": {"ok": "Yes"},
                },
            )

            # Tekan Enter pada file output -> otomatis pakai nama project: PCR_Project.json
            answers_default_name = iter(["1", "1", "", "", "", "4"])
            run_interactive_menu(
                config=cfg,
                client=client,
                input_func=lambda _: next(answers_default_name),
                print_func=lambda _: None,
            )
            project_named_file = tmp_path / "PCR_Project.json"
            self.assertTrue(project_named_file.exists())
            self.assertEqual(
                json.loads(project_named_file.read_text(encoding="utf-8")),
                {
                    "id-ID": {"ok": "Ya"},
                    "en-ID": {"ok": "Yes"},
                },
            )

    def test_sanitize_filename_and_project_output_path(self):
        self.assertEqual(sanitize_filename("PCR / Mobile: App*"), "PCR_Mobile_App")
        self.assertEqual(sanitize_filename("   ???   ", fallback="project_1"), "project_1")
        out = build_project_output_path(Path("language_packs"), project_name="wondr App", project_id="7717")
        self.assertEqual(out, Path("language_packs/wondr_App.json"))

    def test_download_file_streams_with_progress_bar(self):
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(2048), "2.00 KB")
        self.assertIn("50.0%", render_progress_line(50, 100, width=10, unicode_blocks=True))
        self.assertIn("100.0%", render_progress_line(150, 100, width=10, unicode_blocks=False))
        self.assertIn("Mengunduh...", render_progress_line(1024, None, step=1))

        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_test_config(Path(tmp))
            stream = io.StringIO()
            client = POEditorClient(cfg, show_progress=True, progress_stream=stream)

            mock_response = MagicMock()
            mock_response.headers = {"Content-Length": "10"}
            mock_response.iter_content.return_value = [b"12345", b"67890"]
            client.session.get = MagicMock(return_value=mock_response)

            seen_progress: list[tuple[int, int | None]] = []
            content = client.download_file(
                "https://cdn.example/id-ID.json",
                progress_callback=lambda done, total: seen_progress.append((done, total)),
            )
            self.assertEqual(content, b"1234567890")
            self.assertEqual(seen_progress, [(5, 10), (10, 10)])
            self.assertIn("50.0%", stream.getvalue())
            self.assertIn("100.0%", stream.getvalue())

    def test_cli_merge_uses_project_name_when_output_not_specified(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {
                "POEDITOR_API_TOKEN": "test_token_1234567890",
                "POEDITOR_PROJECT_ID": "12345",
                "POEDITOR_EXPORT_TYPE": "key_value_json",
                "POEDITOR_OUTPUT_DIR": str(tmp_path),
                "POEDITOR_MERGED_FILE": "",
            }

            with (
                patch.dict(os.environ, env, clear=False),
                patch("poeditor_sync.cli.configure_logging"),
                patch.object(
                    POEditorClient,
                    "get_projects",
                    return_value=[{"id": 12345, "name": "My Awesome Project"}],
                ),
                patch.object(
                    POEditorClient,
                    "get_project_languages",
                    return_value=[{"code": "id-ID", "name": "Indonesian"}, {"code": "en-us", "name": "English"}],
                ),
                patch.object(
                    POEditorClient,
                    "export_language",
                    side_effect=lambda language_code, **kwargs: f"https://cdn.example/{language_code}.json",
                ),
                patch.object(
                    POEditorClient,
                    "download_file",
                    side_effect=lambda url: (
                        b'{"hello": "Halo"}' if "id-ID" in url else b'{"hello": "Hello"}'
                    ),
                ),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    main(["--merge"])
                self.assertEqual(ctx.exception.code, 0)

            expected_path = tmp_path / "My_Awesome_Project.json"
            self.assertTrue(expected_path.exists())
            self.assertEqual(
                json.loads(expected_path.read_text(encoding="utf-8")),
                {
                    "id-ID": {"hello": "Halo"},
                    "en-ID": {"hello": "Hello"},
                },
            )

    def test_menu_option_2_extract_and_merge_two_projects(self):
        self.assertEqual(
            build_multi_project_output_path(Path("language_packs"), ["Maverick R5", "Core App"]),
            Path("language_packs/Maverick_R5_Core_App.json"),
        )
        merged_dicts = merge_multi_project_localizations([
            {"id-ID": {"a": "1", "nested": {"x": "1"}}, "en-ID": {"a": "one"}},
            {"id-ID": {"b": "2", "nested": {"y": "2"}}, "en-ID": {"b": "two"}},
        ])
        self.assertEqual(
            merged_dicts,
            {
                "id-ID": {"a": "1", "b": "2", "nested": {"x": "1", "y": "2"}},
                "en-ID": {"a": "one", "b": "two"},
            },
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = make_test_config(tmp_path, require_project_id=False, POEDITOR_PROJECT_ID="")
            client = POEditorClient(cfg)
            client.get_projects = MagicMock(
                return_value=[
                    {"id": 101, "name": "Maverick R5"},
                    {"id": 202, "name": "Core App"},
                ]
            )

            def fake_languages():
                if cfg.project_id == "101":
                    return [
                        {"code": "id-ID", "name": "Indonesian", "percentage": 100.0},
                        {"code": "en-us", "name": "English", "percentage": 100.0},
                    ]
                return [
                    {"code": "id", "name": "Indonesian", "percentage": 100.0},
                    {"code": "en", "name": "English", "percentage": 100.0},
                ]

            client.get_project_languages = MagicMock(side_effect=fake_languages)
            client.export_language = MagicMock(
                side_effect=lambda language_code, **kwargs: (
                    f"https://cdn.example/{cfg.project_id}/{language_code}.json"
                )
            )
            payloads = {
                "https://cdn.example/101/id-ID.json": b'{"p1": "Satu"}',
                "https://cdn.example/101/en-us.json": b'{"p1": "One"}',
                "https://cdn.example/202/id.json": b'{"p2": "Dua"}',
                "https://cdn.example/202/en.json": b'{"p2": "Two"}',
            }
            client.download_file = MagicMock(side_effect=lambda url: payloads[url])

            # Menu 2 -> pilih project 1 -> Enter semua bahasa -> pilih project 1 (ditolak, pilih 2)
            # -> Enter semua bahasa -> Enter default mapping -> Enter default filename -> Menu 4 keluar
            answers = iter(["2", "1", "", "1", "2", "", "", "", "4"])
            outputs: list[str] = []
            run_interactive_menu(
                config=cfg,
                client=client,
                input_func=lambda _: next(answers),
                print_func=outputs.append,
            )

            self.assertTrue(any("tidak boleh sama" in line for line in outputs))
            combined_path = tmp_path / "Maverick_R5_Core_App.json"
            self.assertTrue(combined_path.exists())
            self.assertEqual(
                json.loads(combined_path.read_text(encoding="utf-8")),
                {
                    "id-ID": {"p1": "Satu", "p2": "Dua"},
                    "en-ID": {"p1": "One", "p2": "Two"},
                },
            )

    def test_menu_option_3_list_project_languages_and_option_4_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_test_config(Path(tmp), require_project_id=False, POEDITOR_PROJECT_ID="")
            client = POEditorClient(cfg)
            client.get_projects = MagicMock(return_value=[{"id": 777, "name": "Demo App"}])
            client.get_project_languages = MagicMock(
                return_value=[
                    {"code": "id-ID", "name": "Indonesian", "percentage": 100.0},
                    {"code": "en-ID", "name": "English", "percentage": 80.0},
                ]
            )

            outputs: list[str] = []
            answers = iter(["9", "3", "1", "4"])
            run_interactive_menu(
                config=cfg,
                client=client,
                input_func=lambda _: next(answers),
                print_func=outputs.append,
            )

            self.assertEqual(cfg.project_id, "777")
            self.assertTrue(any("angka 1 sampai 4" in line for line in outputs))
            self.assertTrue(any("[id-ID] Indonesian — 100.0%" in line for line in outputs))
            self.assertTrue(any("Terima kasih" in line for line in outputs))

    def test_main_launches_interactive_menu_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "POEDITOR_API_TOKEN": "test_token_1234567890",
                "POEDITOR_PROJECT_ID": "",
                "POEDITOR_OUTPUT_DIR": tmp,
            }
            with (
                patch.dict(os.environ, env, clear=False),
                patch("poeditor_sync.cli.configure_logging"),
                patch.object(POEditorClient, "get_projects", return_value=[{"id": 1, "name": "Demo"}]),
                patch("poeditor_sync.cli.run_interactive_menu") as mock_menu,
            ):
                with self.assertRaises(SystemExit) as ctx:
                    main([])
                self.assertEqual(ctx.exception.code, 0)
                mock_menu.assert_called_once()


if __name__ == "__main__":
    unittest.main()

"""Tests for compressvid.cli: flags, localized help, exit codes, and dispatch."""

import io
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

# Keep direct script execution (`python3 tests/test_cli.py`) working without PYTHONPATH=src.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from compressvid import cli
from compressvid.runner import RunConfig, RunCounts, RunResult
from compressvid.updater import UpdateCheckResult

ALL_FLAGS = (
    "--crf",
    "--preset",
    "--max-height",
    "--gpu-cq-offset",
    "--use-gpu",
    "--recurse",
    "--move-original",
    "--delete-original",
    "--max-size-ratio",
    "--min-savings-percent",
    "--dry-run",
    "--quiet",
    "--verbose",
    "--lang",
    "--version",
    "--check-update",
    "--update",
    "--no-update-check",
    "--help",
)

LOCALE_ENVIRONMENT_KEYS = ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG")


class TTYBuffer(io.StringIO):
    """StringIO that reports itself as an interactive terminal."""

    def isatty(self):
        return True


def run_cli(argv, *, tty=False):
    stdout = TTYBuffer() if tty else io.StringIO()
    stderr = io.StringIO()
    code = cli.main(list(argv), stdout=stdout, stderr=stderr)
    return code, stdout.getvalue(), stderr.getvalue()


def clean_environ(**overrides):
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in LOCALE_ENVIRONMENT_KEYS and not key.startswith("COMPRESSVID_")
    }
    environment.update(overrides)
    return environment


class CleanEnvironmentTestCase(unittest.TestCase):
    """Base case that pins locale and COMPRESSVID_* variables for determinism."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, clean_environ(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)


class HelpTests(CleanEnvironmentTestCase):
    def test_help_english_documents_all_flags(self):
        code, out, err = run_cli(["--lang", "en", "--help"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        for flag in ALL_FLAGS:
            self.assertIn(flag, out, f"missing flag in English manual: {flag}")
        self.assertIn("USAGE", out)
        self.assertIn("EXIT CODES", out)
        self.assertIn("SIZE", out)
        self.assertIn("AUDIO", out)
        self.assertIn("faststart", out)
        self.assertIn("128 kbps", out)

    def test_help_portuguese_documents_all_flags(self):
        code, out, err = run_cli(["--lang", "pt", "--help"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        for flag in ALL_FLAGS:
            self.assertIn(flag, out, f"missing flag in Portuguese manual: {flag}")
        self.assertIn("USO", out)
        self.assertIn("TAMANHO", out)
        self.assertIn("RESUMO", out)
        self.assertIn("CODIGOS DE SAIDA", out)
        self.assertIn("faststart", out)
        self.assertNotIn("USAGE", out)
        self.assertNotIn("EXIT CODES", out)

    def test_help_documents_exit_codes_and_policy(self):
        for language, exit_section in (("en", "EXIT CODES"), ("pt", "CODIGOS DE SAIDA")):
            code, out, err = run_cli(["--lang", language, "--help"])
            self.assertEqual(code, 0)
            for exit_code in ("0", "1", "2", "130", "143"):
                self.assertIn(exit_code, out, f"missing exit code {exit_code} ({language})")
            self.assertIn(exit_section, out)
            self.assertIn("ffmpeg", out)
            self.assertIn("ffprobe", out)
            self.assertIn("160 kbps", out)

    def test_short_help_flag_matches_long(self):
        code_short, out_short, _ = run_cli(["-h"])
        code_long, out_long, _ = run_cli(["--help"])
        self.assertEqual(code_short, 0)
        self.assertEqual(code_long, 0)
        self.assertEqual(out_short, out_long)
        self.assertIn("USAGE", out_short)

    def test_explicit_lang_wins_over_environment(self):
        with mock.patch.dict(os.environ, {"COMPRESSVID_LANG": "en"}, clear=False):
            code, out, err = run_cli(["--lang", "pt", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("USO", out)
        self.assertNotIn("USAGE", out)

    def test_help_follows_environment_language(self):
        with mock.patch.dict(os.environ, {"COMPRESSVID_LANG": "pt"}, clear=False):
            code, out, err = run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("USO", out)
        self.assertNotIn("USAGE", out)

    @mock.patch("compressvid.cli.run_batch")
    def test_help_does_not_process_files(self, mock_run):
        code, out, err = run_cli(["--lang", "en", "--help"])
        self.assertEqual(code, 0)
        mock_run.assert_not_called()


class UsageErrorTests(CleanEnvironmentTestCase):
    INVALID_BOUND_CASES = [
        (["--max-height", "1"], "--max-height"),
        (["--max-height", "0"], "--max-height"),
        (["--max-height", "-4"], "--max-height"),
        (["--max-height", "abc"], "--max-height"),
        (["--max-size-ratio", "11"], "--max-size-ratio"),
        (["--max-size-ratio", "0.5"], "--max-size-ratio"),
        (["--max-size-ratio", "abc"], "--max-size-ratio"),
        (["--max-size-ratio", "nan"], "--max-size-ratio"),
        (["--min-savings-percent", "101"], "--min-savings-percent"),
        (["--min-savings-percent", "-1"], "--min-savings-percent"),
        (["--min-savings-percent", "abc"], "--min-savings-percent"),
        (["--min-savings-percent", "inf"], "--min-savings-percent"),
    ]

    def test_invalid_flag_exits_one(self):
        code, out, err = run_cli(["--lang", "en", "--bogus"])
        self.assertEqual(code, 1)
        self.assertNotEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("usage:", err)

    def test_invalid_bounds_exit_one(self):
        for argv, flag in self.INVALID_BOUND_CASES:
            with self.subTest(argv=argv):
                code, out, err = run_cli(["--lang", "en"] + argv)
                self.assertEqual(code, 1, f"{argv} must exit 1")
                self.assertNotEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("usage:", err)
                self.assertIn(flag, err)

    def test_missing_option_value_exits_one(self):
        for argv in (["--crf"], ["--preset"], ["--max-height"], ["--lang"]):
            with self.subTest(argv=argv):
                code, out, err = run_cli(["--lang", "en"] + argv)
                self.assertEqual(code, 1)

    def test_move_original_and_delete_original_are_exclusive(self):
        for argv in (
            ["--move-original", "--delete-original"],
            ["--delete-original", "--move-original"],
        ):
            with self.subTest(argv=argv):
                code, out, err = run_cli(["--lang", "en"] + argv)
                self.assertEqual(code, 1)
                self.assertNotEqual(code, 2)
                self.assertIn("--move-original", err)
                self.assertIn("--delete-original", err)
                self.assertIn("mutually exclusive", err)

    def test_quiet_and_verbose_are_exclusive(self):
        code, out, err = run_cli(["--lang", "en", "--quiet", "--verbose"])
        self.assertEqual(code, 1)
        self.assertIn("--quiet", err)
        self.assertIn("--verbose", err)
        self.assertIn("mutually exclusive", err)

    def test_exclusive_flag_errors_are_localized(self):
        code, out, err = run_cli(["--lang", "pt", "--move-original", "--delete-original"])
        self.assertEqual(code, 1)
        self.assertIn("mutuamente exclusivos", err)
        code, out, err = run_cli(["--lang", "pt", "--quiet", "--verbose"])
        self.assertEqual(code, 1)
        self.assertIn("mutuamente exclusivos", err)

    def test_invalid_language_exits_one(self):
        code, out, err = run_cli(["--lang", "xx"])
        self.assertEqual(code, 1)
        self.assertIn("error", err)

    def test_invalid_language_before_help_exits_one(self):
        code, out, err = run_cli(["--lang", "xx", "--help"])
        self.assertEqual(code, 1)
        self.assertNotIn("USAGE", out)

    @mock.patch("compressvid.cli.run_batch")
    def test_usage_errors_never_reach_run_batch(self, mock_run):
        for argv in (["--bogus"], ["--max-height", "1"], ["--move-original", "--delete-original"]):
            with self.subTest(argv=argv):
                run_cli(["--lang", "en"] + argv)
        mock_run.assert_not_called()

    @mock.patch("compressvid.cli.run_batch")
    def test_missing_directory_exits_one(self, mock_run):
        missing = Path(tempfile.gettempdir()) / "compressvid-missing-directory-95413287"
        self.assertFalse(missing.exists())
        code, out, err = run_cli(["--lang", "en", str(missing)])
        self.assertEqual(code, 1)
        self.assertIn(str(missing), err)
        mock_run.assert_not_called()

    def test_file_target_exits_one(self):
        handle = tempfile.NamedTemporaryFile(suffix=".mp4")
        self.addCleanup(handle.close)
        code, out, err = run_cli(["--lang", "en", handle.name])
        self.assertEqual(code, 1)
        self.assertIn(handle.name, err)


class VersionTests(CleanEnvironmentTestCase):
    @mock.patch("compressvid.cli.updater.format_version_output")
    @mock.patch("compressvid.cli.run_batch")
    def test_version_prints_and_returns_zero(self, mock_run, mock_format):
        mock_format.return_value = ["compressvid 1.2.3", "Install method: pip"]
        code, out, err = run_cli(["--lang", "en", "--version"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        mock_format.assert_called_once_with(cli.__version__, lang="en")
        self.assertIn("compressvid 1.2.3", out)
        self.assertIn("Install method: pip", out)
        mock_run.assert_not_called()

    @mock.patch("compressvid.cli.updater.format_version_output")
    @mock.patch("compressvid.cli.run_batch")
    def test_version_localized(self, mock_run, mock_format):
        mock_format.return_value = ["compressvid 1.2.3", "Metodo de instalacao: pip"]
        code, out, err = run_cli(["--lang", "pt", "--version"])
        self.assertEqual(code, 0)
        mock_format.assert_called_once_with(cli.__version__, lang="pt")


class CheckUpdateTests(CleanEnvironmentTestCase):
    @mock.patch("compressvid.cli.updater.find_path_executables")
    @mock.patch("compressvid.cli.updater.format_check_update_output")
    @mock.patch("compressvid.cli.updater.check_for_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_check_update_dispatch(
        self, mock_run, mock_check, mock_format, mock_find
    ):
        check_result = UpdateCheckResult(
            current_version=cli.__version__, repo="acme/fork"
        )
        mock_check.return_value = check_result
        mock_format.return_value = [f"compressvid {cli.__version__} is up to date."]
        mock_find.return_value = [Path("/usr/local/bin/compressvid")]
        code, out, err = run_cli(["--lang", "en", "--check-update"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        mock_check.assert_called_once_with(cli.__version__, use_cache=False)
        mock_format.assert_called_once_with(check_result, lang="en")
        self.assertIn("is up to date", out)
        self.assertNotIn("multiple", out)
        mock_run.assert_not_called()

    @mock.patch("compressvid.cli.updater.find_path_executables")
    @mock.patch("compressvid.cli.updater.format_check_update_output")
    @mock.patch("compressvid.cli.updater.check_for_update")
    def test_check_update_reports_duplicate_path(self, mock_check, mock_format, mock_find):
        mock_check.return_value = UpdateCheckResult(
            current_version=cli.__version__, repo="acme/fork"
        )
        mock_format.return_value = ["up to date line"]
        mock_find.return_value = [
            Path("/usr/local/bin/compressvid"),
            Path("/home/user/.local/bin/compressvid"),
        ]
        code, out, err = run_cli(["--lang", "en", "--check-update"])
        self.assertEqual(code, 0)
        self.assertIn("multiple compressvid executables", out)
        self.assertIn("active", out)
        self.assertIn("redundant", out)

    @mock.patch("compressvid.cli.updater.check_for_update")
    def test_check_update_reports_newer_version(self, mock_check):
        mock_check.return_value = UpdateCheckResult(
            current_version=cli.__version__,
            repo="acme/fork",
            latest_version="9.9.9",
            available=True,
        )
        code, out, err = run_cli(["--lang", "en", "--check-update"])
        self.assertEqual(code, 0)
        self.assertIn("New version available: 9.9.9", out)
        self.assertIn("compressvid --update", out)


class UpdateTests(CleanEnvironmentTestCase):
    @mock.patch("compressvid.cli.updater.run_self_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_update_dispatch_success(self, mock_run, mock_self_update):
        mock_self_update.return_value = (0, ["compressvid updated successfully."])
        code, out, err = run_cli(["--lang", "en", "--update"])
        self.assertEqual(code, 0)
        mock_self_update.assert_called_once_with(lang="en")
        self.assertIn("compressvid updated successfully.", out)
        mock_run.assert_not_called()

    @mock.patch("compressvid.cli.updater.run_self_update")
    def test_update_dispatch_propagates_exit_code(self, mock_self_update):
        mock_self_update.return_value = (3, ["Update failed with exit code 3."])
        code, out, err = run_cli(["--lang", "pt", "--update"])
        self.assertEqual(code, 3)
        mock_self_update.assert_called_once_with(lang="pt")
        self.assertIn("Update failed with exit code 3.", out)

    @mock.patch("compressvid.cli.updater.run_self_update")
    def test_update_localized(self, mock_self_update):
        mock_self_update.return_value = (0, ["compressvid atualizado com sucesso."])
        code, out, err = run_cli(["--lang", "pt", "--update"])
        self.assertEqual(code, 0)
        self.assertIn("compressvid atualizado com sucesso.", out)


class RunDispatchTests(CleanEnvironmentTestCase):
    @mock.patch("compressvid.cli.run_batch")
    def test_run_batch_receives_default_config(self, mock_run):
        mock_run.return_value = RunResult(RunCounts(), 0)
        code, out, err = run_cli(["--lang", "en"])
        self.assertEqual(code, 0)
        mock_run.assert_called_once()
        config = mock_run.call_args.args[0]
        self.assertIsInstance(config, RunConfig)
        self.assertEqual(config.target_dir, Path.cwd())
        self.assertEqual(config.crf, 23)
        self.assertEqual(config.preset, "slow")
        self.assertEqual(config.max_height, 720)
        self.assertEqual(config.gpu_cq_offset, 5)
        self.assertFalse(config.use_gpu)
        self.assertFalse(config.recurse)
        self.assertFalse(config.move_original)
        self.assertFalse(config.delete_original)
        self.assertEqual(config.max_size_ratio, Decimal("1.10"))
        self.assertEqual(config.min_savings_percent, Decimal("5"))
        self.assertFalse(config.dry_run)
        self.assertFalse(config.quiet)
        self.assertFalse(config.verbose)
        self.assertEqual(config.lang, "en")

    @mock.patch("compressvid.cli.run_batch")
    def test_run_batch_receives_explicit_options(self, mock_run):
        mock_run.return_value = RunResult(RunCounts(), 0)
        code, out, err = run_cli([
            "--crf", "20",
            "--preset", "fast",
            "--max-height", "1080",
            "--gpu-cq-offset", "3",
            "--use-gpu",
            "--recurse",
            "--move-original",
            "--max-size-ratio", "2.5",
            "--min-savings-percent", "12.5",
            "--lang", "pt",
        ])
        self.assertEqual(code, 0)
        config = mock_run.call_args.args[0]
        self.assertEqual(config.crf, 20)
        self.assertEqual(config.preset, "fast")
        self.assertEqual(config.max_height, 1080)
        self.assertEqual(config.gpu_cq_offset, 3)
        self.assertTrue(config.use_gpu)
        self.assertTrue(config.recurse)
        self.assertTrue(config.move_original)
        self.assertFalse(config.delete_original)
        self.assertEqual(config.max_size_ratio, Decimal("2.5"))
        self.assertEqual(config.min_savings_percent, Decimal("12.5"))
        self.assertEqual(config.lang, "pt")

    @mock.patch("compressvid.cli.run_batch")
    def test_run_batch_accepts_bound_edges(self, mock_run):
        mock_run.return_value = RunResult(RunCounts(), 0)
        code, out, err = run_cli([
            "--lang", "en",
            "--max-height", "2",
            "--max-size-ratio", "1",
            "--max-size-ratio", "10",
            "--min-savings-percent", "0",
            "--min-savings-percent", "100",
        ])
        self.assertEqual(code, 0)
        config = mock_run.call_args.args[0]
        self.assertEqual(config.max_height, 2)
        self.assertEqual(config.max_size_ratio, Decimal("10"))
        self.assertEqual(config.min_savings_percent, Decimal("100"))

    @mock.patch("compressvid.cli.run_batch")
    def test_run_batch_receives_positional_directory(self, mock_run):
        mock_run.return_value = RunResult(RunCounts(), 0)
        with tempfile.TemporaryDirectory() as directory:
            code, out, err = run_cli(["--lang", "en", directory])
        self.assertEqual(code, 0)
        config = mock_run.call_args.args[0]
        self.assertEqual(config.target_dir, Path(directory))

    @mock.patch("compressvid.cli.run_batch")
    def test_run_batch_receives_streams(self, mock_run):
        mock_run.return_value = RunResult(RunCounts(), 0)
        run_cli(["--lang", "en"])
        self.assertIn("stdout", mock_run.call_args.kwargs)
        self.assertIn("stderr", mock_run.call_args.kwargs)

    @mock.patch("compressvid.cli.run_batch")
    def test_exit_code_propagation(self, mock_run):
        for exit_code in (0, 1, 2, 130):
            with self.subTest(exit_code=exit_code):
                mock_run.return_value = RunResult(RunCounts(), exit_code)
                code, out, err = run_cli(["--lang", "en"])
                self.assertEqual(code, exit_code)

    @mock.patch("compressvid.cli.run_batch")
    def test_quiet_and_dry_run_flags_reach_config(self, mock_run):
        mock_run.return_value = RunResult(RunCounts(), 0)
        run_cli(["--lang", "en", "--quiet"])
        self.assertTrue(mock_run.call_args.args[0].quiet)
        run_cli(["--lang", "en", "--dry-run"])
        self.assertTrue(mock_run.call_args.args[0].dry_run)


class LanguageResolutionTests(CleanEnvironmentTestCase):
    @mock.patch("compressvid.cli.run_batch")
    def test_portuguese_locale_selected_automatically(self, mock_run):
        mock_run.return_value = RunResult(RunCounts(), 0)
        environ = {"LANG": "pt_BR.UTF-8", "PATH": os.environ.get("PATH", "")}
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.dict(os.environ, environ, clear=True):
            code, out, err = run_cli([])
        self.assertEqual(code, 0)
        self.assertEqual(mock_run.call_args.args[0].lang, "pt")

    @mock.patch("compressvid.cli.run_batch")
    def test_english_locale_selected_automatically(self, mock_run):
        mock_run.return_value = RunResult(RunCounts(), 0)
        environ = {"LANG": "en_US.UTF-8", "PATH": os.environ.get("PATH", "")}
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.dict(os.environ, environ, clear=True):
            code, out, err = run_cli([])
        self.assertEqual(code, 0)
        self.assertEqual(mock_run.call_args.args[0].lang, "en")

    @mock.patch("compressvid.cli.run_batch")
    def test_compressvid_lang_environment_override(self, mock_run):
        mock_run.return_value = RunResult(RunCounts(), 0)
        environ = {
            "LANG": "en_US.UTF-8",
            "COMPRESSVID_LANG": "pt",
            "PATH": os.environ.get("PATH", ""),
        }
        with mock.patch.dict(os.environ, environ, clear=True):
            code, out, err = run_cli([])
        self.assertEqual(code, 0)
        self.assertEqual(mock_run.call_args.args[0].lang, "pt")


class PostRunUpdateNoticeTests(CleanEnvironmentTestCase):
    def available_result(self):
        return UpdateCheckResult(
            current_version=cli.__version__,
            repo="acme/fork",
            latest_version="9.9.9",
            available=True,
        )

    @mock.patch("compressvid.cli.updater.check_for_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_notice_shown_on_tty_when_update_available(self, mock_run, mock_check):
        mock_run.return_value = RunResult(RunCounts(), 0)
        mock_check.return_value = self.available_result()
        code, out, err = run_cli(["--lang", "en"], tty=True)
        self.assertEqual(code, 0)
        mock_check.assert_called_once_with(cli.__version__, use_cache=True)
        self.assertIn("New version available: 9.9.9", out)
        self.assertIn("compressvid --update", out)

    @mock.patch("compressvid.cli.updater.check_for_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_notice_silent_when_up_to_date(self, mock_run, mock_check):
        mock_run.return_value = RunResult(RunCounts(), 0)
        mock_check.return_value = UpdateCheckResult(
            current_version=cli.__version__, repo="acme/fork"
        )
        code, out, err = run_cli(["--lang", "en"], tty=True)
        self.assertEqual(code, 0)
        self.assertNotIn("New version", out)

    @mock.patch("compressvid.cli.updater.check_for_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_notice_suppressed_without_tty(self, mock_run, mock_check):
        mock_run.return_value = RunResult(RunCounts(), 0)
        mock_check.return_value = self.available_result()
        code, out, err = run_cli(["--lang", "en"], tty=False)
        self.assertEqual(code, 0)
        mock_check.assert_not_called()
        self.assertNotIn("New version", out)

    @mock.patch("compressvid.cli.updater.check_for_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_notice_suppressed_by_flags(self, mock_run, mock_check):
        mock_run.return_value = RunResult(RunCounts(), 0)
        for flag in ("--quiet", "--dry-run", "--no-update-check"):
            with self.subTest(flag=flag):
                mock_check.reset_mock()
                code, out, err = run_cli(["--lang", "en", flag], tty=True)
                self.assertEqual(code, 0)
                mock_check.assert_not_called()
                self.assertNotIn("New version", out)

    @mock.patch("compressvid.cli.updater.check_for_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_notice_suppressed_by_environment_variable(self, mock_run, mock_check):
        mock_run.return_value = RunResult(RunCounts(), 0)
        mock_check.return_value = self.available_result()
        with mock.patch.dict(
            os.environ, {"COMPRESSVID_NO_UPDATE_CHECK": "1"}, clear=False
        ):
            code, out, err = run_cli(["--lang", "en"], tty=True)
        self.assertEqual(code, 0)
        mock_check.assert_not_called()
        self.assertNotIn("New version", out)

    @mock.patch("compressvid.cli.updater.check_for_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_notice_suppressed_when_interrupted(self, mock_run, mock_check):
        mock_run.return_value = RunResult(RunCounts(), 130, interrupted_signal=2)
        mock_check.return_value = self.available_result()
        code, out, err = run_cli(["--lang", "en"], tty=True)
        self.assertEqual(code, 130)
        mock_check.assert_not_called()
        self.assertNotIn("New version", out)

    @mock.patch("compressvid.cli.updater.check_for_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_notice_failure_never_changes_exit_code(self, mock_run, mock_check):
        mock_run.return_value = RunResult(RunCounts(), 0)
        mock_check.side_effect = RuntimeError("update machinery exploded")
        code, out, err = run_cli(["--lang", "en"], tty=True)
        self.assertEqual(code, 0)

    @mock.patch("compressvid.cli.updater.check_for_update")
    @mock.patch("compressvid.cli.run_batch")
    def test_notice_does_not_override_failure_exit_code(self, mock_run, mock_check):
        mock_run.return_value = RunResult(RunCounts(), 2)
        mock_check.return_value = self.available_result()
        code, out, err = run_cli(["--lang", "en"], tty=True)
        self.assertEqual(code, 2)
        self.assertIn("New version available: 9.9.9", out)


if __name__ == "__main__":
    unittest.main()

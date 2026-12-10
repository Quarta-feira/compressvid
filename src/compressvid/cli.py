"""Command-line interface: POSIX flags, localized manual, semantic exit codes.

``--lang`` is pre-scanned before the parser is built so ``compressvid --lang pt
--help`` renders the full manual in Portuguese. Usage errors surface as exit
code ``1`` (argparse's default ``2`` stays reserved for per-file processing
failures), ``--version`` / ``--check-update`` / ``--update`` dispatch to
:mod:`compressvid.updater`, and normal runs hand a ``RunConfig`` to
:func:`compressvid.runner.run_batch`, followed by a cached post-run update
notice on interactive terminals.
"""

import argparse
import os
import sys
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TextIO

from . import __version__, updater
from .help_text import MANUAL_EN, MANUAL_PT
from .i18n import normalize_language, resolve_language, translate
from .runner import RunConfig, RunResult, run_batch

EXIT_SUCCESS = 0
EXIT_USAGE = 1

_PROGRAM = "compressvid"

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "manual": MANUAL_EN,
        "error_not_integer": "{value} is not an integer.",
        "error_not_decimal": "{value} is not a decimal number.",
        "error_max_height": "--max-height must be an integer of 2 or greater.",
        "error_max_size_ratio": "--max-size-ratio must be between 1 and 10.",
        "error_min_savings_percent": "--min-savings-percent must be between 0 and 100.",
        "error_move_delete_exclusive": "--move-original and --delete-original are "
                                       "mutually exclusive; pass only one.",
        "error_quiet_verbose_exclusive": "--quiet and --verbose are mutually "
                                         "exclusive; pass only one.",
        "error_not_directory": "target directory does not exist or is not a "
                               "directory: {directory}",
    },
    "pt": {
        "manual": MANUAL_PT,
        "error_not_integer": "{value} nao e um inteiro.",
        "error_not_decimal": "{value} nao e um numero decimal.",
        "error_max_height": "--max-height deve ser um inteiro maior ou igual a 2.",
        "error_max_size_ratio": "--max-size-ratio deve estar entre 1 e 10.",
        "error_min_savings_percent": "--min-savings-percent deve estar entre 0 e 100.",
        "error_move_delete_exclusive": "--move-original e --delete-original sao "
                                       "mutuamente exclusivos; use apenas um.",
        "error_quiet_verbose_exclusive": "--quiet e --verbose sao mutuamente "
                                         "exclusivos; use apenas um.",
        "error_not_directory": "o diretorio de destino nao existe ou nao e um "
                               "diretorio: {directory}",
    },
}


class _UsageError(Exception):
    """Raised instead of exiting so ``main`` can return the usage exit code."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class _CliArgumentParser(argparse.ArgumentParser):
    """Parser whose failures reach ``main`` as exit code ``1``."""

    def __init__(self, *args: object, lang: str = "en", **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.lang = lang

    def error(self, message: str) -> None:
        raise _UsageError(message)


def _pre_parse_language(argv: list[str]) -> str | None:
    """Scan ``argv`` for ``--lang`` so help renders in the requested language."""

    language: str | None = None
    index = 0
    while index < len(argv):
        argument = argv[index]
        if argument == "--":
            break
        if argument == "--lang" and index + 1 < len(argv):
            language = argv[index + 1]
            index += 2
            continue
        if argument.startswith("--lang="):
            language = argument.split("=", 1)[1]
        index += 1
    return language


def _bounded_integer(message_key: str, minimum: int, lang: str) -> Callable[[str], int]:
    def convert(raw: str) -> int:
        try:
            value = int(raw)
        except ValueError:
            raise argparse.ArgumentTypeError(
                translate(MESSAGES, "error_not_integer", lang=lang, value=raw)
            )
        if value < minimum:
            raise argparse.ArgumentTypeError(translate(MESSAGES, message_key, lang=lang))
        return value

    return convert


def _bounded_decimal(message_key: str, minimum: Decimal, maximum: Decimal, lang: str) -> Callable[[str], Decimal]:
    def convert(raw: str) -> Decimal:
        try:
            value = Decimal(raw)
        except InvalidOperation:
            raise argparse.ArgumentTypeError(
                translate(MESSAGES, "error_not_decimal", lang=lang, value=raw)
            )
        if not value.is_finite() or value < minimum or value > maximum:
            raise argparse.ArgumentTypeError(translate(MESSAGES, message_key, lang=lang))
        return value

    return convert


def _add_encoding_options(parser: _CliArgumentParser, lang: str) -> None:
    parser.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument("--crf", type=int, default=23)
    parser.add_argument("--preset", default="slow")
    parser.add_argument("--max-height", type=_bounded_integer("error_max_height", 2, lang), default=720)
    parser.add_argument("--gpu-cq-offset", type=int, default=5)
    parser.add_argument("--use-gpu", action="store_true")
    parser.add_argument("--max-size-ratio", type=_bounded_decimal("error_max_size_ratio", Decimal(1), Decimal(10), lang), default=Decimal("1.10"))
    parser.add_argument("--min-savings-percent", type=_bounded_decimal("error_min_savings_percent", Decimal(0), Decimal(100), lang), default=Decimal("5"))


def _add_behavior_and_meta_options(parser: _CliArgumentParser) -> None:
    for flag in (
        "--recurse", "--move-original", "--delete-original", "--dry-run",
        "--quiet", "--verbose", "--version", "--check-update", "--update", "--no-update-check",
    ):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--lang", type=normalize_language, choices=("en", "pt"))
    parser.add_argument("-h", "--help", action="store_true")


def _build_parser(lang: str) -> _CliArgumentParser:
    parser = _CliArgumentParser(prog=_PROGRAM, usage="compressvid [directory] [options]", add_help=False, lang=lang)
    _add_encoding_options(parser, lang)
    _add_behavior_and_meta_options(parser)
    return parser


def _validate_args(args: argparse.Namespace, parser: _CliArgumentParser, lang: str) -> None:
    if args.move_original and args.delete_original:
        parser.error(translate(MESSAGES, "error_move_delete_exclusive", lang=lang))
    if args.quiet and args.verbose:
        parser.error(translate(MESSAGES, "error_quiet_verbose_exclusive", lang=lang))


def _write_lines(stream: TextIO, lines: list[str]) -> None:
    for line in lines:
        stream.write(f"{line}\n")


def _is_tty(stream: TextIO) -> bool:
    isatty = getattr(stream, "isatty", None)
    return callable(isatty) and bool(isatty())


def _check_update_lines(lang: str) -> list[str]:
    result = updater.check_for_update(__version__, use_cache=False)
    lines = list(updater.format_check_update_output(result, lang=lang))
    executables = updater.find_path_executables()
    if len(executables) > 1:
        lines.extend(updater.format_duplicate_warning_lines(executables, lang=lang))
    return lines


def _post_run_update_check(
    args: argparse.Namespace, config: RunConfig, result: RunResult, lang: str, stdout: TextIO,
) -> None:
    """Print the cached update notice after a normal, interactive run."""
    if (
        result.interrupted_signal is not None
        or config.dry_run
        or config.quiet
        or args.no_update_check
        or os.environ.get("COMPRESSVID_NO_UPDATE_CHECK") == "1"
        or not _is_tty(stdout)
    ):
        return
    try:
        check = updater.check_for_update(__version__, use_cache=True)
        lines = updater.format_post_run_update_notice(check, lang=lang)
    except Exception:
        return
    _write_lines(stdout, lines)


def _dispatch_meta_flag(args: argparse.Namespace, lang: str, stdout: TextIO) -> int | None:
    if args.help:
        _write_lines(stdout, translate(MESSAGES, "manual", lang=lang).strip().split("\n"))
        return EXIT_SUCCESS
    if args.version:
        _write_lines(stdout, updater.format_version_output(__version__, lang=lang))
        return EXIT_SUCCESS
    if args.check_update:
        _write_lines(stdout, _check_update_lines(lang))
        return EXIT_SUCCESS
    if args.update:
        code, lines = updater.run_self_update(lang=lang)
        _write_lines(stdout, lines)
        return code
    return None


def _build_run_config(args: argparse.Namespace, lang: str) -> RunConfig:
    return RunConfig(
        target_dir=args.directory, crf=args.crf, preset=args.preset, max_height=args.max_height,
        gpu_cq_offset=args.gpu_cq_offset, use_gpu=args.use_gpu, recurse=args.recurse,
        move_original=args.move_original, delete_original=args.delete_original,
        max_size_ratio=args.max_size_ratio, min_savings_percent=args.min_savings_percent,
        dry_run=args.dry_run, quiet=args.quiet, verbose=args.verbose, lang=lang,
    )


def _parse_cli_args(arguments: list[str], stderr: TextIO) -> tuple[argparse.Namespace, str] | None:
    try:
        lang = resolve_language(_pre_parse_language(arguments))
    except ValueError as error:
        stderr.write(f"{_PROGRAM}: error: {error}\n")
        return None
    parser = _build_parser(lang)
    try:
        args = parser.parse_args(arguments)
        _validate_args(args, parser, lang)
    except _UsageError as error:
        parser.print_usage(stderr)
        stderr.write(f"{_PROGRAM}: error: {error.message}\n")
        return None
    return args, lang


def main(
    argv: list[str] | None = None, *, stdout: TextIO | None = None, stderr: TextIO | None = None,
) -> int:
    """Run the compressvid CLI and return the process exit code."""
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    parsed = _parse_cli_args(list(sys.argv[1:] if argv is None else argv), err)
    if parsed is None:
        return EXIT_USAGE
    args, lang = parsed
    meta_exit = _dispatch_meta_flag(args, lang, out)
    if meta_exit is not None:
        return meta_exit
    if not args.directory.is_dir():
        err.write(translate(MESSAGES, "error_not_directory", lang=lang, directory=args.directory) + "\n")
        return EXIT_USAGE
    config = _build_run_config(args, lang)
    result = run_batch(config, stdout=out, stderr=err)
    _post_run_update_check(args, config, result, lang, out)
    return result.exit_code

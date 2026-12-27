"""Version reporting, cached GitHub update checks, and self-update.

stdlib only: release metadata comes from ``api.github.com`` through
``urllib.request`` with a short timeout, results are cached atomically under
the user cache directory (24h TTL, short negative TTL for offline or error
responses), and ``--update`` upgrades with the same package manager that
installed the tool: ``git pull --ff-only`` for editable Git checkouts,
``uv tool upgrade``, ``pipx upgrade``, or ``python -m pip install --upgrade``.
On Windows, a packaged ``compressvid.exe`` never overwrites itself mid-run; it
hands the upgrade command to PowerShell before exiting.
"""

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .windows_update import start_windows_update
from .i18n import translate
from .install_info import (
    PACKAGE_NAME as _PACKAGE_NAME,
    InstallInfo,
    detect_install_method as _detect_install_method,
    distribution_exists as _distribution_exists,
    find_path_executables,
    read_direct_url_json as _read_direct_url_json,
)

DEFAULT_REPO_SLUG = "Quarta-feira/compressvid"
_GITHUB_API_BASE = "https://api.github.com/repos"
_LATEST_RELEASE_PATH = "releases/latest"

CommandRunner = Callable[[list[str]], "tuple[int, str]"]


MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "newer_version": "New version available: {latest} (current: {current}).",
        "update_hint": "Run 'compressvid --update' to upgrade.",
        "up_to_date": "compressvid {version} is up to date.",
        "check_failed": "Update check failed: {reason}.",
        "reason_network": "network unreachable",
        "reason_not_found": "no releases published for this repository",
        "reason_rate_limited": "GitHub API rate limit reached",
        "reason_http": "HTTP error {code}",
        "reason_parse": "invalid response from GitHub",
        "version_line": "compressvid {version}",
        "install_method_line": "Install method: {method}",
        "install_origin_line": "Install source: {origin}",
        "method_editable_git": "editable Git checkout",
        "method_uv": "uv tool",
        "method_pipx": "pipx",
        "method_pip": "pip",
        "method_unknown": "unknown",
        "duplicates_warning": "Warning: multiple compressvid executables found on PATH:",
        "duplicate_active": "  active: {path}",
        "duplicate_redundant": "  redundant: {path}",
        "update_started": "Updating compressvid ({method})...",
        "update_success": "compressvid updated successfully.",
        "update_failed": "Update failed with exit code {code}.",
        "command_output": "  {line}",
        "git_unavailable": "Could not run git in '{directory}'.",
        "git_dirty": "Refusing to update: the Git working tree has local changes.",
        "git_dirty_hint": "Commit or stash your changes, then run 'compressvid --update' again.",
        "windows_pending": "PowerShell will update compressvid after it exits. Keep this terminal open until the update finishes.",
        "windows_timeout": "Timed out waiting for compressvid.exe to close.",
        "run_manually": "Run this command manually to upgrade:",
        "command_line": "  {command}",
        "unknown_install": "Could not detect how compressvid was installed.",
        "unknown_hint": "Upgrade manually with the tool used for the original install, for example:",
    },
    "pt": {
        "newer_version": "Nova versao disponivel: {latest} (atual: {current}).",
        "update_hint": "Execute 'compressvid --update' para atualizar.",
        "up_to_date": "compressvid {version} esta atualizado.",
        "check_failed": "Falha na verificacao de atualizacao: {reason}.",
        "reason_network": "rede indisponivel",
        "reason_not_found": "nenhuma release publicada para este repositorio",
        "reason_rate_limited": "limite de requisicoes da API do GitHub atingido",
        "reason_http": "erro HTTP {code}",
        "reason_parse": "resposta invalida do GitHub",
        "version_line": "compressvid {version}",
        "install_method_line": "Metodo de instalacao: {method}",
        "install_origin_line": "Origem da instalacao: {origin}",
        "method_editable_git": "checkout Git editavel",
        "method_uv": "uv tool",
        "method_pipx": "pipx",
        "method_pip": "pip",
        "method_unknown": "desconhecido",
        "duplicates_warning": "Aviso: varios executaveis compressvid encontrados no PATH:",
        "duplicate_active": "  ativo: {path}",
        "duplicate_redundant": "  redundante: {path}",
        "update_started": "Atualizando compressvid ({method})...",
        "update_success": "compressvid atualizado com sucesso.",
        "update_failed": "Falha na atualizacao com codigo de saida {code}.",
        "command_output": "  {line}",
        "git_unavailable": "Nao foi possivel executar git em '{directory}'.",
        "git_dirty": "Recusando atualizar: a arvore de trabalho Git tem alteracoes locais.",
        "git_dirty_hint": "Faca commit ou stash das alteracoes e execute 'compressvid --update' novamente.",
        "windows_pending": "O PowerShell vai atualizar o compressvid apos a saida. Mantenha o terminal aberto ate a conclusao.",
        "windows_timeout": "Tempo esgotado aguardando o fechamento do compressvid.exe.",
        "run_manually": "Execute este comando manualmente para atualizar:",
        "command_line": "  {command}",
        "unknown_install": "Nao foi possivel detectar como o compressvid foi instalado.",
        "unknown_hint": "Atualize manualmente com a ferramenta usada na instalacao original, por exemplo:",
    },
}


@dataclass
class UpdateCheckResult:
    """Outcome of a release check against the GitHub API or the local cache."""

    current_version: str
    repo: str
    latest_version: str | None = None
    available: bool = False
    error: str | None = None  # "network" | "not_found" | "rate_limited" | "parse" | "http_<code>"
    from_cache: bool = False


def _tr(key: str, lang: str | None, **kwargs: object) -> str:
    return translate(MESSAGES, key, lang=lang, **kwargs)


def parse_version(version_str: str) -> tuple[int, ...]:
    """Parse ``"v1.2.3"`` into ``(1, 2, 3)``; non-numeric suffixes are dropped."""

    text = version_str.strip()
    if text[:1].lower() == "v":
        text = text[1:]
    parts: list[int] = []
    for piece in text.split("."):
        digits = ""
        for character in piece:
            if not character.isdigit():
                break
            digits += character
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def is_newer_version(current: str, latest: str) -> bool:
    """Return ``True`` when ``latest`` is strictly newer than ``current``."""

    current_parts = parse_version(current)
    latest_parts = parse_version(latest)
    width = max(len(current_parts), len(latest_parts))
    current_parts += (0,) * (width - len(current_parts))
    latest_parts += (0,) * (width - len(latest_parts))
    return latest_parts > current_parts


def detect_install_method(executable: str | None = None, direct_url_json: str | None = None) -> InstallInfo:
    """Detect how compressvid was installed and how it should be upgraded.

    Example: ``detect_install_method()``
    """
    return _detect_install_method(
        executable=executable,
        direct_url_json=direct_url_json,
        read_direct_url=_read_direct_url_json,
        has_distribution=_distribution_exists,
    )


def get_cache_file(platform: str | None = None) -> Path:
    """Return the update-check cache file for this platform."""
    system_platform = platform if platform is not None else sys.platform
    if system_platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "compressvid" / "cache" / "update_check.json"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "compressvid" / "update_check.json"


def _slug_from_url(url: str) -> str | None:
    """Extract ``owner/repo`` from an https or ssh Git remote URL."""
    cleaned = re.sub(r"\.git/?$", "", re.sub(r"^git\+", "", url.strip()))
    match = re.match(r"^(?:https?://)?(?:[^@/]+@)?(?:[^/:]+)[:/](.+)$", cleaned)
    if not match:
        return None
    parts = [part for part in match.group(1).split("/") if part]
    return "/".join(parts[-2:]) if len(parts) >= 2 else None


def resolve_repo_slug() -> str:
    """Resolve the GitHub ``owner/repo`` used for update checks."""
    configured = os.environ.get("COMPRESSVID_REPO", "").strip().strip("/")
    if configured:
        return configured
    try:
        from . import REPO_SLUG
        if REPO_SLUG:
            return REPO_SLUG
    except ImportError:
        pass
    return DEFAULT_REPO_SLUG


def _http_error_code(status_code: int) -> str:
    if status_code == 404:
        return "not_found"
    if status_code == 403:
        return "rate_limited"
    return f"http_{status_code}"


def _query_latest_release(current_version: str, repo: str, timeout: float) -> UpdateCheckResult:
    request = urllib.request.Request(
        f"{_GITHUB_API_BASE}/{repo}/{_LATEST_RELEASE_PATH}",
        headers={"User-Agent": f"{_PACKAGE_NAME}/{current_version}", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            release_payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as error:
        return UpdateCheckResult(current_version, repo, None, False, _http_error_code(error.code))
    except (urllib.error.URLError, OSError):
        return UpdateCheckResult(current_version, repo, None, False, "network")
    except ValueError:
        return UpdateCheckResult(current_version, repo, None, False, "parse")
    tag = release_payload.get("tag_name") if isinstance(release_payload, dict) else None
    if not tag:
        return UpdateCheckResult(current_version, repo, None, False, "parse")
    latest = str(tag)
    return UpdateCheckResult(current_version, repo, latest, is_newer_version(current_version, latest), None)


def _load_cache_entry(cache_file: Path, repo: str, current_version: str, now: float) -> tuple[dict[str, object], float] | None:
    try:
        cached_entry = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cached_entry, dict):
        return None
    if cached_entry.get("repo") != repo or cached_entry.get("current_version") != current_version:
        return None
    checked_at = cached_entry.get("checked_at")
    if not isinstance(checked_at, (int, float)) or now - checked_at < 0:
        return None
    return cached_entry, now - checked_at


def _read_cached_result(
    cache_file: Path, repo: str, current_version: str, now: float, ttl_seconds: int, negative_ttl_seconds: int,
) -> UpdateCheckResult | None:
    loaded = _load_cache_entry(cache_file, repo, current_version, now)
    if loaded is None:
        return None
    cached_entry, age = loaded
    error = cached_entry.get("error")
    if error:
        if age < negative_ttl_seconds:
            return UpdateCheckResult(current_version, repo, cached_entry.get("latest_version"), False, error, True)
        return None
    if age < ttl_seconds:
        latest = cached_entry.get("latest_version")
        available = bool(latest) and is_newer_version(current_version, str(latest))
        return UpdateCheckResult(current_version, repo, latest, available, None, True)
    return None


def _write_cached_result(cache_file: Path, result: UpdateCheckResult, *, checked_at: float) -> None:
    """Store a check result atomically; read-only cache dirs are ignored."""
    payload = {
        "repo": result.repo, "current_version": result.current_version,
        "checked_at": checked_at, "latest_version": result.latest_version, "error": result.error,
    }
    temp_file = cache_file.with_name(cache_file.name + ".tmp")
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        temp_file.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temp_file, cache_file)
    except OSError:
        try:
            temp_file.unlink()
        except OSError:
            pass


def check_for_update(
    current_version: str, *, repo: str | None = None, use_cache: bool = False,
    timeout: float = 3.0, now: float | None = None, ttl_seconds: int = 86400, negative_ttl_seconds: int = 3600,
) -> UpdateCheckResult:
    """Check the latest GitHub release without raising, using optional disk cache.

    Example: ``check_for_update("0.1.0", use_cache=True)``
    """
    repo_slug = repo or resolve_repo_slug()
    checked_at = time.time() if now is None else now
    cache_file = get_cache_file()
    if use_cache:
        cached = _read_cached_result(cache_file, repo_slug, current_version, checked_at, ttl_seconds, negative_ttl_seconds)
        if cached is not None:
            return cached
    result = _query_latest_release(current_version, repo_slug, timeout)
    if use_cache:
        _write_cached_result(cache_file, result, checked_at=checked_at)
    return result


def _invoked_as_python_module() -> bool:
    script = sys.argv[0] if sys.argv else ""
    name = os.path.basename(script).lower()
    return name == "__main__.py" or name.endswith(".py")


def _default_command_runner(cwd: str | None = None) -> CommandRunner:
    def run_command(command: list[str]) -> tuple[int, str]:
        try:
            result = subprocess.run(
                command, cwd=cwd, capture_output=True, text=True, errors="replace",
            )
        except OSError as error:
            return 1, str(error)
        output = "\n".join(
            part.strip() for part in (result.stdout, result.stderr) if part and part.strip()
        )
        return result.returncode, output

    return run_command


def _method_label(method: str, lang: str | None) -> str:
    return _tr(f"method_{method}", lang)


def format_duplicate_warning_lines(executables: list[Path], lang: str | None = None) -> list[str]:
    """Format a warning when multiple compressvid executables appear on PATH."""
    if len(executables) <= 1:
        return []
    lines = [_tr("duplicates_warning", lang)]
    lines.append(_tr("duplicate_active", lang, path=str(executables[0])))
    lines.extend(_tr("duplicate_redundant", lang, path=str(path)) for path in executables[1:])
    return lines


def _manual_upgrade_lines(lang: str | None) -> list[str]:
    lines = [_tr("unknown_hint", lang)]
    for command in (
        f"uv tool upgrade {_PACKAGE_NAME}",
        f"pipx upgrade {_PACKAGE_NAME}",
        f"python -m pip install --upgrade {_PACKAGE_NAME}",
    ):
        lines.append(_tr("command_line", lang, command=command))
    return lines


def _run_upgrade_command(run: CommandRunner, command: list[str], lang: str | None) -> tuple[int, list[str]]:
    lines = []
    code, output = run(list(command))
    lines.extend(
        _tr("command_output", lang, line=line) for line in output.splitlines() if line.strip()
    )
    if code == 0:
        lines.append(_tr("update_success", lang))
    else:
        lines.append(_tr("update_failed", lang, code=code))
    exit_code = 0 if code == 0 else (code if code > 0 else 1)
    return exit_code, lines


WindowsStarter = Callable[[list[str], dict[str, str]], None]


def _handoff_update(
    command: list[str], lang: str | None, start: WindowsStarter,
) -> tuple[int, list[str]]:
    manual = [_tr("run_manually", lang), _tr("command_line", lang, command=subprocess.list2cmdline(command))]
    messages = {
        "success": _tr("update_success", lang),
        "failure": _tr("update_failed", lang, code="{0}"),
        "timeout": _tr("windows_timeout", lang),
        "manual": "\n".join(manual),
    }
    try:
        start(command, messages)
    except OSError as error:
        return 1, [str(error), *manual]
    return 0, [_tr("windows_pending", lang)]


def _update_editable_git(
    info: InstallInfo, run_command: CommandRunner | None, lang: str | None,
) -> tuple[int, list[str]]:
    if not (info.origin and os.path.isdir(info.origin)):
        return 1, [_tr("git_unavailable", lang, directory=info.origin or ""), _tr("unknown_install", lang), *_manual_upgrade_lines(lang)]
    run = run_command or _default_command_runner(info.origin)
    lines = [_tr("update_started", lang, method=_method_label(info.method, lang))]
    status_code, status_output = run(["git", "status", "--porcelain"])
    if status_code != 0:
        return 1, lines + [_tr("git_unavailable", lang, directory=info.origin), _tr("unknown_install", lang), *_manual_upgrade_lines(lang)]
    if status_output.strip():
        return 1, lines + [_tr("git_dirty", lang), _tr("git_dirty_hint", lang)]
    exit_code, upgrade_lines = _run_upgrade_command(run, ["git", "pull", "--ff-only"], lang)
    return exit_code, lines + upgrade_lines


def run_self_update(
    *, lang: str | None = None, executable: str | None = None, direct_url_json: str | None = None,
    platform: str | None = None, is_python_module: bool | None = None, run_command: CommandRunner | None = None,
    start_windows: WindowsStarter = start_windows_update,
) -> tuple[int, list[str]]:
    """Use the original package manager, e.g. run_self_update(lang="en")."""
    system_platform = sys.platform if platform is None else platform
    info = detect_install_method(executable=executable, direct_url_json=direct_url_json)
    warnings = format_duplicate_warning_lines(find_path_executables(platform=system_platform), lang)
    module_invocation = _invoked_as_python_module() if is_python_module is None else is_python_module
    if system_platform == "win32" and info.method != "editable_git" and not module_invocation and info.upgrade_command:
        code, lines = _handoff_update(info.upgrade_command, lang, start_windows)
        return code, warnings + lines
    if info.method == "editable_git":
        code, lines = _update_editable_git(info, run_command, lang)
        return code, warnings + lines
    if info.upgrade_command:
        run = run_command or _default_command_runner()
        code, upgrade_lines = _run_upgrade_command(run, info.upgrade_command, lang)
        return code, warnings + [_tr("update_started", lang, method=_method_label(info.method, lang)), *upgrade_lines]
    return 1, warnings + [_tr("unknown_install", lang), *_manual_upgrade_lines(lang)]


def format_version_output(
    current_version: str, *, lang: str | None = None, executable: str | None = None,
    direct_url_json: str | None = None, install_info: InstallInfo | None = None,
    path_executables: list[Path] | None = None,
) -> list[str]:
    """Lines for ``--version``: version, install method, and PATH conflicts."""
    info = install_info or detect_install_method(executable=executable, direct_url_json=direct_url_json)
    lines = [_tr("version_line", lang, version=current_version), _tr("install_method_line", lang, method=_method_label(info.method, lang))]
    if info.origin:
        lines.append(_tr("install_origin_line", lang, origin=info.origin))
    executables = find_path_executables() if path_executables is None else path_executables
    lines.extend(format_duplicate_warning_lines(executables, lang))
    return lines


def _error_reason(error: str, lang: str | None) -> str:
    if error == "network":
        return _tr("reason_network", lang)
    if error == "not_found":
        return _tr("reason_not_found", lang)
    if error == "rate_limited":
        return _tr("reason_rate_limited", lang)
    if error == "parse":
        return _tr("reason_parse", lang)
    if error.startswith("http_"):
        return _tr("reason_http", lang, code=error[len("http_"):])
    return error


def format_check_update_output(result: UpdateCheckResult, *, lang: str | None = None) -> list[str]:
    """Lines for the explicit ``--check-update`` flag, which always reports."""

    if result.available and result.latest_version:
        return [
            _tr("newer_version", lang, latest=result.latest_version, current=result.current_version),
            _tr("update_hint", lang),
        ]
    if result.error:
        return [_tr("check_failed", lang, reason=_error_reason(result.error, lang))]
    return [_tr("up_to_date", lang, version=result.current_version)]


def format_post_run_update_notice(result: UpdateCheckResult, *, lang: str | None = None) -> list[str]:
    """Non-intrusive post-run notice; silent when up to date or on errors."""

    if result.available and result.latest_version:
        return [
            _tr("newer_version", lang, latest=result.latest_version, current=result.current_version),
            _tr("update_hint", lang),
        ]
    return []

"""Detect how compressvid was installed and locate PATH executables."""

import importlib.metadata
import json
import os
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

PACKAGE_NAME = "compressvid"
_POSIX_EXECUTABLE_NAME = "compressvid"
_WINDOWS_EXECUTABLE_NAMES = ("compressvid.exe", "compressvid.cmd", "compressvid.bat")


@dataclass(frozen=True)
class InstallInfo:
    """Detected installation method, source location, and upgrade argv."""

    method: str  # "editable_git" | "uv" | "pipx" | "pip" | "unknown"
    origin: str | None = None
    upgrade_command: list[str] | None = None


def _resolve_candidate(candidate: Path, require_exec_bit: bool) -> Path | None:
    if not candidate.is_file():
        return None
    if require_exec_bit and not os.access(candidate, os.X_OK):
        return None
    try:
        return candidate.resolve()
    except OSError:
        return candidate.absolute()


def find_path_executables(path_env: str | None = None, platform: str | None = None) -> list[Path]:
    """Scan ``PATH`` for installed ``compressvid`` executables in shell order.

    Example: ``find_path_executables(platform="linux")``
    """
    raw_path = os.environ.get("PATH", "") if path_env is None else path_env
    system_platform = sys.platform if platform is None else platform
    names = _WINDOWS_EXECUTABLE_NAMES if system_platform == "win32" else (_POSIX_EXECUTABLE_NAME,)
    require_exec = system_platform != "win32"
    seen: set[Path] = set()
    matches: list[Path] = []
    for directory in (entry for entry in raw_path.split(os.pathsep) if entry):
        for name in names:
            resolved = _resolve_candidate(Path(directory) / name, require_exec)
            if resolved is not None and resolved not in seen:
                seen.add(resolved)
                matches.append(resolved)
    return matches


def read_direct_url_json() -> str | None:
    """Return the installed distribution's ``direct_url.json`` text, if any."""
    try:
        return importlib.metadata.distribution(PACKAGE_NAME).read_text("direct_url.json")
    except Exception:
        return None


def distribution_exists() -> bool:
    """Return True if package metadata for compressvid is installed."""
    try:
        importlib.metadata.version(PACKAGE_NAME)
    except Exception:
        return False
    return True


def _normalized_path_text(path: str) -> str:
    return str(Path(path)).replace("\\", "/").lower()


def _clean_origin_url(url: str) -> str:
    if url.startswith("file://"):
        return urllib.request.url2pathname(urllib.parse.urlparse(url).path)
    return url


def _parse_direct_url(json_text: str | None) -> tuple[str | None, bool, bool]:
    if not json_text:
        return None, False, False
    try:
        metadata = json.loads(json_text)
    except ValueError:
        return None, False, False
    url = metadata.get("url") if isinstance(metadata, dict) else None
    if not isinstance(url, str) or not url:
        return None, False, False
    origin = _clean_origin_url(url)
    vcs_info = metadata.get("vcs_info")
    if isinstance(vcs_info, dict):
        vcs = vcs_info.get("vcs")
        if isinstance(vcs, str) and vcs and not origin.startswith(f"{vcs}+"):
            origin = f"{vcs}+{origin}"
    editable = isinstance(metadata.get("dir_info"), dict) and bool(metadata["dir_info"].get("editable"))
    has_archive_info = isinstance(metadata.get("archive_info"), dict)
    return origin, editable, has_archive_info


def _is_http_url(origin: str) -> bool:
    parsed = urllib.parse.urlparse(origin)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _is_http_archive(origin: str | None, has_archive_info: bool) -> bool:
    if origin is None or not _is_http_url(origin):
        return False
    if has_archive_info:
        return True
    return urllib.parse.urlparse(origin).path.lower().endswith((".zip", ".tar.gz", ".tgz", ".whl"))


def _uv_upgrade_command(origin: str | None, is_archive: bool) -> list[str]:
    if is_archive and origin is not None:
        return ["uv", "tool", "install", "--reinstall", origin]
    return ["uv", "tool", "upgrade", PACKAGE_NAME]


def _pipx_upgrade_command(origin: str | None, is_archive: bool) -> list[str]:
    if is_archive and origin is not None:
        return ["pipx", "install", "--force", origin]
    return ["pipx", "upgrade", PACKAGE_NAME]


def _pip_upgrade_command(interpreter: str, origin: str | None, is_archive: bool) -> list[str]:
    if is_archive and origin is not None:
        return [interpreter, "-m", "pip", "install", "--upgrade", "--force-reinstall", origin]
    return [interpreter, "-m", "pip", "install", "--upgrade", origin or PACKAGE_NAME]


def detect_install_method(
    executable: str | None = None, direct_url_json: str | None = None, *,
    read_direct_url: Callable[[], str | None] = read_direct_url_json,
    has_distribution: Callable[[], bool] = distribution_exists,
) -> InstallInfo:
    """Detect how compressvid was installed and how it should be upgraded."""
    interpreter = executable or sys.executable
    raw_json = direct_url_json if direct_url_json is not None else read_direct_url()
    origin, editable, has_archive_info = _parse_direct_url(raw_json)
    if editable:
        return InstallInfo("editable_git", origin, ["git", "pull", "--ff-only"])
    is_archive = _is_http_archive(origin, has_archive_info)
    normalized = _normalized_path_text(interpreter)
    if "/uv/tools/" in normalized:
        return InstallInfo("uv", origin, _uv_upgrade_command(origin, is_archive))
    if "pipx/venvs/" in normalized:
        return InstallInfo("pipx", origin, _pipx_upgrade_command(origin, is_archive))
    if direct_url_json is not None or has_distribution():
        return InstallInfo("pip", origin, _pip_upgrade_command(interpreter, origin, is_archive))
    return InstallInfo("unknown", origin, None)

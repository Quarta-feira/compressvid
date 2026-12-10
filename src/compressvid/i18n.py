"""Language detection and translation for compressvid.

English is the default. Portuguese is selected automatically when the operating
system reports a Portuguese locale, and either language can be forced with
``--lang`` or ``COMPRESSVID_LANG``.

stdlib only: the Windows branch reaches ``kernel32`` through ``ctypes`` and the
POSIX branch reads locale environment variables and ``locale.getlocale()``.
"""

import locale
import os
import re
import sys
from collections.abc import Mapping

SUPPORTED_LANGUAGES = ("en", "pt")

DEFAULT_LANGUAGE = "en"

# Accepted spellings of each supported language. Keys are the lowercased first
# segment of a locale string ("pt_BR.UTF-8" -> "pt", "Portuguese_Brazil" ->
# "portuguese").
_LANGUAGE_ALIASES = {
    "en": "en",
    "eng": "en",
    "english": "en",
    "pt": "pt",
    "por": "pt",
    "portuguese": "pt",
}

# Windows primary language IDs (lcid & 0x3FF): 0x09 English, 0x16 Portuguese.
_PRIMARY_LANGUAGE_IDS = {0x09: "en", 0x16: "pt"}

# Order matters: LC_ALL wins, then LC_MESSAGES, then LANGUAGE (colon-separated
# preference list), then LANG.
_LOCALE_ENVIRONMENT_VARIABLES = ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG")

_LOCALE_SEPARATOR_PATTERN = re.compile(r"[-_.]")

_ACTIVE_LANGUAGE = DEFAULT_LANGUAGE


def normalize_language(raw: str | None) -> str | None:
    """Map a locale name to a supported language code, or ``None``.

    >>> normalize_language("pt_BR.UTF-8")
    'pt'
    >>> normalize_language("English_United States")
    'en'
    >>> normalize_language("de_DE") is None
    True
    """

    if raw is None:
        return None

    primary = _LOCALE_SEPARATOR_PATTERN.split(raw.strip(), maxsplit=1)[0].lower()
    return _LANGUAGE_ALIASES.get(primary)


def detect_system_language() -> str:
    """Return ``"pt"`` or ``"en"`` from the operating system locale.

    Windows asks ``kernel32`` for the UI language and locale name before
    falling back to the environment and ``locale.getlocale()``.
    """

    if sys.platform == "win32":
        detected = _detect_windows_language()
        if detected is not None:
            return detected

    detected = _language_from_environment(os.environ)
    if detected is not None:
        return detected

    return _locale_language() or DEFAULT_LANGUAGE


def resolve_language(explicit: str | None = None) -> str:
    """Resolve the language for a run: explicit flag, env var, OS, then ``en``.

    An explicit value that is not a supported language raises ``ValueError``.
    An invalid ``COMPRESSVID_LANG`` is ignored so a bad shell export never
    breaks the CLI.
    """

    if explicit is not None:
        return _require_language(explicit, "explicit language")

    configured = normalize_language(os.environ.get("COMPRESSVID_LANG"))
    if configured is not None:
        return configured

    return detect_system_language()


def set_language(lang: str) -> str:
    """Set the process-wide active language and return the normalized code."""

    global _ACTIVE_LANGUAGE
    _ACTIVE_LANGUAGE = _require_language(lang, "active language")
    return _ACTIVE_LANGUAGE


def get_language() -> str:
    """Return the process-wide active language code."""

    return _ACTIVE_LANGUAGE


def translate(
    catalog: dict[str, dict[str, str]], key: str, *, lang: str | None = None, **kwargs: object,
) -> str:
    """Look up ``key`` in ``catalog`` with English fallback and formatting.

    Example: ``translate({"en": {"ok": "Done {n}"}}, "ok", lang="en", n=1)``
    """
    active = _require_language(lang, "language") if lang is not None else get_language()
    message = catalog.get(active, {}).get(key)
    if message is None:
        message = catalog.get(DEFAULT_LANGUAGE, {}).get(key, key)
    return message.format(**kwargs) if kwargs else message


def _require_language(raw: str, source: str) -> str:
    language = normalize_language(raw)
    if language is None:
        raise ValueError(
            f"Unsupported {source} {raw!r}; expected one of {SUPPORTED_LANGUAGES} "
            "or a locale such as 'en_US' / 'pt_BR'."
        )
    return language


def _language_from_environment(environ: Mapping[str, str]) -> str | None:
    for variable in _LOCALE_ENVIRONMENT_VARIABLES:
        value = environ.get(variable)
        if not value:
            continue
        if variable == "LANGUAGE":
            detected = _first_supported_language(value.split(":"))
        else:
            detected = normalize_language(value)
        if detected is not None:
            return detected
    return None


def _first_supported_language(candidates: list[str]) -> str | None:
    for candidate in candidates:
        language = normalize_language(candidate)
        if language is not None:
            return language
    return None


def _locale_language() -> str | None:
    try:
        language, _encoding = locale.getlocale()
    except (ValueError, TypeError):
        return None
    return normalize_language(language)


def _detect_windows_language() -> str | None:
    try:
        kernel32 = _load_windows_kernel32()
    except (AttributeError, OSError):
        return None
    return _windows_language_from_kernel32(kernel32)


def _windows_language_from_kernel32(kernel32: object) -> str | None:
    """Read a language from a ``kernel32``-like object.

    Kept separate from the real ``ctypes.windll`` lookup so tests can pass a
    fake object on any platform.
    """

    lcid = _windows_ui_language_id(kernel32)
    if lcid is not None:
        detected = _PRIMARY_LANGUAGE_IDS.get(lcid & 0x3FF)
        if detected is not None:
            return detected

    return _windows_locale_name(kernel32)


def _windows_ui_language_id(kernel32: object) -> int | None:
    get_language = getattr(kernel32, "GetUserDefaultUILanguage", None)
    if get_language is None:
        return None
    try:
        return int(get_language())
    except (OSError, TypeError, ValueError):
        return None


def _windows_locale_name(kernel32: object) -> str | None:
    get_locale_name = getattr(kernel32, "GetUserDefaultLocaleName", None)
    if get_locale_name is None:
        return None

    import ctypes

    buffer = ctypes.create_unicode_buffer(85)  # LOCALE_NAME_MAX_LENGTH
    try:
        written = get_locale_name(buffer, len(buffer))
    except (OSError, TypeError, ValueError):
        return None
    if not written:
        return None
    return normalize_language(buffer.value)


def _load_windows_kernel32() -> object:
    import ctypes

    return ctypes.windll.kernel32  # type: ignore[attr-defined]

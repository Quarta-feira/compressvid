from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from re import Pattern


@dataclass(frozen=True)
class PrivacyFinding:
    file_path: str
    line: int
    rule_id: str
    sample: str


@dataclass(frozen=True)
class PrivacyRule:
    rule_id: str
    pattern: Pattern[str]
    allow: Callable[[str], bool] | None = None


SYNTHETIC_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "test.com",
        "empresa.com.br",
        "localhost",
        "invalid",
    }
)

SYNTHETIC_EMAILS: frozenset[str] = frozenset(
    {
        "git@github.com",
        "git@gitlab.com",
        "git@bitbucket.org",
    }
)

SYNTHETIC_USERNAMES: frozenset[str] = frozenset(
    {"u", "user", "usuario", "<user>", "<usuario>"}
)

SYNTHETIC_CPFS: frozenset[str] = frozenset({"123.456.789-00", "123.456.789-01"})

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".woff",
        ".woff2",
        ".mp4",
        ".mov",
        ".mkv",
        ".avi",
        ".webm",
        ".m4v",
        ".pyc",
    }
)

SENSITIVE_FILE_PATTERNS: tuple[Pattern[str], ...] = (
    re.compile(r"(?:^|/)\.env(?:\..+)?$", re.IGNORECASE),
    re.compile(r"(?:^|/)id_(?:rsa|dsa|ecdsa|ed25519)$", re.IGNORECASE),
    re.compile(r"(?:^|/)credentials\.json$", re.IGNORECASE),
    re.compile(r"\.(?:pem|key|p12|pfx)$", re.IGNORECASE),
)

_ENV_EXAMPLE_PATTERN: Pattern[str] = re.compile(r"(?:^|/)\.env\.example$", re.IGNORECASE)
_LOCAL_USER_SEGMENT_PATTERN: Pattern[str] = re.compile(
    r"(?:/(?:home|Users)/|[A-Za-z]:\\Users\\)([^/\\]+)[/\\]"
)
_REPEATED_DIGITS_PATTERN: Pattern[str] = re.compile(r"^(\d)\1{10}$")


def _is_placeholder_user_path(match: str) -> bool:
    segment = _LOCAL_USER_SEGMENT_PATTERN.search(match)
    return segment is not None and segment.group(1).lower() in SYNTHETIC_USERNAMES


def _is_synthetic_email(match: str) -> bool:
    lowered = match.lower()
    if lowered in SYNTHETIC_EMAILS:
        return True
    return lowered.rsplit("@", 1)[1] in SYNTHETIC_EMAIL_DOMAINS


def _is_synthetic_cpf(match: str) -> bool:
    digits = re.sub(r"\D", "", match)
    return match in SYNTHETIC_CPFS or bool(_REPEATED_DIGITS_PATTERN.match(digits))


CONTENT_RULES: tuple[PrivacyRule, ...] = (
    PrivacyRule(
        rule_id="private-key",
        pattern=re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
        ),
    ),
    PrivacyRule(
        rule_id="provider-token",
        pattern=re.compile(
            r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"
            r"|github_pat_[A-Za-z0-9_]{20,}"
            r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
            r"|AIza[0-9A-Za-z_-]{35}"
            r"|xox[baprs]-[0-9A-Za-z-]{10,}"
            r"|sk-(?:live|test|proj|ant-api)[A-Za-z0-9_-]{16,})\b"
        ),
    ),
    PrivacyRule(
        rule_id="hardcoded-secret",
        pattern=re.compile(
            r"\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token"
            r"|private[_-]?key|password|passwd|senha)\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']",
            re.IGNORECASE,
        ),
    ),
    PrivacyRule(
        rule_id="local-user-path",
        pattern=re.compile(
            r"(?:(?:^|[\s\"'`(])/(?:home|Users)/[A-Za-z0-9._-]+/"
            r"|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\)"
        ),
        allow=_is_placeholder_user_path,
    ),
    PrivacyRule(
        rule_id="personal-email",
        pattern=re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b"),
        allow=_is_synthetic_email,
    ),
    PrivacyRule(
        rule_id="formatted-cpf",
        pattern=re.compile(r"\b(\d{3})\.(\d{3})\.(\d{3})-(\d{2})\b"),
        allow=_is_synthetic_cpf,
    ),
    PrivacyRule(
        rule_id="private-ipv4",
        pattern=re.compile(
            r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
            r"|192\.168\.\d{1,3}\.\d{1,3}"
            r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
        ),
    ),
)


def is_sensitive_file_path(relative_path: str) -> bool:
    """Return True when a repository path matches a private/secret file pattern.

    Example: ``is_sensitive_file_path(".env.local")`` returns ``True``.
    """
    normalized = relative_path.replace("\\", "/")
    if _ENV_EXAMPLE_PATTERN.search(normalized):
        return False
    return any(pattern.search(normalized) for pattern in SENSITIVE_FILE_PATTERNS)


def _collect_line_findings(
    file_path: str, line_number: int, text: str
) -> list[PrivacyFinding]:
    findings: list[PrivacyFinding] = []
    for rule in CONTENT_RULES:
        for match in rule.pattern.finditer(text):
            value = match.group(0).strip()
            if rule.allow is not None and rule.allow(value):
                continue
            findings.append(PrivacyFinding(file_path, line_number, rule.rule_id, value))
    return findings


def scan_text_for_private_info(file_path: str, content: str) -> list[PrivacyFinding]:
    """Inspect text content for secrets, PII, local user paths, and private IPs.

    Example: ``scan_text_for_private_info("app.py", "value = 'ok'")`` returns ``[]``.
    """
    findings: list[PrivacyFinding] = []
    for index, line in enumerate(content.splitlines(), start=1):
        findings.extend(_collect_line_findings(file_path, index, line))
    return findings


def scan_repository_files(
    files: Sequence[str], read_file: Callable[[str], str]
) -> list[PrivacyFinding]:
    """Scan repository file paths and contents using an injected file reader.

    Example: ``scan_repository_files(["README.md"], lambda p: Path(p).read_text())``.
    """
    findings: list[PrivacyFinding] = []
    for file_path in files:
        if is_sensitive_file_path(file_path):
            findings.append(PrivacyFinding(file_path, 0, "sensitive-file", file_path))
            continue
        if Path(file_path).suffix.lower() in BINARY_EXTENSIONS:
            continue
        findings.extend(scan_text_for_private_info(file_path, read_file(file_path)))
    return findings


def list_repository_files(root_dir: Path) -> list[str]:
    """List tracked and unignored repository files relative to ``root_dir``.

    Example: ``list_repository_files(Path.cwd())`` returns relative file paths.
    """
    completed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=root_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    entries = completed.stdout.split("\0")
    return [
        entry
        for entry in entries
        if entry and ":Zone.Identifier" not in entry and (root_dir / entry).is_file()
    ]

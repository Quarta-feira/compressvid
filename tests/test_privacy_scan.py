from __future__ import annotations

import unittest
from pathlib import Path

from privacy_scanner import (
    PrivacyFinding,
    is_sensitive_file_path,
    list_repository_files,
    scan_repository_files,
    scan_text_for_private_info,
)


class FakePrivacyFileSystem:
    def __init__(self, files: dict[str, str]) -> None:
        self._files = files

    def read_file(self, relative_path: str) -> str:
        if relative_path not in self._files:
            available = ", ".join(sorted(self._files))
            raise FileNotFoundError(
                f"Missing file {relative_path!r}; expected one of: {available}"
            )
        return self._files[relative_path]


class PrivacyScannerTests(unittest.TestCase):
    def test_is_sensitive_file_path_flags_secrets_and_allows_env_example(self) -> None:
        for path in (
            ".env",
            ".env.local",
            "config/cert.pem",
            "certs/server.key",
            "keys/id_ed25519",
            "credentials.json",
        ):
            with self.subTest(path=path):
                self.assertTrue(is_sensitive_file_path(path))
        for path in (".env.example", "src/compressvid/cli.py"):
            with self.subTest(path=path):
                self.assertFalse(is_sensitive_file_path(path))

    def test_scan_text_detects_secrets_paths_emails_cpfs_and_private_ips(self) -> None:
        sample = "\n".join(
            [
                "".join(["-----BEGIN ", "RSA PRIVATE KEY-----"]),
                f'token = "{"".join(["ghp", "_", "A1b2C3d4E5f6G7h8I9j0K1l2"])}"',
                f'{"api_key"} = "{"supersecret123"}"',
                f'local = "{"".join(["/ho", "me/alice/project/"])}"',
                f'mail = "{"".join(["joao.silva", "@", "gmail.com"])}"',
                f'doc = "{"".join(["234", ".", "567", ".", "890"])}-12"',
                f'host = "{"".join(["192", ".", "168", ".", "1", ".", "42"])}"',
            ]
        )
        rule_ids = [
            item.rule_id for item in scan_text_for_private_info("sample.py", sample)
        ]
        self.assertEqual(
            rule_ids,
            [
                "private-key",
                "provider-token",
                "hardcoded-secret",
                "local-user-path",
                "personal-email",
                "formatted-cpf",
                "private-ipv4",
            ],
        )

    def test_scan_text_ignores_synthetic_placeholders(self) -> None:
        safe_content = "\n".join(
            [
                "mail = 'contato@example.com'",
                "ssh_url = 'git@github.com:org/repo.git'",
                "doc = '123.456.789-00'",
                "masked = '***.456.789-**'",
                "repeated = '111.111.111-11'",
                "docs_path = '/home/<user>/project/'",
                "fixture_path = '/home/user/.local/bin/tool'",
                "short_fixture = '/home/u/.local/bin/tool'",
            ]
        )
        self.assertEqual(scan_text_for_private_info("safe.py", safe_content), [])

    def test_scan_repository_files_uses_injected_reader_and_skips_binaries(self) -> None:
        fake_fs = FakePrivacyFileSystem(
            {
                "src/ok.py": "height = 720",
                "clip.mp4": "".join(["ghp", "_", "A1b2C3d4E5f6G7h8I9j0K1l2"]),
            }
        )
        findings = scan_repository_files(
            [".env", "src/ok.py", "clip.mp4"], fake_fs.read_file
        )
        self.assertEqual(
            findings,
            [PrivacyFinding(".env", 0, "sensitive-file", ".env")],
        )

    def test_repository_contains_no_private_or_sensitive_information(self) -> None:
        root_dir = Path(__file__).resolve().parent.parent
        files = list_repository_files(root_dir)
        self.assertGreater(len(files), 0, "Expected at least one file in repository.")
        findings = scan_repository_files(
            files, lambda rel: (root_dir / rel).read_text(encoding="utf-8")
        )
        details = "\n".join(
            f"- {item.file_path}:{item.line} [{item.rule_id}]" for item in findings
        )
        self.assertEqual(
            findings,
            [],
            f"Private or sensitive information found:\n{details}",
        )

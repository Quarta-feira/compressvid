"""Windows console launcher handoff regression tests."""

import json
import os
import sys
from pathlib import Path
from unittest import TestCase, mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from compressvid.updater import run_self_update
from compressvid.windows_update import start_windows_update


class FakePowerShell:
    def __init__(self, unavailable: bool = False) -> None:
        self.unavailable = unavailable
        self.argv: list[str] = []
        self.payload: dict[str, object] = {}

    def spawn(self, argv: list[str], *, env: dict[str, str], stdin: int) -> None:
        if self.unavailable:
            raise FileNotFoundError("powershell.exe")
        self.argv = argv
        self.payload = json.loads(env["COMPRESSVID_UPDATE"])

    def start(self, command: list[str], messages: dict[str, str]) -> None:
        start_windows_update(command, messages, self.spawn)


class WindowsUpdateTests(TestCase):
    def test_archive_reinstall_after_launcher_exits(self) -> None:
        shell = FakePowerShell()
        archive = "https://example.com/main.zip?a=1&b=$(echo)"
        with mock.patch.object(sys, "argv", ["compressvid"]):
            code, lines = run_self_update(
                executable="C:/uv/tools/compressvid/Scripts/python.exe",
                direct_url_json=json.dumps({"url": archive, "archive_info": {}}),
                platform="win32",
                is_python_module=False,
                start_windows=shell.start,
                lang="en",
            )
        self.assertEqual(code, 0)
        self.assertEqual(shell.payload["pid"], os.getpid())
        self.assertEqual(shell.payload["launcher"], str(Path.cwd() / "compressvid.exe"))
        self.assertEqual(
            shell.payload["command"], ["uv", "tool", "install", "--reinstall", archive]
        )
        self.assertNotIn(archive, " ".join(shell.argv))
        self.assertIn("Keep this terminal open", lines[-1])
        self.assertNotIn(shell.payload["success"], lines)

    def test_start_failure_preserves_manual_command(self) -> None:
        code, lines = run_self_update(
            executable="C:/uv/tools/compressvid/Scripts/python.exe",
            direct_url_json="{}",
            platform="win32",
            is_python_module=False,
            start_windows=FakePowerShell(unavailable=True).start,
            lang="pt",
        )
        self.assertEqual(code, 1)
        self.assertIn("powershell.exe", lines)
        self.assertIn("manualmente", lines[-2])
        self.assertEqual(lines[-1].strip(), "uv tool upgrade compressvid")

"""Tests for compressvid.updater: versions, PATH scan, install detection, cache, and self-update."""

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from compressvid import updater
from compressvid.updater import (
    InstallInfo,
    UpdateCheckResult,
    check_for_update,
    detect_install_method,
    find_path_executables,
    format_check_update_output,
    format_post_run_update_notice,
    format_version_output,
    get_cache_file,
    is_newer_version,
    parse_version,
    run_self_update,
)

GIT_URL = "git+https://github.com/Quarta-feira/compressvid.git"
LATEST_URL = "https://api.github.com/repos/Quarta-feira/compressvid/releases/latest"


def release_body(tag):
    return io.BytesIO(json.dumps({"tag_name": tag, "name": f"Release {tag}"}).encode())


class ParseVersionTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(parse_version("1.2.3"), (1, 2, 3))
        self.assertEqual(parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(parse_version("V1.2.3"), (1, 2, 3))
        self.assertEqual(parse_version("1.2"), (1, 2))
        self.assertEqual(parse_version("v2"), (2,))
        self.assertEqual(parse_version("1.2.3-beta"), (1, 2, 3))
        self.assertEqual(parse_version(""), (0,))

    def test_is_newer_version(self):
        self.assertTrue(is_newer_version("1.2.3", "v1.2.4"))
        self.assertTrue(is_newer_version("1.9", "2"))
        self.assertFalse(is_newer_version("v1.2.3", "1.2.3"))
        self.assertFalse(is_newer_version("1.2", "1.2.0"))
        self.assertFalse(is_newer_version("2.0.0", "v1.9.9"))
        self.assertFalse(is_newer_version("1.0.0", "1.0.0-beta"))


class RepoSlugTests(unittest.TestCase):
    def test_slug_from_url(self):
        self.assertEqual(
            updater._slug_from_url("https://github.com/Quarta-feira/compressvid.git"),
            "Quarta-feira/compressvid",
        )
        self.assertEqual(
            updater._slug_from_url("git@github.com:Quarta-feira/compressvid.git"),
            "Quarta-feira/compressvid",
        )
        self.assertEqual(
            updater._slug_from_url("git+https://github.com/acme/fork.git/"),
            "acme/fork",
        )
        self.assertIsNone(updater._slug_from_url("/some/local/path"))
        self.assertIsNone(updater._slug_from_url(""))

    def test_env_override(self):
        with mock.patch.dict(os.environ, {"COMPRESSVID_REPO": "acme/fork"}):
            self.assertEqual(updater.resolve_repo_slug(), "acme/fork")


class FindPathExecutablesTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))
        self.dirs = {}
        for name in ("a", "b", "c"):
            directory = self.root / name
            directory.mkdir()
            self.dirs[name] = directory

    def make_executable(self, name, mode=0o755):
        path = self.dirs[name] / "compressvid"
        path.write_text("#!/bin/sh\n", encoding="utf-8")
        path.chmod(mode)
        return path

    def test_posix_matches_in_path_order_and_dedups_resolved_paths(self):
        first = self.make_executable("a")
        second = self.make_executable("b")
        try:
            (self.dirs["c"] / "compressvid").symlink_to(first)
        except OSError:
            self.skipTest("symlinks not supported")
        path_env = os.pathsep.join(str(self.dirs[name]) for name in ("a", "b", "c"))
        found = find_path_executables(path_env=path_env, platform="linux")
        self.assertEqual(found, [first.resolve(), second.resolve()])

    @unittest.skipIf(sys.platform == "win32", "POSIX executable bit is not enforced on Windows")
    def test_posix_requires_executable_bit(self):
        self.make_executable("a", mode=0o644)
        found = find_path_executables(
            path_env=os.pathsep.join(str(d) for d in self.dirs.values()), platform="linux",
        )
        self.assertEqual(found, [])

    def test_windows_executable_names(self):
        for directory, extension in zip(("a", "b", "c"), ("exe", "cmd", "bat")):
            path = self.dirs[directory] / f"compressvid.{extension}"
            path.write_text("", encoding="utf-8")
        found = find_path_executables(
            path_env=os.pathsep.join(str(self.dirs[name]) for name in ("a", "b", "c")),
            platform="win32",
        )
        self.assertEqual(
            [path.name for path in found],
            ["compressvid.exe", "compressvid.cmd", "compressvid.bat"],
        )
        self.assertEqual(
            [path.parent.name for path in found], ["a", "b", "c"],
        )

    def test_skips_empty_entries_and_missing_directories(self):
        missing = self.root / "missing"
        found = find_path_executables(
            path_env=os.pathsep.join(["", str(missing), ""]), platform="linux",
        )
        self.assertEqual(found, [])


class DetectInstallMethodTests(unittest.TestCase):
    def test_editable_local_checkout(self):
        checkout = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: __import__("shutil").rmtree(checkout, ignore_errors=True))
        direct_url = json.dumps({
            "url": checkout.as_uri(),
            "dir_info": {"editable": True},
        })
        info = detect_install_method(direct_url_json=direct_url)
        self.assertEqual(info.method, "editable_git")
        self.assertEqual(Path(info.origin), checkout)
        self.assertEqual(info.upgrade_command, ["git", "pull", "--ff-only"])

    def test_pep610_vcs_info_adds_git_prefix(self):
        direct_url = json.dumps({
            "url": "https://github.com/Quarta-feira/compressvid.git",
            "vcs_info": {"vcs": "git", "commit_id": "abc123"},
        })
        info = detect_install_method(
            executable="/usr/bin/python3", direct_url_json=direct_url,
        )
        self.assertEqual(info.method, "pip")
        self.assertEqual(info.origin, GIT_URL)
        self.assertEqual(
            info.upgrade_command,
            ["/usr/bin/python3", "-m", "pip", "install", "--upgrade", GIT_URL],
        )

    def test_editable_git_url(self):
        direct_url = json.dumps({"url": GIT_URL, "dir_info": {"editable": True}})
        info = detect_install_method(direct_url_json=direct_url)
        self.assertEqual(info.method, "editable_git")
        self.assertEqual(info.origin, GIT_URL)

    def test_git_url_without_editable_is_pip(self):
        direct_url = json.dumps({"url": GIT_URL, "dir_info": {}})
        info = detect_install_method(
            executable="/usr/bin/python3", direct_url_json=direct_url,
        )
        self.assertEqual(info.method, "pip")
        self.assertEqual(info.origin, GIT_URL)
        self.assertEqual(
            info.upgrade_command,
            ["/usr/bin/python3", "-m", "pip", "install", "--upgrade", GIT_URL],
        )

    def test_uv_archive_zip_uses_reinstall(self):
        archive_url = "https://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip"
        direct_url = json.dumps({"url": archive_url, "archive_info": {}})
        info = detect_install_method(
            executable="C:\\Users\\u\\.local\\share\\uv\\tools\\compressvid\\Scripts\\python.exe",
            direct_url_json=direct_url,
        )
        self.assertEqual(info.method, "uv")
        self.assertEqual(info.origin, archive_url)
        self.assertEqual(info.upgrade_command, ["uv", "tool", "install", "--reinstall", archive_url])

    def test_uv_and_pipx_git_vcs_still_use_upgrade(self):
        direct_url = json.dumps({
            "url": "https://github.com/Quarta-feira/compressvid.git",
            "vcs_info": {"vcs": "git", "commit_id": "abc123"},
        })
        uv_info = detect_install_method(
            executable="/home/u/.local/share/uv/tools/compressvid/bin/python",
            direct_url_json=direct_url,
        )
        pipx_info = detect_install_method(
            executable="/home/u/.local/pipx/venvs/compressvid/bin/python",
            direct_url_json=direct_url,
        )
        self.assertEqual(uv_info.upgrade_command, ["uv", "tool", "upgrade", "compressvid"])
        self.assertEqual(pipx_info.upgrade_command, ["pipx", "upgrade", "compressvid"])

    def test_archive_url_variants_and_pip_force_reinstall(self):
        cases = (
            ("HTTPS://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip?download=1", {}),
            ("https://codeload.github.com/Quarta-feira/compressvid/zip/refs/heads/main", {"archive_info": {}}),
        )
        for url, extra in cases:
            direct_url = json.dumps({"url": url, **extra})
            pip_info = detect_install_method(executable="/usr/bin/python3", direct_url_json=direct_url)
            self.assertEqual(
                pip_info.upgrade_command,
                ["/usr/bin/python3", "-m", "pip", "install", "--upgrade", "--force-reinstall", url],
            )

    def test_pipx_archive_zip_uses_force_install(self):
        archive_url = "https://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip"
        direct_url = json.dumps({"url": archive_url, "archive_info": {}})
        info = detect_install_method(
            executable="/home/u/.local/pipx/venvs/compressvid/bin/python",
            direct_url_json=direct_url,
        )
        self.assertEqual(info.method, "pipx")
        self.assertEqual(info.upgrade_command, ["pipx", "install", "--force", archive_url])

    def test_uv_tool(self):
        with mock.patch.object(updater, "_read_direct_url_json", return_value=None), \
                mock.patch.object(updater, "_distribution_exists", return_value=True):
            info = detect_install_method(
                executable="/home/u/.local/share/uv/tools/compressvid/bin/python",
            )
        self.assertEqual(info.method, "uv")
        self.assertEqual(info.upgrade_command, ["uv", "tool", "upgrade", "compressvid"])

    def test_pipx_venv(self):
        with mock.patch.object(updater, "_read_direct_url_json", return_value=None), \
                mock.patch.object(updater, "_distribution_exists", return_value=True):
            info = detect_install_method(
                executable=r"C:\Users\u\pipx\venvs\compressvid\Scripts\python.exe",
            )
        self.assertEqual(info.method, "pipx")
        self.assertEqual(info.upgrade_command, ["pipx", "upgrade", "compressvid"])

    def test_pip_from_index(self):
        with mock.patch.object(updater, "_read_direct_url_json", return_value=None), \
                mock.patch.object(updater, "_distribution_exists", return_value=True):
            info = detect_install_method(executable="/usr/bin/python3")
        self.assertEqual(info.method, "pip")
        self.assertIsNone(info.origin)
        self.assertEqual(
            info.upgrade_command,
            ["/usr/bin/python3", "-m", "pip", "install", "--upgrade", "compressvid"],
        )

    def test_metadata_is_consulted_when_not_overridden(self):
        direct_url = json.dumps({
            "url": "file:///home/user/src/compressvid",
            "dir_info": {"editable": True},
        })
        with mock.patch.object(updater, "_read_direct_url_json", return_value=direct_url):
            info = detect_install_method()
        self.assertEqual(info.method, "editable_git")

    def test_unparsable_direct_url_falls_back_to_pip(self):
        info = detect_install_method(executable="/usr/bin/python3", direct_url_json="not json")
        self.assertEqual(info.method, "pip")
        self.assertEqual(
            info.upgrade_command,
            ["/usr/bin/python3", "-m", "pip", "install", "--upgrade", "compressvid"],
        )

    def test_unknown_when_not_installed(self):
        with mock.patch.object(updater, "_read_direct_url_json", return_value=None), \
                mock.patch.object(updater, "_distribution_exists", return_value=False):
            info = detect_install_method(executable="/usr/bin/python3")
        self.assertEqual(info.method, "unknown")
        self.assertIsNone(info.upgrade_command)


class GetCacheFileTests(unittest.TestCase):
    def test_posix_xdg_cache_home(self):
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "/tmp/xdg-cache"}):
            self.assertEqual(
                get_cache_file(platform="linux"),
                Path("/tmp/xdg-cache") / "compressvid" / "update_check.json",
            )

    def test_posix_home_fallback(self):
        home = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(home, ignore_errors=True))
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "", "HOME": home, "USERPROFILE": home}):
            self.assertEqual(
                get_cache_file(platform="linux"),
                Path(home) / ".cache" / "compressvid" / "update_check.json",
            )

    def test_windows_localappdata(self):
        base = "C:\\Users\\u\\AppData\\Local"
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": base}):
            self.assertEqual(
                get_cache_file(platform="win32"),
                Path(base) / "compressvid" / "cache" / "update_check.json",
            )

    def test_windows_home_fallback(self):
        home = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(home, ignore_errors=True))
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": "", "HOME": home, "USERPROFILE": home}):
            self.assertEqual(
                get_cache_file(platform="win32"),
                Path(home) / "AppData" / "Local" / "compressvid" / "cache" / "update_check.json",
            )


class CheckForUpdateNetworkTests(unittest.TestCase):
    """Network behavior of check_for_update with the cache disabled."""

    def test_success_reports_newer_version(self):
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")) as urlopen:
            result = check_for_update("1.2.3", repo="Quarta-feira/compressvid")
        self.assertTrue(result.available)
        self.assertEqual(result.latest_version, "v1.2.4")
        self.assertIsNone(result.error)
        self.assertFalse(result.from_cache)
        request = urlopen.call_args[0][0]
        self.assertEqual(request.full_url, LATEST_URL)
        self.assertEqual(request.get_header("User-agent"), "compressvid/1.2.3")
        self.assertEqual(urlopen.call_args.kwargs.get("timeout"), 3.0)

    def test_up_to_date(self):
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.3")):
            result = check_for_update("v1.2.3", repo="Quarta-feira/compressvid")
        self.assertFalse(result.available)
        self.assertEqual(result.latest_version, "v1.2.3")

    def test_offline_is_graceful(self):
        for raised in (urllib.error.URLError("offline"), TimeoutError("timed out")):
            with mock.patch("urllib.request.urlopen", side_effect=raised):
                result = check_for_update("1.2.3", repo="Quarta-feira/compressvid")
            self.assertFalse(result.available)
            self.assertEqual(result.error, "network")

    def test_http_404_and_403(self):
        for code, expected in ((404, "not_found"), (403, "rate_limited"), (500, "http_500")):
            error = urllib.error.HTTPError(LATEST_URL, code, "boom", None, None)
            with mock.patch("urllib.request.urlopen", side_effect=error):
                result = check_for_update("1.2.3", repo="Quarta-feira/compressvid")
            error.close()
            self.assertEqual(result.error, expected)
            self.assertFalse(result.available)

    def test_invalid_or_missing_payload(self):
        for body in (io.BytesIO(b"not json"), io.BytesIO(json.dumps({"message": "empty"}).encode())):
            with mock.patch("urllib.request.urlopen", return_value=body):
                result = check_for_update("1.2.3", repo="Quarta-feira/compressvid")
            self.assertEqual(result.error, "parse")

    def test_repo_env_override(self):
        with mock.patch.dict(os.environ, {"COMPRESSVID_REPO": "acme/fork"}), \
                mock.patch("urllib.request.urlopen", return_value=release_body("v1.0.0")) as urlopen:
            check_for_update("1.2.3")
        request = urlopen.call_args[0][0]
        self.assertIn("repos/acme/fork/releases/latest", request.full_url)


class CheckForUpdateCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.cache_dir, ignore_errors=True))
        env_patch = mock.patch.dict(
            os.environ,
            {"XDG_CACHE_HOME": str(self.cache_dir), "LOCALAPPDATA": str(self.cache_dir)},
        )
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def cache_file(self):
        return get_cache_file()

    def test_success_roundtrip_within_ttl(self):
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")):
            first = check_for_update("1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=1000.0)
        self.assertFalse(first.from_cache)
        self.assertTrue(self.cache_file().exists())
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=AssertionError("network must not be queried"),
        ):
            second = check_for_update(
                "1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=2000.0,
            )
        self.assertTrue(second.from_cache)
        self.assertTrue(second.available)
        self.assertEqual(second.latest_version, "v1.2.4")
        self.assertIsNone(second.error)

    def test_stale_after_ttl_queries_again(self):
        with mock.patch(
            "urllib.request.urlopen", side_effect=lambda *a, **k: release_body("v1.2.4"),
        ):
            check_for_update("1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=1000.0)
            again = check_for_update(
                "1.2.3", repo="Quarta-feira/compressvid", use_cache=True,
                now=1000.0 + 86400 + 1, ttl_seconds=86400,
            )
        self.assertFalse(again.from_cache)
        self.assertTrue(again.available)

    def test_negative_cache_roundtrip(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            first = check_for_update("1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=1000.0)
        self.assertEqual(first.error, "network")
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=AssertionError("network must not be queried"),
        ):
            second = check_for_update(
                "1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=2800.0,
                ttl_seconds=86400, negative_ttl_seconds=3600,
            )
        self.assertTrue(second.from_cache)
        self.assertEqual(second.error, "network")
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")) as urlopen:
            third = check_for_update(
                "1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=1000.0 + 3601,
                ttl_seconds=86400, negative_ttl_seconds=3600,
            )
        self.assertFalse(third.from_cache)
        self.assertTrue(urlopen.called)

    def test_use_cache_false_bypasses_cache_read(self):
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")):
            check_for_update("1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=1000.0)
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")) as urlopen:
            explicit = check_for_update(
                "1.2.3", repo="Quarta-feira/compressvid", use_cache=False, now=2000.0,
            )
        self.assertFalse(explicit.from_cache)
        self.assertTrue(urlopen.called)

    def test_version_change_invalidates_cache(self):
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")):
            check_for_update("1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=1000.0)
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")) as urlopen:
            result = check_for_update("1.3.0", repo="Quarta-feira/compressvid", use_cache=True, now=2000.0)
        self.assertFalse(result.from_cache)
        self.assertTrue(urlopen.called)

    def test_corrupt_cache_falls_back_to_network(self):
        self.cache_file().parent.mkdir(parents=True, exist_ok=True)
        self.cache_file().write_text("{not json", encoding="utf-8")
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")) as urlopen:
            result = check_for_update("1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=1000.0)
        self.assertFalse(result.from_cache)
        self.assertTrue(urlopen.called)

    def test_atomic_write_leaves_no_temp_file(self):
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")):
            check_for_update("1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=1000.0)
        leftovers = [p for p in self.cache_file().parent.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    @unittest.skipIf(
        os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() == 0,
        "requires POSIX permissions and a non-root user",
    )
    def test_read_only_cache_dir_is_silently_ignored(self):
        self.cache_dir.chmod(0o500)
        self.addCleanup(self.cache_dir.chmod, 0o700)
        with mock.patch("urllib.request.urlopen", return_value=release_body("v1.2.4")):
            result = check_for_update(
                "1.2.3", repo="Quarta-feira/compressvid", use_cache=True, now=1000.0,
            )
        self.assertTrue(result.available)


class RunSelfUpdateTests(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(updater, "_read_direct_url_json", return_value=None),
            mock.patch.object(updater, "_distribution_exists", return_value=True),
            mock.patch.object(updater, "find_path_executables", return_value=[]),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def editable_direct_url(self, origin):
        return json.dumps({"url": Path(origin).resolve().as_uri(), "dir_info": {"editable": True}})

    def test_editable_git_clean_tree_pulls(self):
        repo_dir = tempfile.mkdtemp()
        calls = []

        def runner(command):
            calls.append(list(command))
            if command[1] == "status":
                return 0, ""
            return 0, "Already up to date."

        exit_code, lines = run_self_update(
            direct_url_json=self.editable_direct_url(repo_dir), run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(
            calls, [["git", "status", "--porcelain"], ["git", "pull", "--ff-only"]],
        )
        text = "\n".join(lines)
        self.assertIn("compressvid updated successfully.", text)
        self.assertIn("Already up to date.", text)

    def test_editable_git_dirty_tree_refuses(self):
        repo_dir = tempfile.mkdtemp()
        calls = []

        def runner(command):
            calls.append(list(command))
            return 0, " M modified.py"

        exit_code, lines = run_self_update(
            direct_url_json=self.editable_direct_url(repo_dir), run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(calls, [["git", "status", "--porcelain"]])
        text = "\n".join(lines)
        self.assertIn("Refusing to update: the Git working tree has local changes.", text)

    def test_editable_git_unavailable_prints_manual_instructions(self):
        repo_dir = tempfile.mkdtemp()
        calls = []

        def runner(command):
            calls.append(list(command))
            return 128, "fatal: not a git repository"

        exit_code, lines = run_self_update(
            direct_url_json=self.editable_direct_url(repo_dir), run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 1)
        text = "\n".join(lines)
        self.assertIn("Could not run git", text)
        self.assertIn("uv tool upgrade compressvid", text)

    def test_editable_missing_checkout_never_runs_git_in_cwd(self):
        missing = Path(tempfile.mkdtemp()) / "deleted-checkout"
        runner = mock.Mock(side_effect=AssertionError("must not run git in cwd"))
        exit_code, lines = run_self_update(
            direct_url_json=self.editable_direct_url(missing),
            platform="linux", run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 1)
        runner.assert_not_called()
        self.assertIn("Could not run git", "\n".join(lines))

    def test_uv_upgrade(self):
        calls = []

        def runner(command):
            calls.append(list(command))
            return 0, ""

        exit_code, lines = run_self_update(
            executable="/home/u/.local/share/uv/tools/compressvid/bin/python",
            platform="linux", run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(calls, [["uv", "tool", "upgrade", "compressvid"]])
        self.assertIn("Updating compressvid (uv tool)...", "\n".join(lines))

    def test_pipx_upgrade(self):
        calls = []

        def runner(command):
            calls.append(list(command))
            return 0, ""

        exit_code, _ = run_self_update(
            executable="/home/u/.local/pipx/venvs/compressvid/bin/python",
            platform="linux", run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(calls, [["pipx", "upgrade", "compressvid"]])

    def test_pip_upgrade_with_git_source(self):
        calls = []

        def runner(command):
            calls.append(list(command))
            return 0, ""

        exit_code, _ = run_self_update(
            executable="/usr/bin/python3",
            direct_url_json=json.dumps({"url": GIT_URL, "dir_info": {}}),
            platform="linux", run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(
            calls, [["/usr/bin/python3", "-m", "pip", "install", "--upgrade", GIT_URL]],
        )

    def test_upgrade_failure_propagates_exit_code_and_output(self):
        def runner(command):
            return 3, "boom"

        exit_code, lines = run_self_update(
            executable="/usr/bin/python3",
            direct_url_json=json.dumps({"url": GIT_URL, "dir_info": {}}),
            platform="linux", run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 3)
        text = "\n".join(lines)
        self.assertIn("Update failed with exit code 3.", text)
        self.assertIn("boom", text)

    def test_windows_packaged_exe_archive_prints_reinstall_command(self):
        archive_url = "https://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip"
        runner = mock.Mock(side_effect=AssertionError("must not run"))
        exit_code, lines = run_self_update(
            executable="C:\\Users\\u\\.local\\share\\uv\\tools\\compressvid\\Scripts\\python.exe",
            direct_url_json=json.dumps({"url": archive_url, "archive_info": {}}),
            platform="win32", is_python_module=False, run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 0)
        runner.assert_not_called()
        self.assertIn(f"uv tool install --reinstall {archive_url}", "\n".join(lines))

    def test_windows_packaged_exe_never_self_overwrites(self):
        runner = mock.Mock(side_effect=AssertionError("must not run"))
        exit_code, lines = run_self_update(
            executable="C:\\Users\\u\\.local\\share\\uv\\tools\\compressvid\\Scripts\\python.exe",
            platform="win32", is_python_module=False, run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 0)
        runner.assert_not_called()
        text = "\n".join(lines)
        self.assertIn("skipped to avoid file lock errors", text)
        self.assertIn("uv tool upgrade compressvid", text)

    def test_windows_python_module_invocation_runs_upgrade(self):
        calls = []

        def runner(command):
            calls.append(list(command))
            return 0, ""

        exit_code, _ = run_self_update(
            executable="C:\\Users\\u\\.local\\share\\uv\\tools\\compressvid\\Scripts\\python.exe",
            platform="win32", is_python_module=True, run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(calls, [["uv", "tool", "upgrade", "compressvid"]])

    def test_windows_editable_install_still_pulls_git(self):
        repo_dir = tempfile.mkdtemp()
        calls = []

        def runner(command):
            calls.append(list(command))
            return 0, ""

        exit_code, _ = run_self_update(
            direct_url_json=self.editable_direct_url(repo_dir),
            platform="win32", run_command=runner, lang="en",
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(
            calls, [["git", "status", "--porcelain"], ["git", "pull", "--ff-only"]],
        )

    def test_unknown_install_prints_manual_instructions(self):
        with mock.patch.object(updater, "_distribution_exists", return_value=False):
            exit_code, lines = run_self_update(
                executable="/usr/bin/python3", platform="linux", run_command=mock.Mock(), lang="en",
            )
        self.assertEqual(exit_code, 1)
        text = "\n".join(lines)
        self.assertIn("Could not detect how compressvid was installed.", text)
        self.assertIn("uv tool upgrade compressvid", text)
        self.assertIn("pipx upgrade compressvid", text)
        self.assertIn("python -m pip install --upgrade compressvid", text)

    def test_warns_about_duplicate_path_installations(self):
        duplicates = [Path("/opt/a/compressvid"), Path("/opt/b/compressvid")]
        with mock.patch.object(updater, "find_path_executables", return_value=duplicates):
            _, lines = run_self_update(
                executable="/home/u/.local/share/uv/tools/compressvid/bin/python",
                platform="linux", run_command=lambda command: (0, ""), lang="en",
            )
        text = "\n".join(lines)
        self.assertIn("Warning: multiple compressvid executables found on PATH:", text)
        self.assertIn(f"active: {duplicates[0]}", text)
        self.assertIn(f"redundant: {duplicates[1]}", text)

    def test_portuguese_messages(self):
        duplicates = [Path("/opt/a/compressvid"), Path("/opt/b/compressvid")]
        with mock.patch.object(updater, "find_path_executables", return_value=duplicates):
            _, lines = run_self_update(
                executable="/home/u/.local/share/uv/tools/compressvid/bin/python",
                platform="linux", run_command=lambda command: (0, ""), lang="pt",
            )
        text = "\n".join(lines)
        self.assertIn("Aviso: varios executaveis compressvid encontrados no PATH:", text)
        self.assertIn("compressvid atualizado com sucesso.", text)


class FormattingTests(unittest.TestCase):
    def test_version_output(self):
        lines = format_version_output(
            "1.2.3", install_info=InstallInfo("uv"), path_executables=[], lang="en",
        )
        self.assertEqual(lines, ["compressvid 1.2.3", "Install method: uv tool"])

    def test_version_output_with_origin_and_duplicates(self):
        duplicates = [Path("/opt/a/compressvid"), Path("/opt/b/compressvid")]
        lines = format_version_output(
            "1.2.3",
            install_info=InstallInfo("editable_git", "/home/u/src/compressvid"),
            path_executables=duplicates,
            lang="en",
        )
        text = "\n".join(lines)
        self.assertIn("Install method: editable Git checkout", text)
        self.assertIn("Install source: /home/u/src/compressvid", text)
        self.assertIn(f"active: {duplicates[0]}", text)
        self.assertIn(f"redundant: {duplicates[1]}", text)

    def test_check_update_output(self):
        available = UpdateCheckResult("1.2.3", "Quarta-feira/compressvid", "v1.2.4", True)
        self.assertEqual(
            format_check_update_output(available, lang="en"),
            ["New version available: v1.2.4 (current: 1.2.3).",
             "Run 'compressvid --update' to upgrade."],
        )
        up_to_date = UpdateCheckResult("1.2.3", "Quarta-feira/compressvid", "v1.2.3", False)
        self.assertEqual(
            format_check_update_output(up_to_date, lang="en"),
            ["compressvid 1.2.3 is up to date."],
        )
        failed = UpdateCheckResult("1.2.3", "Quarta-feira/compressvid", error="network")
        self.assertEqual(
            format_check_update_output(failed, lang="en"),
            ["Update check failed: network unreachable."],
        )
        http = UpdateCheckResult("1.2.3", "Quarta-feira/compressvid", error="http_500")
        self.assertEqual(
            format_check_update_output(http, lang="pt"),
            ["Falha na verificacao de atualizacao: erro HTTP 500."],
        )

    def test_post_run_notice(self):
        available = UpdateCheckResult("1.2.3", "Quarta-feira/compressvid", "v1.2.4", True)
        self.assertEqual(len(format_post_run_update_notice(available, lang="pt")), 2)
        self.assertIn(
            "Nova versao disponivel: v1.2.4 (atual: 1.2.3).",
            "\n".join(format_post_run_update_notice(available, lang="pt")),
        )
        up_to_date = UpdateCheckResult("1.2.3", "Quarta-feira/compressvid", "v1.2.3", False)
        self.assertEqual(format_post_run_update_notice(up_to_date), [])
        failed = UpdateCheckResult("1.2.3", "Quarta-feira/compressvid", error="network")
        self.assertEqual(format_post_run_update_notice(failed), [])


if __name__ == "__main__":
    unittest.main()

import io
import struct
import subprocess
import tempfile
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from compressvid.faststart import (
    apply_faststart_fallback,
    atomic_replace_with_retry,
    get_copied_stream_hashes,
    handle_rejected_faststart,
    validate_copied_layout,
    validate_faststart_copy,
)
from compressvid.policy import is_file_faststart, is_mp4_faststart_stream, read_mp4_atom


def box(kind, payload=b""):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


class Mp4AtomTests(unittest.TestCase):
    def test_reads_normal_extended_and_to_eof_headers(self):
        for data, size, header in (
            (box(b"moov", b"xyz"), 11, 8),
            (struct.pack(">I4sq", 1, b"moov", 16), 16, 16),
            (struct.pack(">I4s", 0, b"moov") + b"xyz", 11, 8),
            (struct.pack(">I4s", 2**31, b"moov"), 2**31, 8),
        ):
            with self.subTest(data=data):
                stream = io.BytesIO(b"prefix" + data)
                stream.seek(6)
                self.assertEqual(read_mp4_atom(stream), {"kind": "moov", "size": size, "header": header})
                self.assertEqual(stream.tell(), 6 + header)

    def test_reads_only_headers_and_finds_moov_before_mdat(self):
        stream = io.BytesIO(box(b"free", b"x" * 1000) + box(b"moov") + box(b"mdat"))
        stream.seek(500)
        with patch.object(stream, "read", wraps=stream.read) as read:
            self.assertTrue(is_mp4_faststart_stream(stream))
        self.assertEqual([call.args for call in read.call_args_list], [(8,), (8,)])

    def test_rejects_incomplete_malformed_or_late_moov(self):
        for data in (
            b"", b"abc", box(b"ftyp"), box(b"mdat", box(b"moov")), box(b"mdat") + box(b"moov"),
            struct.pack(">I4s", 80, b"moov"), struct.pack(">I4s", 4, b"moov"),
            struct.pack(">I4s", 1, b"moov") + b"half", struct.pack(">I4sq", 1, b"moov", -1),
            struct.pack(">I4sq", 1, b"moov", 15), struct.pack(">I4sq", 1, b"moov", 17),
            struct.pack(">I4s", 0, b"free") + box(b"moov"),
        ):
            with self.subTest(data=data):
                self.assertFalse(is_mp4_faststart_stream(io.BytesIO(data)))
        self.assertIsNone(read_mp4_atom(io.BytesIO(b"abc")))

    def test_closes_file_even_when_atom_parsing_fails(self):
        stream = io.BytesIO(b"abc")
        with patch.object(Path, "open", return_value=stream) as open_file:
            self.assertFalse(is_file_faststart(Path("broken.mp4")))
        open_file.assert_called_once_with("rb")
        self.assertTrue(stream.closed)


class FaststartTests(unittest.TestCase):
    def setUp(self):
        self.source_snapshot = {
            "format": {"duration": "2.1"},
            "streams": [
                {"codec_type": "video", "codec_name": "hevc", "profile": "Main", "width": 320,
                 "height": 180, "pix_fmt": "yuv420p"},
                {"codec_type": "audio", "codec_name": "aac", "profile": "LC", "channels": 2,
                 "sample_rate": "48000"},
            ],
        }
        self.ratio = Decimal("1.10")
        self.source_bytes = box(b"mdat", b"x" * 84) + box(b"moov")
        self.copy_bytes = box(b"moov") + box(b"mdat", b"x" * 94)
        self.hashes = ["0,v,SHA256=picture", "1,a,SHA256=sound"]
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.source = Path(workspace.name) / "source clip.MP4"
        self.source.write_bytes(self.source_bytes)

    @patch("compressvid.faststart.subprocess.run")
    def test_streamhash_command_preserves_order_and_checks_exit_code(self, run):
        lines = ["#hash: SHA256", *self.hashes]
        run.return_value = subprocess.CompletedProcess([], 0, "\r\n".join(lines) + "\r\n")
        self.assertEqual(get_copied_stream_hashes("ffmpeg", self.source), lines)
        self.assertEqual(run.call_args.args[0], [
            "ffmpeg", "-v", "error", "-i", str(self.source), "-map", "0", "-c", "copy",
            "-f", "streamhash", "-hash", "sha256", "-",
        ])
        for exit_code, output in ((0, ""), (0, "\n"), (0, "#hash: SHA256\n"), (1, self.hashes[0])):
            with self.subTest(exit_code=exit_code, output=output):
                run.return_value = subprocess.CompletedProcess([], exit_code, output)
                with self.assertRaises(RuntimeError):
                    get_copied_stream_hashes("ffmpeg", self.source)

    def test_layout_accepts_unchanged_properties_and_duration_boundary(self):
        copy = deepcopy(self.source_snapshot)
        copy["format"]["duration"] = "2.6"
        copy["streams"][0]["width"] = "320"
        copy["streams"][1]["bit_rate"] = "160000"
        validate_copied_layout(self.source_snapshot, copy)
        copy["format"]["duration"] = "2.6001"
        with self.assertRaisesRegex(ValueError, "Duration"):
            validate_copied_layout(self.source_snapshot, copy)

    def test_layout_rejects_stream_count_and_any_of_eight_properties(self):
        copy = deepcopy(self.source_snapshot)
        copy["streams"].pop()
        with self.assertRaisesRegex(ValueError, "copied streams"):
            validate_copied_layout(self.source_snapshot, copy)
        for key, value in (
            ("codec_type", "subtitle"), ("codec_name", "vp9"), ("profile", "High"), ("width", 322),
            ("height", 182), ("pix_fmt", "yuv444p"), ("channels", 1), ("sample_rate", "44100"),
        ):
            with self.subTest(key=key):
                copy = deepcopy(self.source_snapshot)
                index = int(key in ("channels", "sample_rate"))
                copy["streams"][index][key] = value
                with self.assertRaisesRegex(ValueError, key):
                    validate_copied_layout(self.source_snapshot, copy)

    @patch("compressvid.faststart.get_copied_stream_hashes")
    @patch("compressvid.faststart.probe_batch_snapshot")
    def test_validation_requires_faststart_size_limit_and_identical_hashes(self, probe, hashes):
        probe.return_value = self.source_snapshot
        hashes.return_value = self.hashes
        copy = self.source.with_suffix(".faststart.part")
        copy.write_bytes(self.copy_bytes)
        validate_faststart_copy("ffmpeg", "ffprobe", self.source_snapshot, self.source, copy, self.ratio)
        for contents, error in ((self.source_bytes, "moov before mdat"), (self.copy_bytes + b"!", "exceeds")):
            with self.subTest(error=error):
                hashes.reset_mock()
                copy.write_bytes(contents)
                with self.assertRaisesRegex(ValueError, error):
                    validate_faststart_copy("ffmpeg", "ffprobe", self.source_snapshot, self.source, copy, self.ratio)
                hashes.assert_not_called()
        copy.write_bytes(self.copy_bytes)
        hashes.side_effect = [self.hashes, list(reversed(self.hashes))]
        with self.assertRaisesRegex(ValueError, "hashes.*differ"):
            validate_faststart_copy("ffmpeg", "ffprobe", self.source_snapshot, self.source, copy, self.ratio)

    @patch("compressvid.faststart.get_copied_stream_hashes")
    @patch("compressvid.faststart.probe_batch_snapshot")
    @patch("compressvid.faststart.subprocess.run")
    def test_applies_only_valid_copy_and_cleans_part(self, run, probe, hashes):
        probe.return_value = self.source_snapshot
        hashes.return_value = self.hashes

        def remux(args, **kwargs):
            part = Path(args[-1])
            self.assertEqual(part.parent, self.source.parent)
            self.assertTrue(part.name.endswith(".faststart.part"))
            self.assertEqual(args[:-1], [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(self.source), "-map", "0",
                "-c", "copy", "-map_metadata", "0", "-map_chapters", "0", "-movflags", "+faststart",
                "-f", "mp4", "-n",
            ])
            part.write_bytes(self.copy_bytes)
            return subprocess.CompletedProcess(args, 0, "", "")

        run.side_effect = remux
        warning = Mock()
        self.assertTrue(apply_faststart_fallback("ffmpeg", "ffprobe", self.source_snapshot, self.source,
                                                self.ratio, warning))
        self.assertEqual(self.source.read_bytes(), self.copy_bytes)
        self.assertTrue(is_file_faststart(self.source))
        self.assertEqual(list(self.source.parent.glob("*.part")), [])
        warning.assert_not_called()

    @patch("compressvid.faststart.atomic_replace_with_retry")
    @patch("compressvid.faststart.get_copied_stream_hashes")
    @patch("compressvid.faststart.probe_batch_snapshot")
    @patch("compressvid.faststart.subprocess.run")
    def test_failures_preserve_source_and_clean_unique_parts(self, run, probe, hashes, replace):
        probe.return_value = self.source_snapshot
        parts = set()

        for failure in ("remux", "hash", "replace", "interrupt"):
            with self.subTest(failure=failure):
                def remux(args, **kwargs):
                    part = Path(args[-1])
                    self.assertNotIn(part, parts)
                    parts.add(part)
                    part.write_bytes(self.copy_bytes)
                    if failure == "interrupt":
                        raise KeyboardInterrupt
                    return subprocess.CompletedProcess(args, int(failure == "remux"), "", "remux error")

                run.side_effect = remux
                hashes.side_effect = [self.hashes, [] if failure == "hash" else self.hashes]
                replace.reset_mock()
                replace.side_effect = PermissionError("locked") if failure == "replace" else None
                warning = Mock()
                args = ("ffmpeg", "ffprobe", self.source_snapshot, self.source, self.ratio, warning)
                if failure == "interrupt":
                    with self.assertRaises(KeyboardInterrupt):
                        apply_faststart_fallback(*args)
                    warning.assert_not_called()
                else:
                    self.assertFalse(apply_faststart_fallback(*args))
                    warning.assert_called_once()
                self.assertEqual(replace.call_count, int(failure == "replace"))
                self.assertEqual(self.source.read_bytes(), self.source_bytes)
                self.assertEqual(list(self.source.parent.glob("*.part")), [])

    @patch("compressvid.faststart.apply_faststart_fallback")
    def test_rejected_sources_only_remux_mp4_when_needed(self, apply):
        args = ("ffmpeg", "ffprobe", self.source_snapshot)
        self.assertEqual(handle_rejected_faststart(*args, self.source, True, self.ratio), "existing")
        for extension in (".mkv", ".m4v", ".M4V"):
            with self.subTest(extension=extension):
                self.assertEqual(handle_rejected_faststart(*args, self.source.with_suffix(extension), False,
                                                           self.ratio), "not_applicable")
        apply.assert_not_called()
        for succeeds, status in ((True, "applied"), (False, "error")):
            apply.return_value = succeeds
            self.assertEqual(handle_rejected_faststart(*args, self.source, False, self.ratio), status)


class AtomicReplaceTests(unittest.TestCase):
    @patch("compressvid.fs_ops.time.sleep")
    @patch("compressvid.fs_ops.os.replace")
    def test_retries_permission_errors_on_windows_and_wsl(self, replace, sleep):
        for os_name, release in (("nt", "11"), ("posix", "5.15.167.4-microsoft-standard-WSL2")):
            with self.subTest(os_name=os_name, release=release):
                source, destination = Path("part"), Path("destination")
                replace.reset_mock()
                sleep.reset_mock()
                replace.side_effect = [PermissionError, PermissionError, None]
                with (patch("compressvid.fs_ops.os.name", os_name),
                      patch("compressvid.fs_ops.platform.release", return_value=release)):
                    atomic_replace_with_retry(source, destination, retries=2, delay_seconds=0.25)
                self.assertEqual(replace.call_count, 3)
                self.assertEqual([call.args for call in sleep.call_args_list], [(0.25,), (0.25,)])

    @patch("compressvid.fs_ops.time.sleep")
    @patch("compressvid.fs_ops.os.replace")
    def test_retry_limit_and_other_os_errors(self, replace, sleep):
        source, destination = Path("part"), Path("destination")
        for os_name, error, attempts in (("nt", PermissionError, 4), ("nt", OSError, 1),
                                         ("posix", PermissionError, 1)):
            with self.subTest(os_name=os_name, error=error):
                replace.reset_mock()
                sleep.reset_mock()
                replace.side_effect = error
                with (patch("compressvid.fs_ops.os.name", os_name),
                      patch("compressvid.fs_ops.platform.release", return_value="generic")):
                    with self.assertRaises(error):
                        atomic_replace_with_retry(source, destination)
                self.assertEqual(replace.call_count, attempts)
                self.assertEqual(sleep.call_count, attempts - 1)

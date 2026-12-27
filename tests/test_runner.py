import errno
import os
import shutil
import signal
import subprocess
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from compressvid.fs_ops import move_no_replace
from compressvid.runner import RunConfig, discover_video_files, run_batch


def snapshot(height=180, *, audio=True, container="mp4"):
    streams = [
        {
            "codec_type": "video", "codec_name": "h264", "profile": "High", "level": 41,
            "pix_fmt": "yuv420p", "width": 320, "height": height, "sample_aspect_ratio": "1:1",
        },
    ]
    if audio:
        streams.append({
            "codec_type": "audio", "codec_name": "aac", "profile": "LC", "bit_rate": "96000",
            "channels": 2, "sample_rate": "48000",
        })
    return {"streams": streams, "format": {"format_name": container, "duration": "2"}}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.out = StringIO()
        self.err = StringIO()

    def make_file(self, relative, contents=b"\x00\x00\x00\x08moov" + b"x" * 92):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        return path

    def batch(self, **options):
        return run_batch(
            RunConfig(self.root, lang="en", **options), ffmpeg_cmd="ffmpeg", ffprobe_cmd="ffprobe",
            stdout=self.out, stderr=self.err,
        )

    def mock_media(self, source_snapshot=None, result_snapshot=None, *, gpu=False, decode=0):
        source_snapshot = source_snapshot or snapshot()
        result_snapshot = result_snapshot or snapshot()
        commands = []

        def probe(_command, path):
            return result_snapshot if path.suffix == ".part" else source_snapshot

        def ffmpeg(_batch, args, *, capture=False):
            commands.append(args)
            if capture:
                return 0, " V....D h264_nvenc NVIDIA H.264" if gpu else " V....D libx264 H.264"
            if "-xerror" in args:
                return decode, ""
            Path(args[-1]).write_bytes(b"\x00\x00\x00\x08moov")
            return (1 if "h264_nvenc" in args else 0), ""

        probe_patch = patch("compressvid.runner.probe_batch_snapshot", side_effect=probe)
        command_patch = patch("compressvid.runner._Batch.run_ffmpeg", autospec=True, side_effect=ffmpeg)
        self.addCleanup(probe_patch.stop)
        self.addCleanup(command_patch.stop)
        return probe_patch.start(), command_patch.start(), commands

    def test_discovery_orders_supported_files_and_only_prunes_root_original(self):
        paths = ["z.MP4", "sub/original/a.MOV", "a.MkV", "sub/m.AVI", "original/hidden.mp4"]
        for name in paths + ["not-a-video.MP3", ".mp4", "sub/.mov", "clip.mp4.part"]:
            self.make_file(name)
        (self.root / "directory.webm").mkdir()
        if os.name != "nt":
            paths.append("ORIGINAL/upper.m4v")
            self.make_file(paths[-1])
        self.assertEqual(
            [path.relative_to(self.root).as_posix() for path in discover_video_files(self.root, True)],
            sorted(set(paths) - {"original/hidden.mp4"}),
        )
        self.assertEqual([path.name for path in discover_video_files(self.root, False)], ["a.MkV", "z.MP4"])

    def test_reuses_source_probe_to_select_audio(self):
        source = self.make_file("sample.MP4")
        probe, _, commands = self.mock_media()
        result = self.batch()
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.counts.accepted, 1)
        self.assertEqual([call.args[1] for call in probe.call_args_list][0], source)
        self.assertEqual(probe.call_count, 2)
        self.assertEqual(probe.call_args.args[1].suffix, ".part")
        audio_index = commands[0].index("-c:a")
        self.assertEqual(commands[0][audio_index + 1], "copy")
        self.assertTrue((self.root / "sample-180p-optimized.mp4").is_file())

    def test_dry_run_checks_sources_and_leaves_all_files_untouched(self):
        self.make_file("ready.mp4")
        self.make_file("needs.MOV")
        self.make_file("done-180P-OPTIMIZED.MP4")
        self.make_file("preserved-180P-SKIP-SIZE.mp4")
        self.make_file("legacy_360p.mp4")
        self.make_file("legacy_360p-720p-optimized.mp4")
        self.make_file("planned_360p.mp4")
        self.make_file("planned-180p-optimized.mp4")
        before = {path.name: path.read_bytes() for path in self.root.iterdir()}
        probe, ffmpeg, _ = self.mock_media()
        result = self.batch(dry_run=True, use_gpu=True, delete_original=True)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.counts.existing_skipped, 2)
        self.assertEqual(result.counts.rejected_skipped, 1)
        self.assertEqual(result.counts.optimized_skipped, 3)
        self.assertEqual(probe.call_count, 3)
        ffmpeg.assert_not_called()
        self.assertIn("Already ready:", self.out.getvalue())
        self.assertIn("Would encode:", self.out.getvalue())
        self.assertIn("This run: 8 files, 0 converted, 6 ignored.", self.out.getvalue())
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.root.iterdir()})

    def test_quiet_and_verbose(self):
        self.make_file("one.mp4")
        _, _, commands = self.mock_media()
        self.assertEqual(self.batch(quiet=True).exit_code, 0)
        self.assertNotIn("Processing:", self.out.getvalue())
        self.assertIn("This run:", self.out.getvalue())
        self.assertEqual(commands[0][commands[0].index("-loglevel") + 1], "error")
        self.assertNotIn("-stats", commands[0])

        self.make_file("two.mp4")
        self.assertEqual(self.batch(verbose=True).exit_code, 0)
        self.assertIn("Processing:", self.out.getvalue())
        self.assertEqual(commands[-1][commands[-1].index("-loglevel") + 1], "info")

    def test_unavailable_gpu_warns_and_uses_cpu(self):
        self.make_file("sample.mp4")
        _, _, commands = self.mock_media()
        self.assertEqual(self.batch(use_gpu=True, quiet=True).exit_code, 0)
        self.assertEqual(commands[0], ["-hide_banner", "-encoders"])
        self.assertIn("libx264", commands[1])
        self.assertIn("did not report h264_nvenc", self.err.getvalue())

    def test_nvenc_encoding_failure_falls_back_to_cpu(self):
        self.make_file("sample.mp4")
        _, _, commands = self.mock_media(gpu=True)
        result = self.batch(use_gpu=True, gpu_cq_offset=40)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.counts.accepted, 1)
        self.assertIn("h264_nvenc", commands[1])
        self.assertEqual(commands[1][commands[1].index("-cq") + 1], "51")
        self.assertEqual(commands[1][-1], commands[2][-1])
        self.assertIn("libx264", commands[2])
        self.assertIn("Retrying on CPU", self.err.getvalue())

    def test_refuses_to_overwrite_existing_actual_height_destination(self):
        source = self.make_file("sample.mp4")
        final = self.make_file("sample-178p-optimized.mp4", b"prior output")
        self.mock_media(result_snapshot=snapshot(178))
        result = self.batch(delete_original=True)
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.counts.validation_errors, 1)
        self.assertEqual(final.read_bytes(), b"prior output")
        self.assertTrue(source.exists())
        self.assertEqual(list(self.root.glob("*.part")), [])

    def test_move_original_preserves_relative_directory_and_raw_stem_on_exdev(self):
        source = self.make_file("sub/sample_360p.MP4")
        previous = self.make_file("original/sub/sample_360p.MP4", b"previous backup")
        original_bytes = source.read_bytes()
        self.mock_media()

        def move(src, dst):
            if src == source:
                raise OSError(errno.EXDEV, "Cross-device link")
            return move_no_replace(src, dst)

        with patch("compressvid.fs_ops.move_no_replace", side_effect=move), patch(
            "compressvid.fs_ops.shutil.move", wraps=shutil.move,
        ) as fallback:
            result = self.batch(recurse=True, move_original=True)
        backup = previous.with_name("sample_360p (1).MP4")
        fallback.assert_called_once_with(source, backup)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.counts.moved, 1)
        self.assertFalse(source.exists())
        self.assertEqual(previous.read_bytes(), b"previous backup")
        self.assertEqual(backup.read_bytes(), original_bytes)

    def test_delete_original_checks_full_decode_before_promoting(self):
        source = self.make_file("sample.mp4")
        _, _, commands = self.mock_media(decode=1)
        result = self.batch(delete_original=True)
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.counts.validation_errors, 1)
        self.assertEqual(commands[-1], ["-v", "error", "-xerror", "-i", commands[0][-1], "-f", "null", "-"])
        self.assertTrue(source.exists())
        self.assertFalse((self.root / "sample-180p-optimized.mp4").exists())

    def test_successful_full_decode_allows_original_deletion(self):
        source = self.make_file("sample.mp4")
        original_size = source.stat().st_size
        _, _, commands = self.mock_media()
        result = self.batch(delete_original=True)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.counts.removed, 1)
        self.assertEqual(result.counts.removed_bytes, original_size)
        self.assertIn("-xerror", commands[-1])
        self.assertFalse(source.exists())
        self.assertTrue((self.root / "sample-180p-optimized.mp4").is_file())

    def test_prerequisites_are_checked_even_for_dry_run(self):
        for missing in ("ffmpeg", "ffprobe"):
            with self.subTest(missing=missing), patch(
                "compressvid.runner.shutil.which", side_effect=lambda command: None if command == missing else command,
            ):
                result = run_batch(RunConfig(self.root, dry_run=True, lang="en"), stdout=self.out, stderr=self.err)
                self.assertEqual(result.exit_code, 1)
                self.assertIn(f"{missing} was not found on PATH", self.err.getvalue())
        result = run_batch(RunConfig(self.root / "absent"), stdout=self.out, stderr=self.err)
        self.assertEqual(result.exit_code, 1)

    def test_probe_failure_counts_and_returns_processing_error(self):
        source = self.make_file("broken.mp4")
        with patch("compressvid.runner.probe_batch_snapshot", side_effect=ValueError("bad source")):
            result = self.batch()
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.counts.source_errors, 1)
        self.assertIn("bad source", self.err.getvalue())
        self.assertTrue(source.exists())

    def test_signal_stops_child_before_removing_part_and_restores_handlers(self):
        source = self.make_file("sample.mp4")
        signals = [signal.SIGINT] + ([signal.SIGTERM] if os.name == "posix" else [])
        for signum in signals:
            with self.subTest(signal=signum):
                events = []
                previous = signal.getsignal(signum)

                class Child:
                    stdout = stderr = None

                    def __init__(child, args, **_kwargs):
                        child.part = Path(args[-1])
                        child.part.touch()

                    def communicate(child):
                        signal.raise_signal(signum)
                        raise AssertionError("The signal handler should interrupt communication")

                    def poll(child):
                        return None

                    def terminate(child):
                        events.append("terminate")

                    def kill(child):
                        events.append("kill")

                    def wait(child, timeout=None):
                        self.assertTrue(child.part.exists())
                        events.append(("wait", timeout))
                        if timeout is not None:
                            raise subprocess.TimeoutExpired("ffmpeg", timeout)

                with patch("compressvid.runner.probe_batch_snapshot", return_value=snapshot()), patch(
                    "compressvid.runner.subprocess.Popen", Child,
                ):
                    result = self.batch(delete_original=True)
                self.assertEqual(events, ["terminate", ("wait", 5), "kill", ("wait", None)])
                self.assertEqual(result.exit_code, 128 + signum)
                self.assertEqual(result.interrupted_signal, signum)
                self.assertEqual(signal.getsignal(signum), previous)
                self.assertTrue(source.exists())
                self.assertEqual(list(self.root.glob("*.part")), [])


if __name__ == "__main__":
    unittest.main()

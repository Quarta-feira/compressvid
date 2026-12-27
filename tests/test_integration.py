import hashlib
import shutil
import subprocess
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from compressvid.faststart import get_copied_stream_hashes
from compressvid.policy import (
    is_file_faststart, probe_batch_snapshot, probe_snapshot, validate_converted_snapshot,
)
from compressvid.runner import RunConfig, run_batch


FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not available")
class CompressionIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def ffmpeg(self, *args):
        process = subprocess.run(
            [FFMPEG, "-v", "error", *map(str, args)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        return process.stdout

    def batch(self, directory, **options):
        out, err = StringIO(), StringIO()
        result = run_batch(
            RunConfig(directory, lang="en", **options), ffmpeg_cmd=FFMPEG, ffprobe_cmd=FFPROBE,
            stdout=out, stderr=err,
        )
        self.assertEqual(result.exit_code, 0, out.getvalue() + err.getvalue())
        return result.counts, out.getvalue()

    def test_batch_probe_retains_rotation_without_copying_tags(self) -> None:
        source = self.root / "source.mp4"
        rotated = self.root / "rotated.mp4"
        self.ffmpeg("-f", "lavfi", "-i", "color=size=64x32", "-frames:v", "1", source)
        # Older FFmpeg releases set rotation via stream metadata.
        if "display_rotation" in self.ffmpeg("-h", "full"):
            rotation = ["-display_rotation", "90", "-i", source]
        else:
            rotation = ["-i", source, "-metadata:s:v:0", "rotate=90"]
        self.ffmpeg(*rotation, "-c", "copy", "-metadata", "title=example", rotated)
        full = probe_snapshot(FFPROBE, rotated)
        batch = probe_batch_snapshot(FFPROBE, rotated)
        self.assertEqual(full["format"]["tags"]["title"], "example")
        self.assertNotIn("tags", batch["format"])
        self.assertEqual(abs(batch["streams"][0]["side_data_list"][0]["rotation"]), 90)

    def test_audio_range_scaling_and_idempotency(self):
        stereo = ["-c:a", "aac", "-b:a", "96k", "-ac", "2", "-ar", "48000"]
        mono = ["-c:a", "aac", "-b:a", "64k", "-ac", "1", "-ar", "44100"]
        high_bitrate = ["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000"]
        cases = [
            ("aac-copy-cpu", stereo, True, False, False, "sample", "320x180", 720, 180),
            ("aac-copy-mono", mono, True, False, False, "sample", "320x180", 720, 180),
            ("aac-reencode", high_bitrate, False, False, False, "sample", "320x180", 720, 180),
            ("no-audio", ["-an"], False, False, False, "sample", "320x180", 720, 180),
            ("aac-copy-gpu", stereo, True, True, False, "sample", "320x180", 720, 180),
            ("full-range-cpu", ["-an"], False, False, True, "sample", "320x180", 720, 180),
            ("full-range-gpu", ["-an"], False, True, True, "sample", "320x180", 720, 180),
            ("named-height-cpu", ["-an"], False, False, False, "clip_1080p-720p", "1280x720", 719, 718),
            ("named-vertical-gpu", ["-an"], False, True, False, "clip_720p", "180x320", 180, 180),
        ]
        for name, audio, copy, gpu, full_range, stem, geometry, limit, height in cases:
            with self.subTest(case=name):
                directory = self.root / name
                directory.mkdir()
                source = directory / f"{stem}.mp4"
                title = "clip" if stem.startswith("clip_") else stem
                output = directory / f"{title}-{height}p-optimized.mp4"
                color = ["-color_range", "pc"] if full_range else []
                self.ffmpeg(
                    "-f", "lavfi", "-i", f"testsrc2=size={geometry}:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000",
                    "-t", "2", "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p",
                    *audio, *color, source,
                )
                counts, _log = self.batch(directory, use_gpu=gpu, max_height=limit)
                self.assertEqual(counts.accepted, 1)
                self.assertTrue(output.is_file())
                source_snapshot = probe_snapshot(FFPROBE, source)
                encoded = probe_snapshot(FFPROBE, output)
                validate_converted_snapshot(source_snapshot, encoded, limit)
                video = next(stream for stream in encoded["streams"] if stream["codec_type"] == "video")
                self.assertEqual(video["height"], height)

                if copy or name == "aac-reencode":
                    audio_hash = ["-map", "0:a:0", "-c:a", "copy", "-f", "hash", "-"]
                    original_hash = self.ffmpeg("-i", source, *audio_hash)
                    output_hash = self.ffmpeg("-i", output, *audio_hash)
                    if copy:
                        self.assertEqual(original_hash, output_hash)
                    else:
                        self.assertNotEqual(original_hash, output_hash)
                if full_range:
                    self.assertEqual(video["color_range"], "pc")
                self.ffmpeg("-xerror", "-i", output, "-f", "null", "-")
                self.assertTrue(is_file_faststart(output))
                self.assertEqual(list(directory.glob("*.part")), [])

                if title == "clip":
                    original_output_hash = hashlib.sha256(output.read_bytes()).digest()
                    repeat, log = self.batch(directory, use_gpu=gpu, max_height=limit)
                    self.assertEqual(repeat.existing_skipped, 1)
                    self.assertEqual(repeat.optimized_skipped, 1)
                    self.assertNotIn("Processing:", log)
                    self.assertEqual(original_output_hash, hashlib.sha256(output.read_bytes()).digest())

    def test_size_and_savings_rejections_preserve_streams(self):
        cases = [
            ("size", 40, 1, False, "delete_original"),
            ("size-audio", 40, 1, False, "move_original"),
            ("size-ready", 40, 1, True, "delete_original"),
            ("ok", 23, 23, True, "move_original"),
        ]
        for name, fixture_crf, encode_crf, faststart, action in cases:
            with self.subTest(case=name):
                directory = self.root / name
                directory.mkdir()
                source = directory / "guard.mp4"
                reason = "ok" if name == "ok" else "size"
                rejected = directory / f"guard-180p-skip-{reason}.mp4"
                fixture = "color=c=blue:size=320x180:rate=30" if name == "ok" else "testsrc2=size=320x180:rate=30"
                arguments = ["-f", "lavfi", "-i", fixture]
                audio = ["-an"]
                if name == "size-audio":
                    arguments.extend(["-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000"])
                    audio = [
                        "-map", "0:v", "-map", "1:a", "-map", "1:a", "-c:a", "aac", "-b:a", "96k",
                        "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=por",
                    ]
                self.ffmpeg(
                    *arguments, "-t", "2", "-c:v", "libx264", "-crf", fixture_crf, "-preset", "slow",
                    "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1", "-g", "60",
                    "-keyint_min", "60", "-sc_threshold", "0", *audio,
                    *(["-movflags", "+faststart"] if faststart else []), source,
                )
                original_hash = hashlib.sha256(source.read_bytes()).digest()
                stream_hashes = get_copied_stream_hashes(FFMPEG, source)
                counts, log = self.batch(directory, crf=encode_crf, **{action: True})
                self.assertEqual(counts.accepted, 0)
                self.assertEqual(counts.savings_rejected if reason == "ok" else counts.size_rejected, 1)
                self.assertEqual(list(directory.iterdir()), [rejected])
                self.assertEqual(get_copied_stream_hashes(FFMPEG, rejected), stream_hashes)
                self.assertTrue(is_file_faststart(rejected))
                if faststart:
                    self.assertEqual(original_hash, hashlib.sha256(rejected.read_bytes()).digest())
                    self.assertEqual(counts.faststart_existing, int(reason == "size"))
                else:
                    self.assertEqual(counts.faststart_applied, 1)
                    self.assertIn("Applied faststart without re-encoding", log)
                if name == "size-audio":
                    streams = probe_snapshot(FFPROBE, rejected)["streams"]
                    self.assertEqual(
                        [stream["tags"]["language"] for stream in streams if stream["codec_type"] == "audio"],
                        ["eng", "por"],
                    )

                repeat, log = self.batch(directory, recurse=True)
                self.assertEqual(repeat.rejected_skipped, 1)
                self.assertNotIn("Processing:", log)
                self.assertEqual(list(directory.iterdir()), [rejected])


if __name__ == "__main__":
    unittest.main()

import json
import subprocess
import unittest
from decimal import Decimal, localcontext
from pathlib import Path
from unittest.mock import patch

from compressvid.policy import (
    FALLBACK_AUDIO_ARGS,
    get_size_rejection,
    is_aac_copy_compatible,
    is_square_pixels,
    meets_picture_requirements,
    meets_source_requirements,
    probe_snapshot,
    select_audio_arguments,
    validate_converted_snapshot,
)


VIDEO = dict(codec_type="video", codec_name="h264", profile="High", level=41,
             pix_fmt="yuv420p", width=640, height=360)
AUDIO = dict(codec_type="audio", codec_name="aac", profile="LC", channels=2,
             sample_rate="48000", bit_rate="128000")


def snapshot(*streams, duration="2.0", format_name="mov,mp4,m4a,3gp,3g2,mj2"):
    return {"streams": list(streams), "format": {"duration": duration, "format_name": format_name}}


class ProbeTests(unittest.TestCase):
    @patch("compressvid.policy.subprocess.run")
    def test_returns_complete_snapshot_using_one_probe(self, run):
        expected = snapshot(VIDEO, AUDIO, {"codec_type": "subtitle"})
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps(expected))
        path = Path("a space") / "clip.MP4"
        actual = probe_snapshot("ffprobe", path)
        self.assertEqual(actual, expected)
        self.assertEqual(select_audio_arguments(actual), ["-c:a", "copy"])
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], [
            "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path),
        ])

    @patch("compressvid.policy.subprocess.run")
    def test_rejects_failed_probe_even_with_valid_json(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, json.dumps(snapshot(VIDEO)))
        with self.assertRaisesRegex(RuntimeError, "ffprobe.*exit 1"):
            probe_snapshot("ffprobe", Path("clip.mp4"))

    @patch("compressvid.policy.subprocess.run")
    def test_rejects_invalid_metadata(self, run):
        bad_snapshots = [None, {}, snapshot(AUDIO), snapshot(VIDEO, VIDEO), snapshot(None),
                         snapshot(VIDEO | {"height": 1}), snapshot(VIDEO | {"width": "N/A"}),
                         snapshot(VIDEO | {"height": 2.5})]
        bad_snapshots.extend(snapshot(VIDEO, duration=value)
                             for value in (0, -1, None, "N/A", "NaN", "Infinity"))
        for response in ["junk", *(json.dumps(item) for item in bad_snapshots)]:
            with self.subTest(response=response):
                run.return_value = subprocess.CompletedProcess([], 0, response)
                with self.assertRaises(ValueError):
                    probe_snapshot("ffprobe", Path("clip.mp4"))

    @patch("compressvid.policy.subprocess.run")
    def test_probe_allows_odd_dimensions_and_non_h264_input(self, run):
        source = snapshot(VIDEO | {"codec_name": "vp9", "width": 3, "height": "2"})
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps(source))
        self.assertEqual(probe_snapshot("ffprobe", Path("clip.webm")), source)


class CompatibilityTests(unittest.TestCase):
    def test_audio_copy_compatibility(self):
        self.assertTrue(is_aac_copy_compatible(AUDIO))
        self.assertTrue(is_aac_copy_compatible(AUDIO | {
            "codec_name": "AAC", "profile": "lc", "channels": "1", "sample_rate": 44100, "bit_rate": "1",
        }))
        self.assertFalse(is_aac_copy_compatible(None))
        for field, values in (
            ("codec_name", (None, "opus")), ("profile", (None, "HE-AAC")),
            ("channels", (None, 0, 6, 1.5)), ("sample_rate", (None, 32000)),
            ("bit_rate", (None, 0, -1, 128001, "N/A", "128_000")),
        ):
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assertFalse(is_aac_copy_compatible(AUDIO | {field: value}))

    def test_fallback_for_absent_incompatible_or_multiple_audio_streams(self):
        for streams in ((VIDEO,), (VIDEO, AUDIO | {"bit_rate": 128001}), (VIDEO, AUDIO, AUDIO)):
            with self.subTest(streams=streams):
                self.assertEqual(select_audio_arguments(snapshot(*streams)), FALLBACK_AUDIO_ARGS)
        args = select_audio_arguments({})
        args.clear()
        self.assertEqual(select_audio_arguments(snapshot(VIDEO)),
                         ["-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000"])

    def test_square_pixel_tolerance_and_bounds(self):
        for sar in (None, "", "  ", "N/A", "0:1", "1:1", "405:406", "98:100", "102:100", "10000:10000"):
            with self.subTest(valid_sar=sar):
                self.assertTrue(is_square_pixels({"sample_aspect_ratio": sar}))
        for sar in ("97:100", "103:100", "3:8", "14982944:15035601", "10001:10000",
                    "1:0", "0:2", "-2:-2", "1:1:1", "1/1", "junk"):
            with self.subTest(invalid_sar=sar):
                self.assertFalse(is_square_pixels({"sample_aspect_ratio": sar}))

    def test_picture_profiles_and_full_range_pixels(self):
        for profile in ("High", "Main", "Baseline", "Constrained Baseline"):
            with self.subTest(profile=profile):
                self.assertTrue(meets_picture_requirements(VIDEO | {"profile": profile}, 360))
        self.assertTrue(meets_picture_requirements(VIDEO | {"pix_fmt": "yuvj420p", "color_range": "pc"}, 360))
        for change in ({"codec_name": "hevc"}, {"level": 42}, {"profile": "High 10"}, {"pix_fmt": "yuv422p"},
                       {"pix_fmt": "yuvj420p"}, {"pix_fmt": "yuvj420p", "color_range": "tv"},
                       {"width": 1}, {"width": 639}, {"height": 359}, {"height": 362},
                       {"sample_aspect_ratio": "3:8"}):
            with self.subTest(change=change):
                self.assertFalse(meets_picture_requirements(VIDEO | change, 360))

    def test_source_readiness_requires_container_picture_audio_and_faststart(self):
        source = snapshot(VIDEO)
        for extension in (".mp4", ".MP4", ".m4v", ".M4V"):
            with self.subTest(extension=extension):
                self.assertTrue(meets_source_requirements(source, 720, True, True, extension))
        self.assertFalse(meets_source_requirements(source, 720, True, True, ".mov"))
        self.assertFalse(meets_source_requirements(source, 720, False, True))
        self.assertFalse(meets_source_requirements(source, 720, True, False))
        self.assertFalse(meets_source_requirements(source, 180, True, True))
        self.assertFalse(meets_source_requirements(snapshot(VIDEO, format_name="notmp4,mov"), 720, True, True))


class SizePolicyTests(unittest.TestCase):
    def test_thresholds_and_size_rejection_precedence(self):
        for output, source_ready, expected in (
            (1100, False, ""), (1101, False, "size"), (950, True, ""),
            (951, True, "ok"), (1100, True, "ok"), (1101, True, "size"),
        ):
            with self.subTest(output=output, source_ready=source_ready):
                self.assertEqual(get_size_rejection(1000, output, source_ready, Decimal("1.10"), Decimal(5)),
                                 expected)

    def test_exact_decimal_thresholds_with_low_context_precision(self):
        with localcontext() as context:
            context.prec = 2
            original = 10**20
            limit = 11 * 10**19
            self.assertEqual(get_size_rejection(original, limit, False, Decimal("1.10"), Decimal(5)), "")
            self.assertEqual(get_size_rejection(original, limit + 1, False, Decimal("1.10"), Decimal(5)), "size")
            self.assertEqual(get_size_rejection(original, original - 1, True, Decimal("1.10"), Decimal("1e-18")), "")
            self.assertEqual(get_size_rejection(original, original - 1, True, Decimal("1.10"), Decimal("1.01e-18")), "ok")

    def test_rejects_nonpositive_file_sizes(self):
        for original, converted in ((0, 100), (100, 0), (-1, 100), (100, -1)):
            with self.subTest(original=original, converted=converted):
                with self.assertRaises(ValueError):
                    get_size_rejection(original, converted, False, Decimal("1.1"), Decimal(5))


class ConvertedSnapshotTests(unittest.TestCase):
    def test_accepts_duration_and_audio_at_limits_without_mutation(self):
        source = snapshot(VIDEO, AUDIO, AUDIO, duration="2.1")
        output_audio = AUDIO | {"bit_rate": "160000"}
        result = snapshot(VIDEO, output_audio, duration="2.6")
        validate_converted_snapshot(source, result, 360)
        self.assertEqual(result["streams"][1]["bit_rate"], "160000")
        validate_converted_snapshot(snapshot(VIDEO), snapshot(VIDEO), 360)

    def test_rejects_incompatible_picture_duration_audio_count_and_audio_parameters(self):
        source = snapshot(VIDEO, AUDIO)
        for result, error in (
            (snapshot(VIDEO | {"level": 42}, AUDIO), "H.264"),
            (snapshot(VIDEO, VIDEO, AUDIO), "H.264"),
            (snapshot(VIDEO, AUDIO, duration="1.499999"), "Duration"),
            (snapshot(VIDEO), "audio streams"),
            (snapshot(VIDEO, AUDIO, AUDIO), "audio streams"),
            (snapshot(VIDEO, AUDIO | {"bit_rate": "160001"}), "AAC-LC"),
            (snapshot(VIDEO, AUDIO | {"sample_rate": "96000"}), "AAC-LC"),
        ):
            with self.subTest(result=result):
                with self.assertRaisesRegex(ValueError, error):
                    validate_converted_snapshot(source, result, 360)
        with self.assertRaisesRegex(ValueError, "audio streams"):
            validate_converted_snapshot(snapshot(VIDEO), source, 360)

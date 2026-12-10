import tempfile
import unittest
from pathlib import Path

from compressvid.policy import (
    get_name_stem,
    get_optimized_destination,
    get_skipped_destination,
    get_target_height,
)


class NamingTests(unittest.TestCase):
    def test_strips_only_trailing_resolution_tags(self):
        for stem, expected in (
            ("sRAn4Cop_720p-720p", "sRAn4Cop"), ("SHRFpkaV_720p", "SHRFpkaV"),
            ("clip-1080p_720p 480P", "clip"), ("720p tutorial parte 2", "720p tutorial parte 2"),
            ("id720p", "id720p"), ("episodio_2026", "episodio_2026"),
        ):
            with self.subTest(stem=stem):
                self.assertEqual(get_name_stem(stem), expected)

    def test_rejects_empty_titles(self):
        for stem in ("", "  ", "_720p", "-1080p_720P"):
            with self.subTest(stem=stem):
                with self.assertRaisesRegex(ValueError, "nonempty title"):
                    get_name_stem(stem)

    def test_optimized_name_uses_output_height(self):
        source = Path("sub") / "SHRFpkaV_720p.MOV"
        for height in (180, 440):
            with self.subTest(height=height):
                self.assertEqual(get_optimized_destination(source, height),
                                 source.parent / f"SHRFpkaV-{height}p-optimized.mp4")
        with self.assertRaises(ValueError):
            get_optimized_destination(source, 1)

    def test_skipped_name_preserves_original_extension_and_uses_source_height(self):
        source = Path("sub") / "sRAn4Cop_720p.MKV"
        self.assertEqual(get_skipped_destination(source, 720, "size"), source.parent / "sRAn4Cop-720p-skip-size.MKV")
        self.assertEqual(get_skipped_destination(source, 440, "ok"), source.parent / "sRAn4Cop-440p-skip-ok.MKV")
        with self.assertRaises(ValueError):
            get_skipped_destination(source, 720, "other")

    def test_collision_index_precedes_skip_suffix_and_keeps_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "clip_720P.mkv"
            previous = root / "clip-440p-skip-size.mkv"
            previous.write_bytes(b"previous")
            first = get_skipped_destination(source, 440, "size")
            self.assertEqual(first, root / "clip (1)-440p-skip-size.mkv")
            first.mkdir()
            self.assertEqual(get_skipped_destination(source, 440, "size"), root / "clip (2)-440p-skip-size.mkv")
            self.assertEqual(previous.read_bytes(), b"previous")


class TargetHeightTests(unittest.TestCase):
    def test_clamps_and_rounds_down_to_even_without_upscaling(self):
        for height, limit, expected in ((720, 719, 718), (359, 720, 358), (180, 720, 180), (2, 2, 2), (2, 1, 2)):
            with self.subTest(height=height, limit=limit):
                self.assertEqual(get_target_height({"width": 1280, "height": height}, limit), expected)

    def test_display_matrix_uses_rotated_dimensions(self):
        for rotation, expected in ((90, 640), (-90, 640), (270, 640), ("90", 640), (180, 360), (0, 360)):
            with self.subTest(rotation=rotation):
                stream = {"width": 641, "height": 361, "side_data_list": [
                    {"side_data_type": "Other", "rotation": 90},
                    {"side_data_type": "Display Matrix", "rotation": rotation},
                ]}
                self.assertEqual(get_target_height(stream, 720), expected)
                self.assertEqual(get_target_height(stream, 359), 358)

    def test_uses_first_display_matrix(self):
        stream = {"width": 640, "height": 360, "side_data_list": [
            {"side_data_type": "Display Matrix", "rotation": 0},
            {"side_data_type": "Display Matrix", "rotation": 90},
        ]}
        self.assertEqual(get_target_height(stream, 720), 360)

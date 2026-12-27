"""Validate and apply an in-place MP4 faststart remux."""

import subprocess
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from .fs_ops import atomic_replace_with_retry
from .policy import get_size_rejection, is_file_faststart, probe_batch_snapshot, validate_duration


_COPIED_PROPERTIES = (
    "codec_type", "codec_name", "profile", "width", "height", "pix_fmt", "channels", "sample_rate",
)


def get_copied_stream_hashes(ffmpeg_cmd: str, source_path: Path) -> list[str]:
    result = subprocess.run(
        [ffmpeg_cmd, "-v", "error", "-i", str(source_path), "-map", "0", "-c", "copy",
         "-f", "streamhash", "-hash", "sha256", "-"],
        capture_output=True, encoding="utf-8", errors="replace",
    )
    hashes = result.stdout.splitlines()
    if result.returncode or not any(line.strip() and not line.startswith("#") for line in hashes):
        raise RuntimeError(f"Could not read stream hashes for '{source_path}' (exit {result.returncode}).")
    return hashes


def validate_copied_layout(source_snapshot: dict, copy_snapshot: dict) -> None:
    source_streams = source_snapshot["streams"]
    copy_streams = copy_snapshot["streams"]
    if len(source_streams) != len(copy_streams):
        raise ValueError(f"Expected {len(source_streams)} copied streams, got {len(copy_streams)}.")
    validate_duration(source_snapshot, copy_snapshot)
    for index, (source, copy) in enumerate(zip(source_streams, copy_streams)):
        for property_name in _COPIED_PROPERTIES:
            expected = source.get(property_name)
            actual = copy.get(property_name)
            expected_text = "" if expected is None else str(expected)
            actual_text = "" if actual is None else str(actual)
            if expected_text.casefold() != actual_text.casefold():
                raise ValueError(f"Stream {index} {property_name} changed from {expected!r} to {actual!r}.")


def validate_faststart_copy(
    ffmpeg_cmd: str, ffprobe_cmd: str, source_snapshot: dict, source_path: Path,
    copy_path: Path, max_size_ratio: Decimal,
) -> None:
    copy_snapshot = probe_batch_snapshot(ffprobe_cmd, copy_path)
    validate_copied_layout(source_snapshot, copy_snapshot)
    if not is_file_faststart(copy_path):
        raise ValueError(f"Expected moov before mdat in '{copy_path}'.")
    if get_size_rejection(source_path.stat().st_size, copy_path.stat().st_size,
                          False, max_size_ratio, Decimal(0)):
        raise ValueError(f"Copy '{copy_path}' exceeds {max_size_ratio} times the source size.")
    source_hashes = get_copied_stream_hashes(ffmpeg_cmd, source_path)
    copy_hashes = get_copied_stream_hashes(ffmpeg_cmd, copy_path)
    if source_hashes != copy_hashes:
        raise ValueError(f"Stream hashes for '{copy_path}' differ from '{source_path}'.")


def _run_faststart_remux(ffmpeg_cmd: str, source_path: Path, copy_path: Path) -> None:
    result = subprocess.run(
        [ffmpeg_cmd, "-hide_banner", "-loglevel", "error", "-i", str(source_path),
         "-map", "0", "-c", "copy", "-map_metadata", "0", "-map_chapters", "0",
         "-movflags", "+faststart", "-f", "mp4", "-n", str(copy_path)],
        stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        raise RuntimeError(f"ffmpeg remux exited with {result.returncode}. {result.stderr.strip()}")


def apply_faststart_fallback(
    ffmpeg_cmd: str, ffprobe_cmd: str, source_snapshot: dict, source_path: Path,
    max_size_ratio: Decimal, on_warning: Callable[[str], None] | None = None,
) -> bool:
    copy_path = source_path.with_name(f"{uuid4().hex}.faststart.part")
    try:
        _run_faststart_remux(ffmpeg_cmd, source_path, copy_path)
        validate_faststart_copy(ffmpeg_cmd, ffprobe_cmd, source_snapshot, source_path, copy_path, max_size_ratio)
        atomic_replace_with_retry(copy_path, source_path)
        return True
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        if on_warning is not None:
            on_warning(f"Could not apply faststart to '{source_path}'. {exc}")
        return False
    finally:
        try:
            copy_path.unlink(missing_ok=True)
        except OSError as exc:
            if on_warning is not None:
                on_warning(f"Could not remove temporary file '{copy_path}'. {exc}")


def handle_rejected_faststart(
    ffmpeg_cmd: str, ffprobe_cmd: str, source_snapshot: dict, source_path: Path,
    has_faststart: bool, max_size_ratio: Decimal, on_warning: Callable[[str], None] | None = None,
) -> str:
    if has_faststart:
        return "existing"
    if source_path.suffix.lower() != ".mp4":
        return "not_applicable"
    if apply_faststart_fallback(ffmpeg_cmd, ffprobe_cmd, source_snapshot, source_path, max_size_ratio, on_warning):
        return "applied"
    return "error"

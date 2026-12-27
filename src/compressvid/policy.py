"""Media compatibility, size limits, and destination names."""

import json
import re
import struct
import subprocess
from decimal import Decimal, InvalidOperation, localcontext
from os import SEEK_CUR, SEEK_END
from pathlib import Path
from typing import BinaryIO

from .fs_ops import path_exists


VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")
FALLBACK_AUDIO_ARGS = ["-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000"]
_H264_PROFILES = {"high", "main", "baseline", "constrained baseline"}


def _integer(value: object) -> int:
    value_text = str(value).strip()
    if not re.fullmatch(r"[+-]?[0-9]+", value_text):
        return 0
    try:
        return int(value_text)
    except ValueError:
        return 0


def _streams_of_type(snapshot: dict, codec_type: str) -> list[dict]:
    return [
        stream for stream in snapshot.get("streams", [])
        if str(stream.get("codec_type")).casefold() == codec_type
    ]


def _duration(snapshot: dict) -> Decimal:
    raw_duration = snapshot.get("format", {}).get("duration")
    try:
        duration = Decimal(str(raw_duration))
    except InvalidOperation as exc:
        raise ValueError(f"Expected a positive duration, got {raw_duration!r}.") from exc
    if not duration.is_finite() or duration <= 0:
        raise ValueError(f"Expected a positive duration, got {raw_duration!r}.")
    return duration


def validate_duration(source_snapshot: dict, result_snapshot: dict) -> None:
    delta = abs(_duration(source_snapshot) - _duration(result_snapshot))
    if delta > Decimal("0.5"):
        raise ValueError(f"Duration changed by {delta} seconds. Expected at most 0.5 seconds.")


def _parse_probe_json(raw_stdout: str, source_path: Path) -> dict[str, object]:
    try:
        snapshot = json.loads(raw_stdout)
    except ValueError as exc:
        raise ValueError(f"Invalid ffprobe JSON for '{source_path}'.") from exc
    if not isinstance(snapshot, dict):
        raise ValueError(f"Expected ffprobe streams and format for '{source_path}'.")
    streams = snapshot.get("streams")
    if (not isinstance(streams, list) or not all(isinstance(s, dict) for s in streams)
            or not isinstance(snapshot.get("format"), dict)):
        raise ValueError(f"Expected ffprobe streams and format for '{source_path}'.")
    return snapshot


def probe_snapshot(ffprobe_cmd: str, source_path: Path) -> dict[str, object]:
    """Read complete metadata, including tags, for callers inspecting a file.

    Example: ``probe_snapshot("ffprobe", Path("clip.mp4"))``
    """
    return _probe_media(ffprobe_cmd, source_path, ["-show_streams", "-show_format"])


def probe_batch_snapshot(ffprobe_cmd: str, source_path: Path) -> dict[str, object]:
    """Read only fields used for batch decisions and remux validation.

    Example: ``probe_batch_snapshot("ffprobe", Path("clip.mp4"))``
    """
    entries = (
        "stream=codec_type,codec_name,profile,width,height,pix_fmt,channels,sample_rate,"
        "level,bit_rate,color_range,sample_aspect_ratio"
        ":stream_side_data=side_data_type,rotation:format=format_name,duration"
    )
    return _probe_media(ffprobe_cmd, source_path, ["-show_entries", entries])


def _probe_media(ffprobe_cmd: str, source_path: Path, fields: list[str]) -> dict[str, object]:
    result = subprocess.run(
        [ffprobe_cmd, "-v", "error", *fields, "-of", "json", str(source_path)],
        capture_output=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        raise RuntimeError(f"ffprobe failed for '{source_path}' (exit {result.returncode}).")
    snapshot = _parse_probe_json(result.stdout, source_path)
    pictures = _streams_of_type(snapshot, "video")
    if len(pictures) != 1 or any(_integer(pictures[0].get(dim)) < 2 for dim in ("width", "height")):
        raise ValueError(f"Expected one video stream with dimensions of at least 2 in '{source_path}'.")
    _duration(snapshot)
    return snapshot


def _is_aac_compatible(audio_stream: dict, max_bitrate: int) -> bool:
    return (
        str(audio_stream.get("codec_name")).casefold() == "aac"
        and str(audio_stream.get("profile")).casefold() == "lc"
        and _integer(audio_stream.get("channels")) in (1, 2)
        and _integer(audio_stream.get("sample_rate")) in (44100, 48000)
        and 0 < _integer(audio_stream.get("bit_rate")) <= max_bitrate
    )


def is_aac_copy_compatible(audio_stream: dict | None) -> bool:
    return audio_stream is not None and _is_aac_compatible(audio_stream, 128000)


def select_audio_arguments(snapshot: dict) -> list[str]:
    audio = _streams_of_type(snapshot, "audio")
    if len(audio) == 1 and is_aac_copy_compatible(audio[0]):
        return ["-c:a", "copy"]
    return FALLBACK_AUDIO_ARGS.copy()


def read_mp4_atom(stream: BinaryIO) -> dict | None:
    header = stream.read(8)
    if len(header) != 8:
        return None
    size, kind = struct.unpack(">I4s", header)
    header_size = 8
    if size == 1:
        extended_size = stream.read(8)
        if len(extended_size) != 8:
            return None
        size, = struct.unpack(">q", extended_size)
        header_size = 16
    if size == 0:
        position = stream.tell()
        size = stream.seek(0, SEEK_END) - position + header_size
        stream.seek(position)
    return {"kind": kind.decode("ascii", errors="replace"), "size": size, "header": header_size}


def is_mp4_faststart_stream(stream: BinaryIO) -> bool:
    length = stream.seek(0, SEEK_END)
    stream.seek(0)
    while stream.tell() < length:
        atom = read_mp4_atom(stream)
        if atom is None:
            return False
        payload_size = atom["size"] - atom["header"]
        if not 0 <= payload_size <= length - stream.tell():
            return False
        kind = atom["kind"].lower()
        if kind == "moov":
            return True
        if kind == "mdat":
            return False
        stream.seek(payload_size, SEEK_CUR)
    return False


def is_file_faststart(path: Path) -> bool:
    with path.open("rb") as stream:
        return is_mp4_faststart_stream(stream)


def is_square_pixels(video_stream: dict) -> bool:
    sar = str(video_stream.get("sample_aspect_ratio") or "")
    if not sar.strip() or sar.casefold() in {"n/a", "0:1", "1:1"}:
        return True
    parts = sar.split(":")
    if len(parts) != 2:
        return False
    numerator, denominator = map(_integer, parts)
    return (
        1 <= numerator <= 10000 and 1 <= denominator <= 10000
        and abs(numerator - denominator) * 50 <= denominator
    )


def meets_picture_requirements(video_stream: dict, height_limit: int) -> bool:
    width = _integer(video_stream.get("width"))
    height = _integer(video_stream.get("height"))
    pixel_format = str(video_stream.get("pix_fmt")).casefold()
    color_range = str(video_stream.get("color_range")).casefold()
    return (
        str(video_stream.get("codec_name")).casefold() == "h264"
        and str(video_stream.get("profile")).casefold() in _H264_PROFILES
        and _integer(video_stream.get("level")) <= 41
        and (pixel_format == "yuv420p" or (pixel_format == "yuvj420p" and color_range == "pc"))
        and width >= 2 and 2 <= height <= height_limit
        and width % 2 == 0 and height % 2 == 0
        and is_square_pixels(video_stream)
    )


def meets_source_requirements(
    snapshot: dict, height_limit: int, audio_compatible: bool, has_faststart: bool,
    source_extension: str = ".mp4",
) -> bool:
    containers = str(snapshot.get("format", {}).get("format_name")).casefold().split(",")
    pictures = _streams_of_type(snapshot, "video")
    return (
        source_extension.lower() in (".mp4", ".m4v") and "mp4" in containers
        and has_faststart and audio_compatible and len(pictures) == 1
        and meets_picture_requirements(pictures[0], height_limit)
    )


def _exact_precision(original: Decimal, converted: Decimal, ratio: Decimal, savings: Decimal) -> int:
    width = max(len(ratio.as_tuple().digits), len(savings.as_tuple().digits), 3 - savings.as_tuple().exponent)
    return max(original.adjusted() + 1 + width, converted.adjusted() + 3)


def get_size_rejection(
    original_bytes: int, converted_bytes: int, source_ready: bool,
    max_size_ratio: Decimal, min_savings_percent: Decimal,
) -> str:
    if original_bytes <= 0 or converted_bytes <= 0:
        raise ValueError("Expected two positive file sizes in bytes.")
    original, converted = Decimal(original_bytes), Decimal(converted_bytes)
    # Keep the products exact even when a caller has set a low Decimal precision.
    with localcontext() as context:
        context.prec = _exact_precision(original, converted, max_size_ratio, min_savings_percent)
        if converted > original * max_size_ratio:
            return "size"
        if source_ready and converted * 100 > original * (100 - min_savings_percent):
            return "ok"
    return ""


def get_name_stem(original_stem: str) -> str:
    stem = re.sub(r"(?:[ _-]\d+p)+$", "", original_stem, flags=re.IGNORECASE)
    if not stem.strip():
        raise ValueError(f"Expected a nonempty title in {original_stem!r} before the resolution tag.")
    return stem


def get_target_height(video_stream: dict, height_limit: int) -> int:
    height = _integer(video_stream.get("height"))
    for side_data in video_stream.get("side_data_list") or []:
        if side_data and str(side_data.get("side_data_type")).casefold() == "display matrix":
            if abs(float(side_data.get("rotation") or 0)) % 180 == 90:
                height = _integer(video_stream.get("width"))
            break
    return max(2, min(height, height_limit) // 2 * 2)


def get_optimized_destination(source_path: Path, output_height: int) -> Path:
    if not 2 <= output_height <= 2147483647:
        raise ValueError("Expected an output height between 2 and 2147483647.")
    return source_path.with_name(f"{get_name_stem(source_path.stem)}-{output_height}p-optimized.mp4")


def get_skipped_destination(source_path: Path, source_height: int, reason: str) -> Path:
    if reason.lower() not in ("size", "ok"):
        raise ValueError(f"Expected a skip reason of 'size' or 'ok', got {reason!r}.")
    stem = get_name_stem(source_path.stem)
    suffix = f"-{source_height}p-skip-{reason}{source_path.suffix}"
    destination = source_path.with_name(f"{stem}{suffix}")
    index = 1
    while path_exists(destination):
        destination = source_path.with_name(f"{stem} ({index}){suffix}")
        index += 1
    return destination


def validate_converted_snapshot(source_snapshot: dict, result_snapshot: dict, height_limit: int) -> None:
    pictures = _streams_of_type(result_snapshot, "video")
    if len(pictures) != 1 or not meets_picture_requirements(pictures[0], height_limit):
        raise ValueError(
            "Expected one H.264 High/Main/Baseline/Constrained Baseline stream at level 4.1 or below, "
            f"with square pixels, yuv420p or full-range yuvj420p, and even dimensions up to {height_limit}p. "
            f"Got {pictures!r}."
        )
    validate_duration(source_snapshot, result_snapshot)
    source_audio = _streams_of_type(source_snapshot, "audio")
    result_audio = _streams_of_type(result_snapshot, "audio")
    expected_audio_count = int(bool(source_audio))
    if len(result_audio) != expected_audio_count:
        raise ValueError(f"Expected {expected_audio_count} output audio streams, got {len(result_audio)}.")
    if result_audio and not _is_aac_compatible(result_audio[0], 160000):
        raise ValueError("Expected AAC-LC mono or stereo audio at 44.1 or 48 kHz and up to 160 kbps.")

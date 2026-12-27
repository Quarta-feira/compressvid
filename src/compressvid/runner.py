"""Discover, encode, and validate a batch of videos."""

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import TextIO
from uuid import uuid4

from .faststart import handle_rejected_faststart
from .fs_ops import (
    discover_video_files as _discover_files,
    move_no_replace,
    move_original_backup,
    path_exists,
)
from .help_text import RUNNER_MESSAGES as MESSAGES
from .i18n import resolve_language, translate
from .policy import (
    VIDEO_EXTENSIONS,
    get_optimized_destination,
    get_size_rejection,
    get_skipped_destination,
    get_target_height,
    is_file_faststart,
    meets_source_requirements,
    probe_batch_snapshot,
    select_audio_arguments,
    validate_converted_snapshot,
)
from .summary import RunCounts, build_run_summary, format_size


_OPTIMIZED = re.compile(r"-\d+p-optimized$", re.IGNORECASE)
_REJECTED = re.compile(r"-\d+p-skip-(size|ok)$", re.IGNORECASE)
_FASTSTART_COUNTS = {
    "existing": "faststart_existing",
    "applied": "faststart_applied",
    "error": "faststart_errors",
    "not_applicable": "faststart_not_applicable",
}


@dataclass
class RunConfig:
    target_dir: Path
    crf: int = 23
    preset: str = "slow"
    max_height: int = 720
    gpu_cq_offset: int = 5
    use_gpu: bool = False
    recurse: bool = False
    move_original: bool = False
    delete_original: bool = False
    max_size_ratio: Decimal = Decimal("1.10")
    min_savings_percent: Decimal = Decimal("5")
    dry_run: bool = False
    quiet: bool = False
    verbose: bool = False
    lang: str | None = None


@dataclass
class RunResult:
    counts: RunCounts
    exit_code: int
    interrupted_signal: int | None = None


def discover_video_files(target_dir: Path, recurse: bool) -> list[Path]:
    return _discover_files(target_dir, recurse, VIDEO_EXTENSIONS)


def _stop_child(child: subprocess.Popen[str] | None) -> None:
    if child is None or child.poll() is not None:
        return
    try:
        child.terminate()
    except ProcessLookupError:
        pass
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def _resolve_error_stream(stderr: TextIO, capture: bool) -> int | TextIO:
    if capture:
        return subprocess.STDOUT
    try:
        stderr.fileno()
    except (AttributeError, OSError, ValueError):
        return subprocess.PIPE
    return stderr


def _scale_filter(max_height: int) -> str:
    return (
        f"scale='if(gt(ih,{max_height}),-2,max(2,trunc(iw*sar/2)*2))'"
        f":'max(2,trunc(min(ih,{max_height})/2)*2)',setsar=1"
    )


@dataclass
class _SourcePlan:
    snapshot: dict[str, object]
    picture: dict[str, object]
    audio_args: list[str]
    has_faststart: bool
    ready: bool
    planned: Path


class _Interrupted(BaseException):
    def __init__(self, signum: int):
        self.signum = signum


class _Batch:
    def __init__(self, config: RunConfig, stdout: TextIO, stderr: TextIO):
        self.config = config
        self.stdout = stdout
        self.stderr = stderr
        self.lang = resolve_language(config.lang)
        self.counts = RunCounts()
        self.target_dir = config.target_dir.absolute()
        self.use_gpu = False
        self._starting_child = False
        self._signal: int | None = None

    def message(self, key: str, **values: object) -> str:
        return translate(MESSAGES, key, lang=self.lang, **values)

    def progress(self, key: str, **values: object) -> None:
        if not self.config.quiet:
            print(self.message(key, **values), file=self.stdout, flush=True)

    def warn(self, key: str, **values: object) -> None:
        print(self.message(key, **values), file=self.stderr)

    def interrupt(self, signum: int, _frame: object) -> None:
        if self._signal is None:
            self._signal = signum
            if not self._starting_child:
                raise _Interrupted(signum)

    def _spawn_ffmpeg(self, args: list[str], capture: bool) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [self.ffmpeg, *args], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=_resolve_error_stream(self.stderr, capture),
            encoding="utf-8", errors="replace",
        )

    def run_ffmpeg(self, args: list[str], *, capture: bool = False) -> tuple[int, str]:
        child: subprocess.Popen[str] | None = None
        self._starting_child = True
        try:
            child = self._spawn_ffmpeg(args, capture)
            self._starting_child = False
            if self._signal is not None:
                raise _Interrupted(self._signal)
            output, errors = child.communicate()
        except BaseException:
            if child is None and self._signal is not None:
                raise _Interrupted(self._signal) from None
            _stop_child(child)
            raise
        finally:
            self._starting_child = False
            self._close_child_pipes(child)
        if errors:
            print(errors, file=self.stderr, end="")
        return child.returncode, output or ""

    @staticmethod
    def _close_child_pipes(child: subprocess.Popen[str] | None) -> None:
        if child is None:
            return
        for stream in (child.stdout, child.stderr):
            if stream is not None:
                stream.close()

    def detect_gpu(self) -> None:
        if not self.config.use_gpu or self.config.dry_run:
            return
        try:
            status, output = self.run_ffmpeg(["-hide_banner", "-encoders"], capture=True)
            self.use_gpu = status == 0 and re.search(r"\bh264_nvenc\b", output) is not None
        except OSError:
            pass
        if not self.use_gpu:
            self.warn("gpu_unavailable")

    def _common_ffmpeg_args(self) -> list[str]:
        args = ["-hide_banner", "-loglevel", "info" if self.config.verbose else "error"]
        if not self.config.quiet and not self.config.verbose:
            args.append("-stats")
        return args

    def _encode_gpu(self, source: Path, common: list[str], inputs: list[str], output: list[str]) -> bool:
        cq = max(0, min(51, self.config.crf + self.config.gpu_cq_offset))
        try:
            status, _ = self.run_ffmpeg([
                *common, "-hwaccel", "auto", *inputs, "-c:v", "h264_nvenc", "-preset", "p7",
                "-profile:v", "high", "-level", "4.1", "-tune", "hq", "-rc", "vbr", "-cq", str(cq),
                "-b:v", "0", "-maxrate", "20M", "-bufsize", "40M", "-rc-lookahead", "32",
                "-bf", "2", "-spatial-aq", "1", "-aq-strength", "8", "-pix_fmt", "yuv420p", *output,
            ])
            if status == 0:
                return True
            raise RuntimeError(self.message("exit_status", code=status))
        except (OSError, RuntimeError) as error:
            self.warn("gpu_failed", path=source, error=error)
            return False

    def encode(self, source: Path, part: Path, audio_args: list[str]) -> None:
        common = self._common_ffmpeg_args()
        inputs = ["-i", str(source), "-vf", _scale_filter(self.config.max_height)]
        output = [*audio_args, "-movflags", "+faststart", "-f", "mp4", "-y", str(part)]
        if self.use_gpu and self._encode_gpu(source, common, inputs, output):
            return
        status, _ = self.run_ffmpeg([
            *common, *inputs, "-c:v", "libx264", "-crf", str(self.config.crf),
            "-preset", self.config.preset, "-pix_fmt", "yuv420p", "-profile:v", "high",
            "-level", "4.1", "-g", "60", "-keyint_min", "60", "-sc_threshold", "0", *output,
        ])
        if status:
            raise RuntimeError(self.message("exit_status", code=status))

    def _apply_size_faststart(self, source: Path, destination: Path, snapshot: dict, has_faststart: bool) -> None:
        self.counts.size_rejected += 1
        try:
            status = handle_rejected_faststart(
                self.ffmpeg, self.ffprobe, snapshot, destination, has_faststart,
                self.config.max_size_ratio, on_warning=lambda err: self.warn("faststart_error", error=err),
            )
        except (_Interrupted, KeyboardInterrupt):
            self._rollback_skip_rename(destination, source)
            raise
        counter = _FASTSTART_COUNTS[status]
        setattr(self.counts, counter, getattr(self.counts, counter) + 1)
        if status == "applied":
            self.progress("faststart_applied", path=destination)

    def _rollback_skip_rename(self, destination: Path, source: Path) -> None:
        try:
            move_no_replace(destination, source)
        except OSError as error:
            self.warn("rejection_error", path=source, error=error)
        else:
            self.counts.size_rejected -= 1

    def reject(
        self, source: Path, part: Path, snapshot: dict, height: int, has_faststart: bool,
        reason: str, sizes: dict[str, str],
    ) -> None:
        part.unlink()
        destination = get_skipped_destination(source, height, reason)
        move_no_replace(source, destination)
        if reason == "size":
            self._apply_size_faststart(source, destination, snapshot, has_faststart)
        else:
            self.counts.savings_rejected += 1
        self.progress("rejected", path=destination, reason=self.message(reason), **sizes)

    def finish_original(self, source: Path, original_bytes: int) -> None:
        try:
            if self.config.delete_original:
                source.unlink()
                self.counts.removed += 1
                self.counts.removed_bytes += original_bytes
                self.progress("removed", path=source)
            elif self.config.move_original:
                backup = move_original_backup(source, self.target_dir)
                self.counts.moved += 1
                self.counts.moved_bytes += original_bytes
                self.progress("moved", path=backup)
        except OSError as error:
            self.counts.original_action_errors += 1
            self.warn("original_error", path=source, error=error)

    def _check_pre_probe_skip(self, source: Path) -> bool:
        if _OPTIMIZED.search(source.stem):
            self.counts.optimized_skipped += 1
            self.progress("optimized", path=source)
            return True
        if _REJECTED.search(source.stem):
            self.counts.rejected_skipped += 1
            self.progress("previously_rejected", path=source)
            return True
        legacy = source.with_name(f"{source.stem}-{self.config.max_height}p-optimized.mp4")
        if path_exists(legacy):
            self.counts.existing_skipped += 1
            self.progress("existing", path=legacy)
            return True
        return False

    def _inspect_source(self, source: Path) -> _SourcePlan | None:
        try:
            snapshot = probe_batch_snapshot(self.ffprobe, source)
            picture = _video_stream(snapshot)
            audio_args = select_audio_arguments(snapshot)
            audio_ready = audio_args == ["-c:a", "copy"] or not any(
                _stream_type(stream) == "audio" for stream in snapshot["streams"]
            )
            has_faststart = is_file_faststart(source)
            ready = meets_source_requirements(
                snapshot, self.config.max_height, audio_ready, has_faststart, source.suffix,
            )
            planned = get_optimized_destination(source, get_target_height(picture, self.config.max_height))
            return _SourcePlan(snapshot, picture, audio_args, has_faststart, ready, planned)
        except (OSError, RuntimeError, ValueError) as error:
            self.counts.source_errors += 1
            self.warn("source_error", path=source, error=error)
            return None

    def _verify_decode_if_deleting(self, part: Path) -> None:
        if not self.config.delete_original:
            return
        status, _ = self.run_ffmpeg(["-v", "error", "-xerror", "-i", str(part), "-f", "null", "-"])
        if status:
            raise RuntimeError(self.message("decode_error", code=status))

    def _validate_and_promote(self, source: Path, part: Path, plan: _SourcePlan) -> tuple[Path, int, int, dict[str, str]] | None:
        original_bytes, converted_bytes = source.stat().st_size, part.stat().st_size
        result = probe_batch_snapshot(self.ffprobe, part)
        validate_converted_snapshot(plan.snapshot, result, self.config.max_height)
        if not is_file_faststart(part):
            raise ValueError(self.message("no_faststart", path=part))
        reason = get_size_rejection(
            original_bytes, converted_bytes, plan.ready, self.config.max_size_ratio, self.config.min_savings_percent,
        )
        sizes = {"before": format_size(original_bytes), "after": format_size(converted_bytes)}
        if reason:
            self._handle_rejection(source, part, plan, reason, sizes)
            return None
        self._verify_decode_if_deleting(part)
        final = get_optimized_destination(source, int(_video_stream(result)["height"]))
        if path_exists(final):
            raise ValueError(self.message("output_conflict", path=final))
        move_no_replace(part, final)
        return final, original_bytes, converted_bytes, sizes

    def _handle_rejection(
        self, source: Path, part: Path, plan: _SourcePlan, reason: str, sizes: dict[str, str],
    ) -> None:
        try:
            self.reject(source, part, plan.snapshot, int(plan.picture["height"]), plan.has_faststart, reason, sizes)
        except (OSError, RuntimeError, ValueError) as error:
            self.counts.rejection_errors += 1
            self.warn("rejection_error", path=source, error=error)

    def _run_encode_step(self, source: Path, part: Path, audio_args: list[str]) -> bool:
        try:
            self.encode(source, part, audio_args)
        except (OSError, RuntimeError) as error:
            self.counts.encode_errors += 1
            self.warn("encode_error", path=source, error=error)
            return False
        return True

    def _encode_and_finalize(self, source: Path, plan: _SourcePlan) -> None:
        part = plan.planned.with_name(f"{uuid4().hex}.part")
        self.progress("processing", path=source, destination=plan.planned)
        if plan.audio_args == ["-c:a", "copy"]:
            self.progress("copy_audio")
        try:
            if not self._run_encode_step(source, part, plan.audio_args):
                return
            try:
                promoted = self._validate_and_promote(source, part, plan)
            except (OSError, RuntimeError, ValueError) as error:
                self.counts.validation_errors += 1
                self.warn("validation_error", path=source, error=error)
                return
        finally:
            self._cleanup_part(part)
        if promoted is not None:
            self._record_accepted(source, *promoted)

    def _record_accepted(
        self, source: Path, final: Path, orig_bytes: int, conv_bytes: int, sizes: dict[str, str],
    ) -> None:
        self.counts.accepted += 1
        self.counts.original_bytes += orig_bytes
        self.counts.converted_bytes += conv_bytes
        self.progress("complete", path=final, **sizes)
        self.finish_original(source, orig_bytes)

    def _cleanup_part(self, part: Path) -> None:
        try:
            part.unlink(missing_ok=True)
        except OSError as error:
            self.warn("cleanup_error", path=part, error=error)

    def process(self, source: Path) -> None:
        if self._check_pre_probe_skip(source):
            return
        plan = self._inspect_source(source)
        if plan is None:
            return
        if path_exists(plan.planned):
            self.counts.existing_skipped += 1
            self.progress("existing", path=plan.planned)
            return
        if self.config.dry_run:
            self.progress("ready" if plan.ready else "would_encode", path=source, destination=plan.planned)
            return
        self._encode_and_finalize(source, plan)


def _stream_type(stream: dict) -> str:
    return str(stream.get("codec_type")).casefold()


def _video_stream(snapshot: dict) -> dict:
    return next(stream for stream in snapshot["streams"] if _stream_type(stream) == "video")


def _prepare_batch(
    batch: _Batch, ffmpeg_cmd: str | None, ffprobe_cmd: str | None,
) -> bool:
    if not batch.target_dir.is_dir():
        batch.warn("invalid_directory", path=batch.target_dir)
        return False
    if batch.config.move_original and batch.config.delete_original:
        batch.warn("original_flags")
        return False
    batch.ffmpeg = ffmpeg_cmd if ffmpeg_cmd is not None else shutil.which("ffmpeg")
    batch.ffprobe = ffprobe_cmd if ffprobe_cmd is not None else shutil.which("ffprobe")
    for name, command in (("ffmpeg", batch.ffmpeg), ("ffprobe", batch.ffprobe)):
        if not command:
            batch.warn("missing_command", command=name)
            return False
    return True


def _install_signal_callbacks(batch: _Batch, install: bool, callbacks: dict[int, object]) -> None:
    if not install or threading.current_thread() is not threading.main_thread():
        return
    signals = [signal.SIGINT] + ([signal.SIGTERM] if os.name == "posix" else [])
    for signum in signals:
        callbacks[signum] = signal.signal(signum, batch.interrupt)


def _restore_signal_callbacks(callbacks: dict[int, object]) -> None:
    for signum, previous_callback in callbacks.items():
        signal.signal(signum, previous_callback)


def _run_discovered_files(batch: _Batch) -> bool:
    try:
        files = discover_video_files(batch.target_dir, batch.config.recurse)
    except OSError as error:
        batch.warn("scan_error", path=batch.target_dir, error=error)
        return False
    batch.counts.found = len(files)
    batch.detect_gpu()
    for source in files:
        batch.process(source)
    return True


def _emit_summary(batch: _Batch) -> None:
    config = batch.config
    mode = "remover" if config.delete_original else "mover" if config.move_original else "manter"
    lines = build_run_summary(batch.counts, config.min_savings_percent, mode, lang=batch.lang)
    print("\n".join(lines), file=batch.stdout)


def run_batch(
    config: RunConfig, *, ffmpeg_cmd: str | None = None, ffprobe_cmd: str | None = None,
    stdout: TextIO | None = None, stderr: TextIO | None = None, install_signal_handlers: bool = True,
) -> RunResult:
    """Discover, encode, validate, and summarize videos for *config*."""
    batch = _Batch(config, sys.stdout if stdout is None else stdout, sys.stderr if stderr is None else stderr)
    if not _prepare_batch(batch, ffmpeg_cmd, ffprobe_cmd):
        return RunResult(batch.counts, 1)
    callbacks, interrupted = {}, None
    try:
        _install_signal_callbacks(batch, install_signal_handlers, callbacks)
        if not _run_discovered_files(batch):
            return RunResult(batch.counts, 1)
    except (_Interrupted, KeyboardInterrupt) as error:
        interrupted = error.signum if isinstance(error, _Interrupted) else signal.SIGINT
        batch.warn("interrupted", signal=signal.Signals(interrupted).name)
    finally:
        _restore_signal_callbacks(callbacks)
    _emit_summary(batch)
    return RunResult(batch.counts, 128 + interrupted, interrupted) if interrupted is not None else RunResult(batch.counts, 2 if batch.counts.total_failures else 0)

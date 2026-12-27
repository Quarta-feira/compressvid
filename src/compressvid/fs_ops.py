"""Cross-platform filesystem primitives shared across policy, faststart, and runner."""

import errno
import os
import platform
import shutil
import time
from collections.abc import Iterator
from pathlib import Path


def path_exists(path: Path) -> bool:
    """Return True if *path* exists or is a (possibly broken) symlink.

    Example: ``path_exists(Path("clip.mp4"))``
    """
    return path.exists() or path.is_symlink()


def atomic_replace_with_retry(
    src: Path, dst: Path, retries: int = 3, delay_seconds: float = 0.1,
) -> None:
    """Atomically replace *dst* with *src*, retrying transient Windows/WSL locks.

    Example: ``atomic_replace_with_retry(Path("clip.part"), Path("clip.mp4"))``
    """
    retry_locks = os.name == "nt" or "microsoft" in platform.release().lower()
    for attempt in range(max(0, retries) + 1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not retry_locks or attempt >= retries:
                raise
            time.sleep(delay_seconds)


def _rename_without_overwrite(source: Path, destination: Path, cause: OSError) -> None:
    if path_exists(destination):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(destination)) from cause
    source.rename(destination)


def move_no_replace(source: Path, destination: Path) -> None:
    """Move *source* to *destination*, raising FileExistsError instead of overwriting."""
    if os.name == "nt":
        source.rename(destination)
        return
    # A POSIX rename would overwrite a destination created after the existence check.
    unsupported = {errno.EPERM, getattr(errno, "EOPNOTSUPP", -1), getattr(errno, "ENOTSUP", -1)}
    try:
        os.link(source, destination, follow_symlinks=False)
    except OSError as error:
        if error.errno not in unsupported:
            raise
        _rename_without_overwrite(source, destination, error)
        return
    try:
        source.unlink()
    except OSError:
        destination.unlink()
        raise


def _move_cross_device(source: Path, destination: Path) -> None:
    if source.is_symlink():
        destination.symlink_to(os.readlink(source))
        try:
            source.unlink()
        except OSError:
            destination.unlink()
            raise
        return
    # Reserve the name before shutil.move copies across volumes.
    with destination.open("xb"):
        pass
    try:
        shutil.move(source, destination)
    except BaseException:
        if path_exists(source):
            destination.unlink(missing_ok=True)
        raise


def move_original_backup(source: Path, target_dir: Path) -> Path:
    """Move *source* into ``<target_dir>/original/`` preserving relative hierarchy.

    Example: ``move_original_backup(Path("/vid/sub/a.mp4"), Path("/vid"))``
    """
    backup_dir = target_dir / "original" / source.parent.relative_to(target_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    destination = backup_dir / source.name
    index = 1
    while path_exists(destination):
        destination = backup_dir / f"{source.stem} ({index}){source.suffix}"
        index += 1
    try:
        move_no_replace(source, destination)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        _move_cross_device(source, destination)
    return destination


def _raise_walk_error(error: OSError) -> None:
    raise error


def _candidate_paths(target_dir: Path, recurse: bool, extensions: tuple[str, ...]) -> Iterator[Path]:
    if not recurse:
        with os.scandir(target_dir) as entries:
            yield from (target_dir / entry.name for entry in entries if entry.name.lower().endswith(extensions))
        return
    for root, directories, files in os.walk(target_dir, followlinks=False, onerror=_raise_walk_error):
        directory = Path(root)
        if directory == target_dir:
            directories[:] = [name for name in directories if os.path.normcase(name) != "original"]
        yield from (directory / name for name in files if name.lower().endswith(extensions))


def discover_video_files(target_dir: Path, recurse: bool, extensions: tuple[str, ...]) -> list[Path]:
    """Sort videos before encoding so new outputs cannot re-enter the batch.

    Example: ``discover_video_files(Path("."), True, (".mp4",))``
    """
    candidates = _candidate_paths(target_dir, recurse, extensions)
    # A bare dotfile like ".mp4" matches the cheap name filter but has no suffix.
    return sorted(
        (path for path in candidates if path.suffix.lower() in extensions and path.is_file()),
        key=lambda path: path.relative_to(target_dir).as_posix(),
    )

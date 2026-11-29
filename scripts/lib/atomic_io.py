"""Atomic file-write helper for generated index files."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def _default_file_mode() -> int:
    """Return default file permissions without mutating process-global umask."""
    try:
        status = Path("/proc/self/status").read_text(encoding="utf-8")
    except OSError:
        return 0o644
    for line in status.splitlines():
        if line.startswith("Umask:"):
            _, _, raw = line.partition(":")
            try:
                return 0o666 & ~int(raw.strip(), 8)
            except ValueError:
                return 0o644
    return 0o644


def atomic_write_text(
    path: Path | str,
    text: str,
    encoding: str = "utf-8",
    *,
    mode: int | None = None,
    fsync: bool = True,
) -> None:
    """Write *text* to *path* so a reader sees the old file or the new one.

    A temporary file is written in the same directory and renamed over the
    target.  This guarantees that concurrent readers never observe a
    partially-written file.

    Args:
        path: Destination file path.
        text: Content to write.
        encoding: Text encoding (default ``utf-8``).
        mode: Optional POSIX permission bits (e.g. ``0o600``). When ``None``,
            preserves the existing file's mode or applies the default mode.
        fsync: When ``True`` (default), call ``os.fsync`` before replace.

    Raises:
        OSError: On any I/O failure (including ``PermissionError``).
            The original file, if present, is left untouched.
    """
    target = Path(path)
    fd = -1
    tmp_path: str | None = None
    try:
        fd, tmp_path = tempfile.mkstemp(
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
        )
        data = text.encode(encoding)
        with os.fdopen(fd, "wb") as f:
            fd = -1  # fdopen now owns closing the descriptor
            f.write(data)
            f.flush()
            if fsync:
                os.fsync(f.fileno())

        # Apply explicit mode, preserve existing permissions, or use default without mutating umask.
        if mode is not None:
            target_mode = mode
        else:
            try:
                target_mode = target.stat().st_mode & 0o7777
            except FileNotFoundError:
                target_mode = _default_file_mode()
        try:
            os.chmod(tmp_path, target_mode)
        except OSError:
            pass

        os.replace(tmp_path, target)
        tmp_path = None  # rename succeeded; nothing to clean up

        # Touch the file so its mtime is >= the directory mtime that the
        # rename just updated.  Without this, freshness checks that compare
        # the file against its parent directory see the file as older.
        os.utime(target)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise

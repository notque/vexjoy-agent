"""Atomic file-write helper for hook state and cache files.

Stdlib-only for fast hook startup: writes to a same-directory temporary file
via ``tempfile.mkstemp``, encodes as UTF-8, optionally ``os.fsync``s, preserves
file permissions (or applies an explicit *mode*), and swaps via ``os.replace``.
Any failure (including ``KeyboardInterrupt`` / ``BaseException``) closes the
descriptor and removes the temporary file without touching the target.
"""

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
    *,
    mode: int | None = None,
    fsync: bool = True,
    encoding: str = "utf-8",
) -> None:
    """Atomically write *text* to *path* using mkstemp + fsync + os.replace.

    Args:
        path: Destination file path. Its parent directory must already exist.
        text: Content to write.
        mode: Optional POSIX permission bits (e.g. ``0o600``). When ``None``,
            preserves the existing file's mode or applies the default mode.
        fsync: When ``True`` (default), flush and ``os.fsync`` before replace.
        encoding: Text encoding (default ``utf-8``).
    """
    target = Path(path)
    fd = -1
    tmp_path: str | None = None
    try:
        fd, tmp_path = tempfile.mkstemp(
            dir=str(target.parent),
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
        tmp_path = None
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise

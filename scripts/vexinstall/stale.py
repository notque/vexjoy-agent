"""Tell a user edit from an outdated copy.

A copy whose hash differs from the ledger is not always edited: someone may have copied a repo
version into it by hand, or added a file beside the ones the engine placed. This module compares
each file with every version its source path has had in git. Only bytes that match none of them
count as an edit.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from . import gitutil
from .common import file_sha256, iter_tree_files

_SHOWN = 3
EDITED_REASON = "user-edited copy; not replaced"
UNKNOWN_REASON = "changed copy, and no git history to tell an old version from an edit; not replaced"


@dataclass(frozen=True)
class CopyState:
    """What an installed copy holds that its source does not."""

    edited: tuple[str, ...] = ()  # the source ships or shipped the path, never with these bytes
    outdated: tuple[str, ...] = ()  # an older version of a shipped file, or a file the source dropped
    added: tuple[str, ...] = ()  # the source never had the path


def _blob_ids(data: bytes) -> set[str]:
    """Git blob ids of *data* as it is and with LF line ends (a checkout may write CRLF)."""
    forms = {data, data.replace(b"\r\n", b"\n")}
    # Git's object id, not a security hash.
    return {hashlib.sha1(b"blob %d\0" % len(d) + d, usedforsecurity=False).hexdigest() for d in forms}


def inspect(dest: Path, source: Path, files: tuple[str, ...] | None) -> CopyState | None:
    """Compare the copy at *dest* with *source* and its git history.

    Returns None when that cannot be decided (no git history, an unreadable file, a file where a
    dir belongs). The caller must then treat the copy as edited.
    """
    single = source.is_file()
    if dest.is_file() != single or not (single or dest.is_dir()):
        return None
    root = source.parent if single else source
    history = gitutil.path_history(root, source.name if single else ".")
    if not history:
        return None
    shipped = {source.name} if single else set(files if files is not None else iter_tree_files(source))
    edited: list[str] = []
    outdated: list[str] = []
    added: list[str] = []
    try:
        for rel in [source.name] if single else iter_tree_files(dest):
            path = dest if single else dest / rel
            if rel in shipped and file_sha256(path) == file_sha256(root / rel):
                continue
            if rel not in shipped and rel not in history:
                added.append(rel)
            elif not _blob_ids(path.read_bytes()) & history.get(rel, frozenset()):
                edited.append(rel)
            else:
                outdated.append(rel)
    except OSError:
        return None
    return CopyState(edited=tuple(edited), outdated=tuple(outdated), added=tuple(added))


def edited_reason(state: CopyState | None) -> str:
    """Skip reason for a copy that stays: the edited files, or that nothing could be compared."""
    if state is None:
        return UNKNOWN_REASON
    more = len(state.edited) - _SHOWN
    names = ", ".join(state.edited[:_SHOWN]) + (f" and {more} more" if more > 0 else "")
    return f"{EDITED_REASON} (edited: {names})"

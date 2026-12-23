"""Tell a user edit from an outdated copy.

A copy whose hash differs from the ledger is not always edited: someone may have copied a repo
version into it by hand, or added a file beside the ones the engine placed. This module compares
each file with every version its source path has had in git. Only bytes that match none of them
count as an edit.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import gitutil
from .common import file_sha256, is_ignored_name, iter_tree_files, tree_sha256

_SHOWN = 3
OUTDATED_REASON = "older repo version"
EDITED_REASON = "user-edited copy; not replaced"
UNSAFE_REASON = "a replace would lose files of yours; not replaced"
UNKNOWN_REASON = "changed copy that could not be compared with its source; not replaced"


@dataclass(frozen=True)
class CopyState:
    """How an installed copy differs from its source."""

    edited: tuple[str, ...] = ()  # the source ships or shipped the path, never with these bytes
    outdated: tuple[str, ...] = ()  # an older version of a shipped file, or a file the source dropped
    added: tuple[str, ...] = ()  # the source never had the path
    missing: tuple[str, ...] = ()  # the source ships it and the copy lacks it: deleted, or new in the source
    unsafe: tuple[str, ...] = ()  # what a replace cannot carry over, each with the cause


def _blob_ids(data: bytes) -> set[str]:
    """Git blob ids of *data* as it is and with LF line ends (a checkout may write CRLF)."""
    forms = {data, data.replace(b"\r\n", b"\n")}
    # Git's object id, not a security hash.
    return {hashlib.sha1(b"blob %d\0" % len(d) + d, usedforsecurity=False).hexdigest() for d in forms}


def _is_link(path: str) -> bool:
    return os.path.islink(path) or getattr(os.path, "isjunction", lambda _p: False)(path)


def _clashes(added: list[str], shipped: set[str]) -> list[str]:
    """Added files whose path the source now needs. Case is ignored: Windows and macOS do too."""
    files = {p.casefold() for p in shipped}
    dirs = {str(d).casefold() for p in shipped for d in PurePosixPath(p).parents}
    out = []
    for rel in added:
        parents = {str(d).casefold() for d in PurePosixPath(rel).parents}
        if rel.casefold() in files | dirs or parents & files:
            out.append(f"{rel}: the source ships the same path")
    return out


def uncarried(dest: Path, added: list[str] | None = None, owned: Collection[str] = ()) -> list[str]:
    """Links, git repos, and the user's own npm packages in *dest*: copying single files would lose them.

    The tree hash sees none of these, so a copy that equals its ledger hash can still hold them. *owned* are
    the paths of installed entries inside *dest*; a link at one of them is the engine's.
    """
    out = []
    for dirpath, dirnames, filenames in os.walk(dest, followlinks=False):
        rel_dir = os.path.relpath(dirpath, dest).replace(os.sep, "/")
        prefix = "" if rel_dir == "." else rel_dir + "/"
        for name in sorted(dirnames + filenames):
            if name == ".git":
                out.append(f"{prefix}{name}: a git repo")
            elif name == "node_modules" and f"{prefix}package.json" in (added or ()):
                out.append(f"{prefix}{name}: packages you installed")
            elif os.path.join(dirpath, name) in owned or is_ignored_name(name):
                continue
            elif _is_link(os.path.join(dirpath, name)):
                out.append(f"{prefix}{name}: a link")
        dirnames[:] = [d for d in dirnames if not is_ignored_name(d) and not _is_link(os.path.join(dirpath, d))]
    return out


def inspect(
    dest: Path, source: Path, files: tuple[str, ...] | None, quick: bool = False, placed: str | None = None
) -> CopyState | str:
    """Compare the copy at *dest* with *source* and its git history (*quick*: see ``path_history``).

    *placed* is the tree hash the engine recorded for this copy. When the copy without its added files still
    has it, nothing was edited, even where the bytes never reached this history (a branch merged by squash).

    Returns the cause as text when they cannot be compared. The caller must then keep the copy.
    """
    single = source.is_file()
    if dest.is_file() != single or not (single or dest.is_dir()):
        return "one is a file and the other a dir"
    root = source.parent if single else source
    try:
        listed = iter_tree_files(source) if files is None else files
        shipped = {source.name} if single else {r for r in listed if (source / r).is_file()}
        present = {source.name} if single else set(iter_tree_files(dest))
        ids: dict[str, set[str]] = {}  # the files that differ from the source
        for rel in sorted(present):
            path = dest if single else dest / rel
            if rel not in shipped or file_sha256(path) != file_sha256(root / rel):
                ids[rel] = _blob_ids(path.read_bytes())
    except OSError as exc:
        return f"cannot read {exc.filename}: {exc.strerror}"
    missing = tuple(sorted(shipped - present))
    if ids and not missing and not shipped & ids.keys():
        # Only extra files. When none of their bytes are in the repo, none is a file it dropped, so
        # an added file costs no history walk in every later session.
        if gitutil.has_any_blob(root, set().union(*ids.values())) is False:
            return CopyState(added=tuple(ids))
    history = gitutil.path_history(root, quick)
    if history is None:
        return "git log failed or was too slow"
    if not history:
        return "the source has no git history"
    edited: list[str] = []
    outdated: list[str] = []
    added: list[str] = []
    for rel, blobs in ids.items():
        if rel not in shipped and rel not in history:
            added.append(rel)
        elif blobs & history.get(rel, set()):
            outdated.append(rel)
        else:
            edited.append(rel)
    if edited and placed and not single and tree_sha256(dest, present - set(added)) == placed:
        outdated, edited = sorted(outdated + edited), []
    unsafe = [] if single else _clashes(added, shipped) + uncarried(dest, added)
    return CopyState(tuple(edited), tuple(outdated), tuple(added), missing, tuple(unsafe))


def _names(items: tuple[str, ...]) -> str:
    more = len(items) - _SHOWN
    return ", ".join(items[:_SHOWN]) + (f" and {more} more" if more > 0 else "")


def held_reason(state: CopyState | str) -> str | None:
    """Why the copy must stay, or None when a replace loses nothing."""
    if isinstance(state, str):
        return f"{UNKNOWN_REASON} ({state})"
    if state.edited:
        return f"{EDITED_REASON} (matches no repo version: {_names(state.edited)})"
    if state.unsafe:
        return f"{UNSAFE_REASON} ({_names(state.unsafe)})"
    return None


def replace_reason(state: CopyState) -> str:
    """What a replace of this copy does."""
    parts = []
    if state.outdated:
        parts.append(OUTDATED_REASON)
    if state.missing:
        parts.append(f"installs missing {_names(state.missing)}")
    if state.added:
        parts.append(f"keeps {len(state.added)} added file(s)")
    return "; ".join(parts)

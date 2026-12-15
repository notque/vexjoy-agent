"""Receipts: verification evidence for claims, commits, and pull requests.

Pure functions plus thin git and file helpers, shared by hooks/receipts.py and
scripts/receipts.py. A receipt records one check run (test, lint, typecheck,
build): its kind, a statable outcome, and a git fingerprint of the working tree
when it ran. Comparing fingerprints later says exactly which files changed after
the last passing run, whatever tool changed them (Edit, Bash, or a subagent).

Rules for a statable outcome (a result a reader can check):
- the output has the tool's own result lines (`8 passed`, `All checks passed!`),
  or the command is one check with no chain or pipe, so its exit status is its own;
- one run per tool family in the command: two pytest runs sharing output can't
  be told apart;
- the output was not truncated and the run was not backgrounded or interrupted;
- zero tests run proves nothing (`no tests ran`, `[no test files]` alone).

Claim states: observed, stale (a later change), contradicted (the last run
failed), not established (no receipt; silent, since runs happen elsewhere too).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import time
from pathlib import Path

STATE_DIR = Path.home() / ".claude" / "state" / "receipts"
RETENTION_DAYS = 7
MAX_DIRTY = 2000
CODE_EXT = {
    ".py", ".pyi", ".go", ".rs", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".java", ".kt", ".rb",
    ".php", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".swift", ".sh", ".bash", ".zsh", ".sql", ".lua",
    ".scala", ".ex", ".exs", ".toml", ".yaml", ".yml", ".json", ".gd", ".vue", ".svelte",
}  # fmt: skip
KINDS = ("test", "lint", "typecheck", "build")

# ---------- command classification ----------

_WRAPPERS = re.compile(
    r"^(?:(?:\w+=\S*\s+)|(?:nice(?:\s+-n\s*-?\d+)?\s+)|(?:ionice(?:\s+-c\s*\d+)?(?:\s+-n\s*\d+)?\s+)"
    r"|(?:timeout\s+\S+\s+)|(?:time\s+)|(?:uv\s+run\s+)|(?:poetry\s+run\s+)|(?:pipenv\s+run\s+)"
    r"|(?:npx\s+)|(?:bunx\s+)|(?:pnpm\s+exec\s+)|(?:python3?(?:\.\d+)?\s+-m\s+))+"
)

# (family, kind, pattern on a single unwrapped segment)
_FAMILIES: list[tuple[str, str, re.Pattern[str]]] = [
    ("pytest", "test", re.compile(r"^(?:\S*/)?(?:pytest|py\.test)\b")),
    ("gotest", "test", re.compile(r"^go\s+test\b")),
    ("cargotest", "test", re.compile(r"^cargo\s+(?:test|nextest)\b")),
    ("jsrunner", "test", re.compile(r"^(?:(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test\b|bun\s+test\b|jest\b|vitest\b)")),
    ("maketest", "test", re.compile(r"^make\s+(?:\S+\s+)*(?:test|check)\b")),
    ("unittest", "test", re.compile(r"^unittest\b")),
    ("ruffcheck", "lint", re.compile(r"^ruff\s+check\b")),
    ("ruffformat", "lint", re.compile(r"^ruff\s+format\b.*--check\b")),
    ("eslint", "lint", re.compile(r"^eslint\b")),
    ("prettier", "lint", re.compile(r"^prettier\b.*--check\b")),
    ("golangci", "lint", re.compile(r"^golangci-lint\s+run\b")),
    ("govet", "lint", re.compile(r"^go\s+vet\b")),
    ("shellcheck", "lint", re.compile(r"^shellcheck\b")),
    ("mypy", "typecheck", re.compile(r"^mypy\b")),
    ("pyright", "typecheck", re.compile(r"^pyright\b")),
    ("tsc", "typecheck", re.compile(r"^tsc\b")),
    ("gobuild", "build", re.compile(r"^go\s+build\b")),
    ("cargobuild", "build", re.compile(r"^cargo\s+(?:build|check)\b")),
    ("jsbuild", "build", re.compile(r"^(?:npm|pnpm|yarn|bun)\s+run\s+build\b")),
]
FAMILY_KIND = {f: k for f, k, _ in _FAMILIES}


def split_chain(command: str) -> tuple[list[str], bool]:
    """Split a shell command into segments; report whether any segment pipes."""
    parts = re.split(r"\s*(?:&&|\|\||;|\n)\s*", command)
    segs: list[str] = []
    piped = False
    for part in parts:
        pieces = re.split(r"(?<!\|)\|(?!\|)", part)
        if len(pieces) > 1:
            piped = True
        segs.extend(p.strip() for p in pieces if p.strip())
    return segs, piped


def classify(command: str) -> list[str]:
    """Tool families run by the command, in order (duplicates kept)."""
    segs, _ = split_chain(command)
    out = []
    for seg in segs:
        s = _WRAPPERS.sub("", seg.strip())
        if s.startswith("cd "):
            continue
        for fam, _kind, pat in _FAMILIES:
            if pat.search(s):
                out.append(fam)
                break
    return out


def is_check_command(command: str) -> bool:
    return bool(classify(command))


# ---------- outcome parsing ----------

_TRUNCATED = re.compile(
    r"(?i)\[\.\.\.\s*truncated|output (?:was )?truncated|output too large|\.\.\. \[\d+ (?:lines|characters) truncated"
)


ZERO = "zero"  # the run proved nothing: no tests ran


def _pytest(out: str) -> str | None:
    if re.search(r"\bno tests ran\b|collected 0 items", out) and not re.search(r"\b[1-9]\d* (?:passed|failed)", out):
        return ZERO
    if re.search(r"\b[1-9]\d* (?:failed|errors?)\b", out):
        return "failed"
    if re.search(r"\b[1-9]\d* passed\b", out):
        return "passed"
    return None  # includes "no tests ran"


def _gotest(out: str) -> str | None:
    if re.search(r"(?m)^(?:FAIL\b|--- FAIL)", out):
        return "failed"
    if re.search(r"(?m)^ok\s+\S+", out):
        return "passed"
    if "[no test files]" in out:
        return ZERO
    return None


def _cargotest(out: str) -> str | None:
    res = re.findall(r"test result: (ok|FAILED)\. (\d+) passed; (\d+) failed", out)
    if not res:
        return None
    if any(r[0] == "FAILED" or int(r[2]) for r in res):
        return "failed"
    return "passed" if sum(int(r[1]) for r in res) else None


def _jsrunner(out: str) -> str | None:
    if re.search(r"(?m)^\s*Tests?:?\s+.*\b[1-9]\d* failed\b|^\s*[1-9]\d* fail\b", out):
        return "failed"
    if re.search(r"(?m)^\s*Tests?:?\s+.*\b[1-9]\d* passed\b|^\s*[1-9]\d* pass\b|Test Files\s+\d+ passed", out):
        return "passed"
    return None


def _ruffcheck(out: str) -> str | None:
    if re.search(r"Found [1-9]\d* errors?", out):
        return "failed"
    if "All checks passed!" in out:
        return "passed"
    return None


def _ruffformat(out: str) -> str | None:
    if re.search(r"(?i)would reformat|would be reformatted", out):
        return "failed"
    if re.search(r"\d+ files? already formatted", out):
        return "passed"
    return None


def _mypy(out: str) -> str | None:
    if re.search(r"Found [1-9]\d* errors? in", out):
        return "failed"
    if "Success: no issues found" in out:
        return "passed"
    return None


def _prettier(out: str) -> str | None:
    if re.search(r"Code style issues found", out):
        return "failed"
    if "All matched files use Prettier code style!" in out:
        return "passed"
    return None


_PARSERS = {
    "pytest": _pytest,
    "unittest": lambda o: (
        "failed" if re.search(r"(?m)^FAILED \(", o) else ("passed" if re.search(r"(?m)^OK\b", o) else None)
    ),
    "gotest": _gotest,
    "cargotest": _cargotest,
    "jsrunner": _jsrunner,
    "ruffcheck": _ruffcheck,
    "ruffformat": _ruffformat,
    "mypy": _mypy,
    "prettier": _prettier,
}


def parse_outcomes(command: str, output: str, succeeded: bool | None, background: bool = False) -> dict:
    """Outcome per kind with the reason any kind is not statable.

    Returns {"kinds": {kind: "passed"|"failed"}, "families": [...], "not_statable": {family: reason}}.
    """
    fams = classify(command)
    result: dict = {"kinds": {}, "families": fams, "not_statable": {}}
    if not fams:
        return result
    if background:
        result["not_statable"] = dict.fromkeys(fams, "background")
        return result
    if _TRUNCATED.search(output or ""):
        result["not_statable"] = dict.fromkeys(fams, "truncated")
        return result
    segs, piped = split_chain(command)
    single = len(segs) - sum(1 for s in segs if _WRAPPERS.sub("", s).startswith("cd ")) == 1 and not piped
    # In a pure `&&` chain a later check only runs when every earlier one exited 0.
    and_only = not re.search(r";|\|\||\n", command)
    pending_silent: list[str] = []
    by_kind: dict[str, list[str]] = {}
    for fam in fams:
        if fams.count(fam) > 1:
            result["not_statable"][fam] = "repeated in one command"
            continue
        parser = _PARSERS.get(fam)
        outcome = parser(output or "") if parser else None
        if outcome == ZERO:
            result["not_statable"][fam] = "no tests ran"
            continue
        if outcome is None and single and succeeded is not None:
            outcome = "passed" if succeeded else "failed"  # exit status is this check's own
        if outcome is None and and_only and not piped and succeeded:
            outcome = "passed"  # the whole && chain exited 0, so each check in it did
        if outcome is None:
            pending_silent.append(fam)
            continue
        if and_only:
            for earlier in pending_silent:  # it ran, so every earlier check exited 0
                by_kind.setdefault(FAMILY_KIND[earlier], []).append("passed")
            pending_silent = []
        by_kind.setdefault(FAMILY_KIND[fam], []).append(outcome)
    for fam in pending_silent:
        result["not_statable"][fam] = "no result lines" if not single else "unknown exit"
    for kind, outs in by_kind.items():
        result["kinds"][kind] = "failed" if "failed" in outs else "passed"
    return result


# ---------- git fingerprints ----------


def _git(cwd: str | Path, *args: str, input_text: str | None = None, timeout: int = 10) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), *args], capture_output=True, text=True, input=input_text, timeout=timeout
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def repo_root(cwd: str | Path) -> str | None:
    out = _git(cwd, "rev-parse", "--show-toplevel")
    return out.strip() if out else None


def _hash_paths(root: str, paths: list[str]) -> dict[str, str]:
    """Working-copy blob hash per path; '-' for a missing file."""
    present = [p for p in paths if os.path.isfile(os.path.join(root, p))]
    hashes: dict[str, str] = dict.fromkeys(paths, "-")
    if present:
        out = _git(root, "hash-object", "--stdin-paths", input_text="\n".join(present) + "\n", timeout=20)
        if out is None:
            return {}
        for p, h in zip(present, out.split(), strict=False):
            hashes[p] = h
    return hashes


def _porcelain_paths(root: str) -> list[str] | None:
    out = _git(root, "status", "--porcelain", "-z", "--untracked-files=all")
    if out is None:
        return None
    paths = []
    entries = out.split("\0")
    i = 0
    while i < len(entries):
        e = entries[i]
        if len(e) > 3:
            paths.append(e[3:])
            if e[0] in "RC":
                i += 1  # skip the rename source
        i += 1
    return paths


def fingerprint(cwd: str | Path) -> dict | None:
    """HEAD plus working-copy hashes of every dirty path. None outside a repo."""
    root = repo_root(cwd)
    if not root:
        return None
    head = _git(root, "rev-parse", "HEAD")
    paths = _porcelain_paths(root)
    if head is None or paths is None:
        return None
    capped = len(paths) > MAX_DIRTY
    return {"root": root, "head": head.strip(), "dirty": _hash_paths(root, paths[:MAX_DIRTY]), "capped": capped}


def _tree_blobs(root: str, rev: str, paths: list[str]) -> dict[str, str]:
    if not paths:
        return {}
    out = _git(root, "ls-tree", "-r", "-z", rev, "--", *paths, timeout=20)
    blobs: dict[str, str] = {}
    for entry in (out or "").split("\0"):
        if "\t" in entry:
            meta, path = entry.split("\t", 1)
            blobs[path] = meta.split()[2]
    return blobs


def changed_since(fp: dict, root: str | None = None) -> list[str] | None:
    """Paths whose content now differs from when `fp` was taken. None if unknown."""
    root = root or fp["root"]
    now_dirty = _porcelain_paths(root)
    since = _git(root, "diff", "--name-only", "-z", fp["head"])
    if now_dirty is None or since is None:
        return None
    candidates = sorted(set(fp["dirty"]) | set(now_dirty) | {p for p in since.split("\0") if p})
    now = _hash_paths(root, candidates)
    if not now and candidates:
        return None
    old_tree = _tree_blobs(root, fp["head"], [p for p in candidates if p not in fp["dirty"]])
    changed = []
    for p in candidates:
        then = fp["dirty"].get(p, old_tree.get(p, "-"))
        if now.get(p, "-") != then:
            changed.append(p)
    return changed


def is_code(path: str) -> bool:
    return Path(path).suffix.lower() in CODE_EXT


# ---------- receipt store ----------


def _session_file(session_id: str) -> Path | None:
    if not session_id or "/" in session_id or "\\" in session_id or session_id in (".", ".."):
        return None
    return STATE_DIR / f"{session_id}.jsonl"


def log_event(event: str, **fields) -> None:
    """Append one telemetry row (reason codes and counts only). Never raises."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        row = {"ts": round(time.time(), 3), "event": event, **fields}
        with (STATE_DIR / "events.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    except OSError:
        pass


def prune(now: float | None = None) -> int:
    now = now or time.time()
    removed = 0
    try:
        for f in STATE_DIR.glob("*.jsonl"):
            if f.name != "events.jsonl" and now - f.stat().st_mtime > RETENTION_DAYS * 86400:
                f.unlink()
                removed += 1
    except OSError:
        pass
    return removed


def save_receipt(session_id: str, receipt: dict) -> bool:
    path = _session_file(session_id)
    if path is None:
        return False
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(receipt, sort_keys=True) + "\n")
        return True
    except OSError:
        return False


def load_receipts(session_id: str, root: str | None = None) -> list[dict]:
    path = _session_file(session_id)
    if path is None or not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if root is None or r.get("fp", {}).get("root") == root:
            rows.append(r)
    return rows


def kind_status(receipts: list[dict]) -> dict[str, dict]:
    """Per kind: the last statable run, and the last passing one."""
    status: dict[str, dict] = {}
    for r in receipts:
        for kind, outcome in r.get("kinds", {}).items():
            s = status.setdefault(kind, {"last": None, "last_pass": None})
            s["last"] = {"outcome": outcome, "cmd": r.get("cmd", ""), "ts": r.get("ts"), "fp": r.get("fp")}
            if outcome == "passed":
                s["last_pass"] = s["last"]
    return status


def unverified(receipts: list[dict], root: str) -> dict[str, dict]:
    """Per kind with receipts: last outcome and code files changed after its last pass."""
    out: dict[str, dict] = {}
    for kind, s in kind_status(receipts).items():
        row: dict = {"last_outcome": s["last"]["outcome"], "last_cmd": s["last"]["cmd"], "changed": []}
        if s["last_pass"] and s["last_pass"]["fp"]:
            changed = changed_since(s["last_pass"]["fp"], root)
            row["changed"] = [p for p in (changed or []) if is_code(p)]
            row["unknown"] = changed is None
        else:
            row["no_pass"] = True
        out[kind] = row
    return out


# ---------- claims ----------

_CLAIM_PATTERNS = {
    "test": re.compile(
        r"(?i)\b(?:tests?|test suite|suite|pytest|go test|unit tests?|specs?)\b[^.\n]{0,60}?"
        r"\b(?:pass(?:es|ed|ing)?|green|succeed(?:s|ed)?)\b|\b[1-9]\d* (?:tests? )?passed\b"
    ),
    "lint": re.compile(
        r"(?i)\b(?:ruff|lint(?:s|ing|er)?|eslint|golangci-lint|format(?:ting)?(?: check)?|prettier)\b[^.\n]{0,40}?"
        r"\b(?:pass(?:es|ed)?|clean|green)\b|\ball checks passed\b"
    ),
    "typecheck": re.compile(
        r"(?i)\b(?:mypy|pyright|tsc|type ?checks?|typing|types)\b[^.\n]{0,30}?\b(?:pass(?:es|ed)?|clean|green)\b"
    ),
    "build": re.compile(r"(?i)\bbuilds?\b[^.\n]{0,20}?\b(?:pass(?:es|ed)?|succeed(?:s|ed)?|green|clean)\b"),
}
_NEGATION = re.compile(r"(?i)\b(?:not|never|without|unverified|unable|cannot)\b|n't\b|\b[1-9]\d* (?:failed|errors?)\b")
_REMOTE = re.compile(r"(?i)\bCI\b|github actions|\bchecks? on the PR\b|\bpipeline\b")


def claim_sentences(text: str) -> list[tuple[str, str]]:
    """(kind, sentence) for each verification claim in prose. Code blocks are ignored."""
    prose = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    prose = prose.replace("`", "")
    out = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", prose):
        s = sent.strip(" |-*>#\t")
        if len(s) < 6 or _NEGATION.search(s) or _REMOTE.search(s):
            continue
        for kind, pat in _CLAIM_PATTERNS.items():
            if pat.search(s):
                out.append((kind, s[:200]))
    return out


def check_claims(text: str, receipts: list[dict], root: str) -> list[dict]:
    """State of each verification claim against this session's receipts."""
    if not receipts:
        return []
    status = kind_status(receipts)
    cache: dict[str, dict] = {}
    findings = []
    for kind, sentence in claim_sentences(text):
        s = status.get(kind)
        if not s or not s["last"]:
            findings.append({"kind": kind, "quote": sentence, "state": "not established"})
            continue
        if s["last"]["outcome"] == "failed":
            findings.append({"kind": kind, "quote": sentence, "state": "contradicted", "cmd": s["last"]["cmd"]})
            continue
        if kind not in cache:
            cache[kind] = unverified(receipts, root).get(kind, {})
        changed = cache[kind].get("changed", [])
        state = "stale" if changed else "observed"
        findings.append({"kind": kind, "quote": sentence, "state": state, "cmd": s["last"]["cmd"], "changed": changed})
    return findings


# ---------- outgoing text: leaks ----------

_ABS_PATH = re.compile(r"(?<![\w.~/])/(?:Users|home|private|var|tmp|mnt|srv|opt|root)/[^\s'\"`<>|)\]]*")
_WIN_ABS_PATH = re.compile(r"(?<![\w])[A-Za-z]:[\\/][^\s'\"`<>|)\]]*")


def path_leaks(text: str, home: str | None = None, repo: str | None = None) -> list[str]:
    """Home paths, the username, and absolute paths outside the repo, as they appear."""
    home = home or str(Path.home())
    user = re.split(r"[\\/]", home.rstrip("\\/"))[-1]
    hits: list[str] = []
    for m in [*_ABS_PATH.finditer(text or ""), *_WIN_ABS_PATH.finditer(text or "")]:
        p = m.group(0).rstrip(".,:;")
        if repo and (p == repo or p.startswith(repo.rstrip("/") + "/")):
            hits.append(p)  # the repo's own absolute path is still a home path
        elif p not in hits:
            hits.append(p)
    if len(user) >= 3 and re.search(rf"(?<![\w/.-]){re.escape(user)}(?![\w/.-])", text or ""):
        hits.append(f"username '{user}'")
    seen: list[str] = []
    for h in hits:
        if h not in seen:
            seen.append(h)
    return seen[:8]


def outgoing_text(command: str, cwd: str) -> tuple[str, str] | None:
    """(action, text) for commands that publish text: commits, PRs, issues, comments."""
    try:
        argv = shlex.split(command)
    except ValueError:
        return None
    action = None
    for i in range(len(argv) - 1):
        a, b = argv[i], argv[i + 1]
        if a == "git" and b == "commit":
            action = "commit"
        elif a == "gh" and b in ("pr", "issue") and i + 2 < len(argv):
            if argv[i + 2] in ("create", "edit", "comment", "review"):
                action = f"{b} {argv[i + 2]}"
        if action:
            rest = argv[i + 2 :]
            break
    if not action:
        return None
    parts: list[str] = []
    file_flags = {"--body-file", "-F", "--file"}
    text_flags = {"--body", "-b", "--title", "-t", "-m", "--message"}
    j = 0
    while j < len(rest):
        flag = rest[j]
        val = rest[j + 1] if j + 1 < len(rest) else None
        if "=" in flag and flag.split("=", 1)[0] in file_flags | text_flags:
            flag, val = flag.split("=", 1)
            j -= 1
        if action == "commit" and re.fullmatch(r"-[a-zA-Z]*m", flag):
            flag = "-m"  # combined short flags, e.g. `git commit -am msg`
        if flag in text_flags and val is not None:
            parts.append(val)
            j += 2
            continue
        if flag in file_flags and val and val != "-":
            path = Path(val) if os.path.isabs(val) else Path(cwd) / val
            try:
                if path.is_file() and path.stat().st_size < 200_000:
                    parts.append(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass
            j += 2
            continue
        j += 1
    return action, "\n".join(parts)


# ---------- transcripts ----------

KNOWN_RECORD_TYPES = {
    "user", "assistant", "system", "summary", "attachment", "progress", "file-history-snapshot",
    "file-history-delta", "queue-operation", "mode", "permission-mode", "session-owner", "bridge-session",
    "api-request", "api-request-route", "api-request-blob", "api-request-shape", "atis-latch", "last-prompt",
    "ai-title", "tools-used", "data-flow-records", "custom-title", "tag", "pr-link",
}  # fmt: skip


def read_tail(path: str | Path, max_bytes: int = 512_000) -> list[dict]:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            data = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    lines = data.splitlines()
    if size > max_bytes and lines:
        lines = lines[1:]  # first line is likely partial
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def transcript_format(rows: list[dict]) -> str:
    """Name the harness that wrote ``rows``: claude, codex, antigravity, or unknown."""
    for row in reversed(rows[-50:]):
        t = row.get("type")
        if t in ("PLANNER_RESPONSE", "USER_INPUT", "GENERIC", "SYSTEM_MESSAGE") and "step_index" in row:
            return "antigravity"
        if t in ("response_item", "event_msg", "session_meta", "turn_context"):
            return "codex"
        if t in ("assistant", "user") and isinstance(row.get("message"), dict):
            return "claude"
    return "unknown"


def _claude_last_text(rows: list[dict]) -> str:
    last_id = None
    texts: dict[str, list[str]] = {}
    for row in rows:
        if row.get("type") != "assistant" or row.get("isSidechain"):
            continue
        msg = row.get("message") or {}
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        blocks = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        if not blocks:
            continue
        mid = msg.get("id") or row.get("uuid") or str(len(texts))
        texts.setdefault(mid, []).extend(blocks)
        last_id = mid
    return "\n".join(texts.get(last_id, [])) if last_id else ""


def _codex_last_text(rows: list[dict]) -> str:
    for row in reversed(rows):
        payload = row.get("payload")
        if row.get("type") != "response_item" or not isinstance(payload, dict):
            continue
        if payload.get("type") != "message" or payload.get("role") != "assistant":
            continue
        content = payload.get("content")
        if isinstance(content, list):
            parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "output_text"]
            if any(parts):
                return "\n".join(parts)
    return ""


def _antigravity_last_text(rows: list[dict]) -> str:
    for row in reversed(rows):
        if row.get("type") == "PLANNER_RESPONSE" and row.get("source") == "MODEL":
            content = row.get("content")
            if isinstance(content, str) and content.strip():
                return content
    return ""


def last_assistant_text(rows: list[dict]) -> str:
    """Text of the final assistant message in a Claude, Codex, or Antigravity transcript."""
    fmt = transcript_format(rows)
    if fmt == "codex":
        return _codex_last_text(rows)
    if fmt == "antigravity":
        return _antigravity_last_text(rows)
    return _claude_last_text(rows)


def unknown_record_types(rows: list[dict]) -> dict[str, int]:
    """Claude record types this module has not seen; other harnesses' transcripts report none."""
    counts: dict[str, int] = {}
    if transcript_format(rows) not in ("claude", "unknown"):
        return counts
    for row in rows:
        t = row.get("type")
        if isinstance(t, str) and t not in KNOWN_RECORD_TYPES:
            counts[t] = counts.get(t, 0) + 1
    return counts


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]

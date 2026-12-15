#!/usr/bin/env python3
"""Post-rebase contract drift check (combined-intent check).

A clean rebase can still break a branch: upstream changed a function the
branch calls, and git saw no textual conflict. This script lists public
symbols (Go, Python, TypeScript/JavaScript) whose definition changed upstream
since the branch's base, then reports the ones the branch's own added lines
import or call. Each overlap needs a contract-verification pass.

Ranges:
  upstream delta  = base..upstream   (what upstream changed under the branch)
  branch delta    = onto..HEAD       (the branch's own commits)
  onto            = merge-base(HEAD, upstream)
  base            = --base, else the pre-rebase base from the branch reflog
                    (merge-base of the tip before the latest rebase and
                    upstream), else onto (pre-rebase mode: base == onto).

Upstream ref: --upstream, else the first of origin/main, origin/master, main,
master that resolves. The script never fetches.

Usage:
    python3 scripts/check-rebase-contract-drift.py
    python3 scripts/check-rebase-contract-drift.py --json
    python3 scripts/check-rebase-contract-drift.py --upstream origin/main --base <sha>
    python3 scripts/check-rebase-contract-drift.py --strict

Output: text summary, or JSON with --json. One structured telemetry line
goes to stderr on every run; --telemetry-log PATH also appends it as JSONL.

Exit codes:
    0 = advisory (default), clean, or skipped
    1 = --strict and at least one high-confidence overlap
    2 = usage error
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

SCRIPT_NAME = "check-rebase-contract-drift"

LANG_BY_EXT = {
    ".go": "go",
    ".py": "python",
    ".ts": "tsjs",
    ".tsx": "tsjs",
    ".mts": "tsjs",
    ".cts": "tsjs",
    ".js": "tsjs",
    ".jsx": "tsjs",
    ".mjs": "tsjs",
    ".cjs": "tsjs",
}
VENDOR_PARTS = {"node_modules", "vendor", "dist", "build", "third_party", ".venv", "venv", "__pycache__"}
UPSTREAM_CANDIDATES = ("origin/main", "origin/master", "main", "master")
# Names so generic that a token match says nothing about a contract.
GENERIC_NAMES = {"main", "init", "__init__", "__main__", "constructor", "default", "setUp", "tearDown", "toString"}
MAX_REFS_PER_SYMBOL = 5


@dataclass
class Sym:
    """One public symbol definition at one revision."""

    name: str  # qualified, e.g. "Store.get"
    sig: str
    body: str
    line: int
    member: bool  # method: references need ".name"


# --- git plumbing ------------------------------------------------------------


def _git(repo: str, *args: str, stdin: bytes | None = None) -> tuple[int, bytes]:
    try:
        proc = subprocess.run(
            ["git", "-C", repo, *args],
            input=stdin,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return 127, b""
    return proc.returncode, proc.stdout


def _git_text(repo: str, *args: str) -> str | None:
    rc, out = _git(repo, *args)
    if rc != 0:
        return None
    return out.decode("utf-8", errors="replace").strip()


def _rev(repo: str, ref: str) -> str | None:
    return _git_text(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")


def _merge_base(repo: str, a: str, b: str) -> str | None:
    return _git_text(repo, "merge-base", a, b)


def _is_ancestor(repo: str, a: str, b: str) -> bool:
    rc, _ = _git(repo, "merge-base", "--is-ancestor", a, b)
    return rc == 0


def resolve_upstream(repo: str, explicit: str | None) -> tuple[str | None, str | None, str]:
    """Return (ref, sha, reason_code). Never fetches."""
    if explicit:
        sha = _rev(repo, explicit)
        return (explicit, sha, "upstream_explicit") if sha else (explicit, None, "upstream_explicit_missing")
    for i, ref in enumerate(UPSTREAM_CANDIDATES):
        sha = _rev(repo, ref)
        if sha:
            if i == 0:
                return ref, sha, "upstream_origin_main"
            return ref, sha, "upstream_fallback_" + ref.replace("/", "_")
    return None, None, "upstream_missing"


def _reflog_pre_rebase_tips(repo: str) -> tuple[list[str], str]:
    """Branch tips just before each rebase, newest first, with a reason code."""
    branch = _git_text(repo, "symbolic-ref", "--quiet", "--short", "HEAD")
    if not branch:
        return [], "base_detached_head"
    raw = _git_text(repo, "reflog", "show", "--format=%H%x09%gs", f"refs/heads/{branch}", "--")
    if not raw:
        return [], "base_reflog_empty"
    entries = [line.split("\t", 1) for line in raw.splitlines() if "\t" in line]
    tips = [
        entries[i + 1][0]
        for i, (_sha, subject) in enumerate(entries)
        if "rebase" in subject and "(finish)" in subject and i + 1 < len(entries)
    ]
    return tips, "base_reflog_pre_rebase" if tips else "base_no_rebase_in_reflog"


def resolve_base(repo: str, upstream_sha: str, explicit: str | None) -> dict:
    """Return {base, onto, reason_codes}; base is None when nothing resolves.

    Walks rebases newest first and takes the first one that moved the branch
    base. A later rebase that only squashed or reordered commits (same base)
    is skipped, so it cannot hide the drift from the real rebase before it.
    """
    reasons: list[str] = []
    onto = _merge_base(repo, "HEAD", upstream_sha)
    if not onto:
        return {"base": None, "onto": None, "reason_codes": ["no_merge_base"]}
    if explicit:
        sha = _rev(repo, explicit)
        if sha:
            return {"base": sha, "onto": onto, "reason_codes": ["base_explicit"]}
        reasons.append("base_explicit_missing")
    tips, reason = _reflog_pre_rebase_tips(repo)
    reasons.append(reason)
    for idx, old_tip in enumerate(tips):
        old_base = _merge_base(repo, old_tip, upstream_sha)
        if old_base and old_base != onto and _is_ancestor(repo, old_base, onto):
            if idx:
                reasons.append("base_reflog_skipped_noop_rebase")
            return {"base": old_base, "onto": onto, "reason_codes": reasons}
    if tips:
        reasons.append("base_reflog_rebase_noop")
    reasons.append("base_merge_base")
    return {"base": onto, "onto": onto, "reason_codes": reasons}


def _lang(path: str) -> str | None:
    parts = path.split("/")
    if any(p in VENDOR_PARTS for p in parts[:-1]):
        return None
    return LANG_BY_EXT.get(Path(path).suffix)


def changed_files(repo: str, base: str, upstream: str) -> list[tuple[str, str, str]]:
    """(lang, old_path, new_path) for modified, renamed, or deleted source files.

    Added files are skipped: a symbol new upstream cannot be one the branch
    already depended on.
    """
    raw = _git_text(repo, "diff", "--name-status", "-M", "--no-color", base, upstream)
    out: list[tuple[str, str, str]] = []
    for line in (raw or "").splitlines():
        parts = line.split("\t")
        status = parts[0][:1]
        if status == "A" or len(parts) < 2:
            continue
        old_path = parts[1]
        new_path = parts[2] if status in ("R", "C") and len(parts) > 2 else old_path
        lang = _lang(new_path) or _lang(old_path)
        if lang:
            out.append((lang, old_path, "" if status == "D" else new_path))
    return out


def read_blobs(repo: str, specs: list[str]) -> dict[str, str]:
    """Read many `rev:path` blobs with one `git cat-file --batch` call."""
    if not specs:
        return {}
    rc, out = _git(repo, "cat-file", "--batch", stdin=("\n".join(specs) + "\n").encode())
    if rc != 0:
        return {}
    blobs: dict[str, str] = {}
    pos = 0
    for spec in specs:
        nl = out.index(b"\n", pos)
        header = out[pos:nl].decode(errors="replace").split()
        pos = nl + 1
        if len(header) == 3 and header[1] == "blob":
            size = int(header[2])
            blobs[spec] = out[pos : pos + size].decode("utf-8", errors="replace")
            pos += size + 1
    return blobs


# --- symbol extraction -------------------------------------------------------


def _norm(text: str) -> str:
    return " ".join(text.split())


def _sig_until_brace(lines: list[str]) -> str:
    acc: list[str] = []
    for line in lines[:8]:
        if "{" in line:
            acc.append(line.split("{", 1)[0])
            break
        acc.append(line)
    return _norm(" ".join(acc))


def _segments(lines: list[str], is_start) -> list[tuple[int, int]]:
    """Split source into top-level segments: [start, end) line indexes.

    A segment starts at a line `is_start` accepts and ends at the next
    column-0 line that is not blank and not a closing bracket.
    """
    segs: list[tuple[int, int]] = []
    start: int | None = None
    for i, line in enumerate(lines):
        top = bool(line) and not line[0].isspace() and line[0] not in "})]"
        if top:
            if start is not None:
                segs.append((start, i))
                start = None
            if is_start(line):
                start = i
    if start is not None:
        segs.append((start, len(lines)))
    return segs


def python_symbols(src: str) -> dict[str, Sym] | None:
    """Public Python symbols via ast; None when the source does not parse."""
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError):
        return None
    lines = src.splitlines()

    def seg(node: ast.AST) -> str:
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        return "\n".join(lines[start - 1 : node.end_lineno])

    def fsig(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
        ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
        decos = "".join(f"@{ast.unparse(d)} " for d in node.decorator_list)
        return f"{decos}def {node.name}({ast.unparse(node.args)}){ret}"

    out: dict[str, Sym] = {}
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in tree.body:
        if isinstance(node, funcs) and not node.name.startswith("_"):
            out[node.name] = Sym(node.name, fsig(node), seg(node), node.lineno, False)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            sig_parts = [f"class {node.name}({bases})"]
            body_parts = list(sig_parts)
            for item in node.body:
                if isinstance(item, funcs):
                    if item.name == "__init__":
                        sig_parts.append(fsig(item))
                        body_parts.append(seg(item))
                    elif not item.name.startswith("_"):
                        qn = f"{node.name}.{item.name}"
                        out[qn] = Sym(qn, fsig(item), seg(item), item.lineno, True)
                else:
                    body_parts.append(seg(item))
            out[node.name] = Sym(node.name, "\n".join(sig_parts), "\n".join(body_parts), node.lineno, False)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            text = seg(node)
            for t in targets:
                if isinstance(t, ast.Name) and not t.id.startswith("_"):
                    out[t.id] = Sym(t.id, text, text, node.lineno, False)
    return out


_GO_FUNC = re.compile(r"^func\s+(?:\((?P<recv>[^)]*)\)\s*)?(?P<name>[A-Za-z_]\w*)")
_GO_DECL = re.compile(r"^(?:type|var|const)\s+(?P<name>[A-Za-z_]\w*)")
_GO_BLOCK = re.compile(r"^(?:type|var|const)\s*\(")
_GO_BLOCK_ITEM = re.compile(r"^\s+(?P<name>[A-Z]\w*)\b")
_GO_RECV_TYPE = re.compile(r"\*?\s*(?P<t>[A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*$")


def go_symbols(src: str) -> dict[str, Sym]:
    """Exported Go functions, methods, types, vars, and consts."""
    lines = src.splitlines()
    out: dict[str, Sym] = {}

    def is_start(line: str) -> bool:
        return bool(_GO_FUNC.match(line) or _GO_DECL.match(line) or _GO_BLOCK.match(line))

    for start, end in _segments(lines, is_start):
        block = lines[start:end]
        head = block[0]
        body = "\n".join(block)
        if _GO_BLOCK.match(head):
            for off, item in enumerate(block[1:], start=1):
                m = _GO_BLOCK_ITEM.match(item)
                if m:
                    out[m["name"]] = Sym(m["name"], _norm(item), _norm(item), start + off + 1, False)
            continue
        m = _GO_FUNC.match(head)
        if m:
            name = m["name"]
            if not name[0].isupper():
                continue
            recv = m["recv"]
            if recv:
                rt = _GO_RECV_TYPE.search(recv.strip())
                qn = f"{rt['t']}.{name}" if rt else name
                out[qn] = Sym(qn, _sig_until_brace(block), body, start + 1, True)
            else:
                out[name] = Sym(name, _sig_until_brace(block), body, start + 1, False)
            continue
        m = _GO_DECL.match(head)
        if m and m["name"][0].isupper():
            sig = body if head.startswith(("type", "const")) else _sig_until_brace(block)
            out[m["name"]] = Sym(m["name"], _norm(sig), body, start + 1, False)
    return out


_TS_EXPORT = re.compile(
    r"^export\s+(?:declare\s+)?(?:default\s+)?(?:async\s+)?(?:abstract\s+)?"
    r"(?:function\*?|class|const|let|var|interface|type|enum|namespace)\s+(?P<name>[A-Za-z_$][\w$]*)"
)
_TS_LOCAL = re.compile(
    r"^(?:declare\s+)?(?:async\s+)?(?:abstract\s+)?"
    r"(?:function\*?|class|const|let|var|interface|type|enum)\s+(?P<name>[A-Za-z_$][\w$]*)"
)
_TS_EXPORT_LIST = re.compile(r"^export\s*(?:type\s*)?\{(?P<names>[^}]*)\}")
_CJS_EXPORT = re.compile(r"^(?:module\.)?exports\.(?P<name>[A-Za-z_$][\w$]*)\s*=")
_CJS_OBJECT = re.compile(r"^module\.exports\s*=\s*\{(?P<names>[^}]*)\}")


def tsjs_symbols(src: str) -> dict[str, Sym]:
    """Exported TS/JS declarations, `export { a }` lists, and CommonJS exports."""
    lines = src.splitlines()
    exported: dict[str, Sym] = {}
    local: dict[str, Sym] = {}
    listed: set[str] = set()

    def is_start(line: str) -> bool:
        return bool(_TS_EXPORT.match(line) or _TS_LOCAL.match(line) or _CJS_EXPORT.match(line))

    for line in lines:
        m = _TS_EXPORT_LIST.match(line) or _CJS_OBJECT.match(line)
        if m:
            for part in m["names"].split(","):
                local_name = part.strip().split(" as ")[0].split(":")[0].strip()
                if local_name:
                    listed.add(local_name)
    for start, end in _segments(lines, is_start):
        block = lines[start:end]
        body = "\n".join(block)
        sym_sig = _sig_until_brace(block)
        for regex, bucket in ((_TS_EXPORT, exported), (_CJS_EXPORT, exported), (_TS_LOCAL, local)):
            m = regex.match(block[0])
            if m:
                bucket[m["name"]] = Sym(m["name"], sym_sig, body, start + 1, False)
                break
    for name in listed:
        if name in local and name not in exported:
            exported[name] = local[name]
    return exported


def extract(lang: str, src: str) -> dict[str, Sym] | None:
    if lang == "python":
        return python_symbols(src)
    if lang == "go":
        return go_symbols(src)
    return tsjs_symbols(src)


def diff_symbols(old: dict[str, Sym], new: dict[str, Sym]) -> list[tuple[str, str, Sym]]:
    """(change, qualified_name, sym) for symbols that changed or were removed."""
    out: list[tuple[str, str, Sym]] = []
    for name, osym in old.items():
        nsym = new.get(name)
        if nsym is None:
            out.append(("removed", name, osym))
        elif _norm(osym.sig) != _norm(nsym.sig):
            out.append(("signature_changed", name, nsym))
        elif _norm(osym.body) != _norm(nsym.body):
            out.append(("body_changed", name, nsym))
    return out


# --- branch side -------------------------------------------------------------

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")
_DEFINES = {
    "python": re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+(?P<name>\w+)"),
    "go": re.compile(r"^(?:func\s+(?:\([^)]*\)\s*)?|type\s+)(?P<name>\w+)"),
    "tsjs": re.compile(
        r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?|class|interface|type|enum|const|let|var)\s+(?P<name>[\w$]+)"
    ),
}
_IMPORT_LINE = {
    "python": re.compile(r"^\s*(?:from\s+\S+\s+)?import\b"),
    "go": re.compile(r"^\s*import\b"),
    "tsjs": re.compile(r"^\s*(?:import\b|export\s+.*\bfrom\b)|\brequire\s*\("),
}


def branch_added_lines(repo: str, onto: str) -> list[tuple[str, str, int, str]]:
    """(lang, path, line_no, text) for every line the branch added in onto..HEAD."""
    rc, out = _git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", onto, "HEAD")
    if rc != 0:
        return []
    rows: list[tuple[str, str, int, str]] = []
    path: str | None = None
    lang: str | None = None
    cur = 0
    for line in out.decode("utf-8", errors="replace").splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            lang = _lang(path) if path else None
        elif line.startswith("@@"):
            m = _HUNK.match(line)
            cur = int(m.group(1)) if m else 0
        elif line.startswith("+") and path and lang:
            rows.append((lang, path, cur, line[1:]))
            cur += 1
    return rows


def find_references(sym_name: str, member: bool, lang: str, rows: list[tuple[str, str, int, str]]) -> list[dict]:
    """Branch references to one symbol, each tagged import, call, or mention."""
    name = sym_name.rsplit(".", 1)[-1]
    esc = re.escape(name)
    if member:
        token = re.compile(rf"\.{esc}(?![\w$])")
        call = re.compile(rf"\.{esc}\s*\(")
    else:
        token = re.compile(rf"(?<![\w$]){esc}(?![\w$])")
        call = re.compile(rf"(?:\bnew\s+{esc}\b|(?<![\w$]){esc}\s*(?:\(|\{{|<[^>]*>\s*\(|\[[^\]]*\]\s*\())")
    refs: list[dict] = []
    for rlang, path, line_no, text in rows:
        if rlang != lang or not token.search(text):
            continue
        if _IMPORT_LINE[lang].search(text):
            kind = "import"
        elif call.search(text):
            kind = "call"
        else:
            kind = "mention"
        refs.append({"file": path, "line": line_no, "kind": kind})
    return refs


def _module_names(lang: str, upstream_path: str, upstream_src: str) -> tuple[str, str]:
    """(stem, qualifier) a caller uses to reach the upstream file.

    Python: module stem for both. Go: directory name (import path tail) and the
    `package` clause. TS/JS: file stem, or the directory for an index file.
    """
    path = Path(upstream_path)
    if lang == "go":
        m = re.search(r"^package\s+(\w+)", upstream_src, re.MULTILINE)
        return path.parent.name, m.group(1) if m else path.parent.name
    stem = path.parent.name if lang == "tsjs" and path.stem == "index" else path.stem
    return stem, stem


def has_binding(
    lang: str, sym_name: str, member: bool, upstream_path: str, upstream_src: str, ref_path: str, ref_src: str
) -> bool:
    """True when the referencing file is tied to the upstream module, not just to the name.

    Evidence: same file; same Go package directory; an import that names the
    symbol (or its class) from the upstream module; or a call qualified by the
    module, package, or an alias of it. Name-only matches (`subprocess.run(`
    against an upstream `run`) have none.
    """
    if ref_path == upstream_path:
        return True
    if lang == "go" and Path(ref_path).parent == Path(upstream_path).parent:
        return True
    target = sym_name.split(".", 1)[0] if member else sym_name
    stem, qual = _module_names(lang, upstream_path, upstream_src)
    if not stem:
        return False
    t_word = re.compile(rf"(?<![\w$]){re.escape(target)}(?![\w$])")
    es = re.escape(stem)
    quals = {qual}
    if lang == "python":
        for m in re.finditer(rf"from\s+[\w.]*?\b{es}\s+import\s*(\([^)]*\)|[^\n]+)", ref_src):
            if t_word.search(m.group(1)):
                return True
        quals.update(re.findall(rf"\b{es}\s+as\s+(\w+)", ref_src))
    elif lang == "go":
        quals.update(re.findall(rf'(\w+)\s+"[^"]*/{es}"', ref_src))
    else:
        spec = rf"['\"](?:[^'\"]*/)?{es}(?:/index)?(?:\.\w+)?['\"]"
        for m in re.finditer(rf"\{{([^}}]*)\}}\s*(?:from\s*|=\s*require\(\s*){spec}", ref_src):
            if t_word.search(m.group(1)):
                return True
        quals.update(re.findall(rf"import\s+\*\s+as\s+([\w$]+)\s+from\s*{spec}", ref_src))
        quals.update(re.findall(rf"(?:const|let|var)\s+([\w$]+)\s*=\s*require\(\s*{spec}", ref_src))
    return any(re.search(rf"(?<![\w$.]){re.escape(q)}\.{re.escape(target)}(?![\w$])", ref_src) for q in quals if q)


# --- orchestration -----------------------------------------------------------


def run_check(repo: str, upstream: str | None, base: str | None) -> dict:
    t0 = time.monotonic()
    result: dict = {
        "status": "skipped",
        "upstream": None,
        "upstream_sha": None,
        "base": None,
        "onto": None,
        "reason_codes": [],
        "upstream_files_scanned": 0,
        "upstream_symbols_changed": 0,
        "branch_lines_scanned": 0,
        "overlaps": [],
        "low_confidence_overlaps": [],
        "parse_errors": [],
    }

    def done() -> dict:
        result["timing_ms"] = round((time.monotonic() - t0) * 1000, 1)
        return result

    if _git_text(repo, "rev-parse", "--git-dir") is None:
        result["reason_codes"].append("not_a_git_repo")
        return done()
    up_ref, up_sha, up_reason = resolve_upstream(repo, upstream)
    result["upstream"], result["upstream_sha"] = up_ref, up_sha
    result["reason_codes"].append(up_reason)
    if not up_sha:
        return done()
    b = resolve_base(repo, up_sha, base)
    result["reason_codes"].extend(b["reason_codes"])
    result["base"], result["onto"] = b["base"], b["onto"]
    if not b["base"]:
        return done()
    result["status"] = "clean"
    if b["base"] == up_sha:
        result["reason_codes"].append("no_upstream_changes")
        return done()

    files = changed_files(repo, b["base"], up_sha)
    result["upstream_files_scanned"] = len(files)
    rows = branch_added_lines(repo, b["onto"])
    result["branch_lines_scanned"] = len(rows)
    if not files or not rows:
        result["reason_codes"].append("no_upstream_source_changes" if not files else "no_branch_source_changes")
        return done()

    specs: list[str] = []
    for _lang_, old_path, new_path in files:
        specs.append(f"{b['base']}:{old_path}")
        if new_path:
            specs.append(f"{up_sha}:{new_path}")
    blobs = read_blobs(repo, specs)

    head_blobs = read_blobs(repo, sorted({f"HEAD:{path}" for _l, path, _n, _t in rows}))

    defined: dict[str, set[str]] = {}
    for rlang, _p, _n, text in rows:
        m = _DEFINES[rlang].match(text)
        if m:
            defined.setdefault(rlang, set()).add(m["name"])

    changed_total = 0
    for lang, old_path, new_path in files:
        old_src = blobs.get(f"{b['base']}:{old_path}", "")
        new_src = blobs.get(f"{up_sha}:{new_path}", "") if new_path else ""
        old_syms = extract(lang, old_src)
        new_syms = extract(lang, new_src) if new_path else {}
        if old_syms is None or new_syms is None:
            result["parse_errors"].append(new_path or old_path)
            continue
        for change, qname, sym in diff_symbols(old_syms, new_syms):
            changed_total += 1
            short = qname.rsplit(".", 1)[-1]
            if short in GENERIC_NAMES or short in defined.get(lang, set()):
                continue
            refs = find_references(qname, sym.member, lang, rows)
            if not refs:
                continue
            bound: dict[str, bool] = {}
            for ref in refs:
                if ref["file"] not in bound:
                    bound[ref["file"]] = has_binding(
                        lang,
                        qname,
                        sym.member,
                        new_path or old_path,
                        new_src or old_src,
                        ref["file"],
                        head_blobs.get(f"HEAD:{ref['file']}", ""),
                    )
                ref["bound"] = bound[ref["file"]]
            strong = any(r["kind"] in ("import", "call") and r["bound"] for r in refs)
            refs.sort(key=lambda r: (not r["bound"], r["kind"] == "mention"))
            entry = {
                "symbol": qname,
                "language": lang,
                "change": change,
                "upstream_file": new_path or old_path,
                "upstream_line": sym.line,
                "confidence": "high" if strong else "low",
                "reference_count": len(refs),
                "references": refs[:MAX_REFS_PER_SYMBOL],
            }
            (result["overlaps"] if strong else result["low_confidence_overlaps"]).append(entry)
    result["upstream_symbols_changed"] = changed_total
    if result["parse_errors"]:
        result["reason_codes"].append("parse_error")
    if result["overlaps"]:
        result["status"] = "overlap"
    return done()


def telemetry_record(result: dict, strict: bool) -> dict:
    return {
        "event": "rebase_contract_drift",
        "status": result["status"],
        "strict": strict,
        "overlaps": len(result["overlaps"]),
        "low_confidence_overlaps": len(result["low_confidence_overlaps"]),
        "upstream_symbols_changed": result["upstream_symbols_changed"],
        "upstream_files_scanned": result["upstream_files_scanned"],
        "branch_lines_scanned": result["branch_lines_scanned"],
        "parse_errors": len(result["parse_errors"]),
        "reason_codes": result["reason_codes"],
        "timing_ms": result["timing_ms"],
    }


def render_text(result: dict) -> str:
    out = [
        f"contract drift: {result['status']} (upstream={result['upstream']} "
        f"base={(result['base'] or '-')[:12]} onto={(result['onto'] or '-')[:12]})",
        f"reasons: {', '.join(result['reason_codes'])}",
    ]
    for label, key in (("OVERLAP", "overlaps"), ("low-confidence", "low_confidence_overlaps")):
        for o in result[key]:
            refs = ", ".join(f"{r['file']}:{r['line']} ({r['kind']})" for r in o["references"])
            out.append(f"{label}: {o['symbol']} [{o['language']}] {o['change']} in {o['upstream_file']} <- {refs}")
    if result["overlaps"]:
        out.append(
            "next: run a contract-verification pass on each overlap "
            "(skills/review/integration-checker/references/rebase-contract-drift.md)"
        )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Post-rebase contract drift check (advisory).")
    parser.add_argument("--repo", default=".", help="repository path (default: cwd)")
    parser.add_argument("--upstream", help="upstream ref (default: origin/main, then origin/master, main, master)")
    parser.add_argument("--base", help="explicit base commit (default: pre-rebase reflog base, else merge-base)")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument("--strict", action="store_true", help="exit 1 on any high-confidence overlap")
    parser.add_argument("--telemetry-log", help="append the telemetry record to this JSONL file")
    args = parser.parse_args(argv)

    result = run_check(args.repo, args.upstream, args.base)
    record = telemetry_record(result, args.strict)
    print(f"{SCRIPT_NAME}: {json.dumps(record, sort_keys=True)}", file=sys.stderr)
    if args.telemetry_log:
        try:
            with open(args.telemetry_log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": int(time.time()), **record}, sort_keys=True) + "\n")
        except OSError as exc:
            print(f"{SCRIPT_NAME}: telemetry_log_write_failed: {exc.__class__.__name__}", file=sys.stderr)

    print(json.dumps(result, indent=2) if args.json else render_text(result))
    if args.strict and result["status"] == "overlap":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

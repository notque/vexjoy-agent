#!/usr/bin/env python3
"""Tests for scripts/check-rebase-contract-drift.py.

Each test builds a throwaway git repo: upstream changes a public symbol on
main, the branch adds code that calls it, and the branch rebases cleanly (no
textual conflict). The check must flag the overlap after the rebase, stay
silent when the symbols are disjoint, and fall back cleanly when no
origin/main exists.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "check-rebase-contract-drift.py"
_spec = importlib.util.spec_from_file_location("check_rebase_contract_drift", SCRIPT)
drift = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = drift
_spec.loader.exec_module(drift)

# Keep git background maintenance out of temp repos.
_GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "maintenance.auto",
    "GIT_CONFIG_VALUE_0": "false",
    "GIT_CONFIG_KEY_1": "gc.auto",
    "GIT_CONFIG_VALUE_1": "0",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=_GIT_ENV
    ).stdout.strip()


def _write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _commit(repo: Path, files: dict[str, str], msg: str) -> None:
    for rel, text in files.items():
        _write(repo, rel, text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)


def _scenario(
    tmp_path: Path,
    base_files: dict[str, str],
    upstream_files: dict[str, str],
    branch_files: dict[str, str],
    *,
    origin: bool = True,
    main_name: str = "main",
    rebase: bool = True,
) -> Path:
    """main gets base_files; feat adds branch_files; main then gets upstream_files."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", main_name)
    _commit(repo, base_files, "base")
    _git(repo, "checkout", "-q", "-b", "feat")
    _commit(repo, branch_files, "branch work")
    _git(repo, "checkout", "-q", main_name)
    _commit(repo, upstream_files, "upstream change")
    if origin:
        _git(repo, "update-ref", "refs/remotes/origin/main", main_name)
    _git(repo, "checkout", "-q", "feat")
    if rebase:
        _git(repo, "rebase", "-q", main_name)
    return repo


def _run(repo: Path, *extra: str) -> tuple[int, dict, str]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(repo), "--json", *extra],
        capture_output=True,
        text=True,
        env=_GIT_ENV,
    )
    return proc.returncode, json.loads(proc.stdout), proc.stderr


PY_BASE = {"lib.py": "def parse_config(path):\n    return open(path).read()\n\n\ndef render_page(x):\n    return x\n"}


def test_python_clean_rebase_flags_semantic_overlap(tmp_path):
    repo = _scenario(
        tmp_path,
        PY_BASE,
        {"lib.py": PY_BASE["lib.py"].replace("parse_config(path)", "parse_config(path, strict)")},
        {"app.py": "from lib import parse_config\n\nCFG = parse_config('a.toml')\n"},
    )
    rc, out, err = _run(repo)
    assert rc == 0  # advisory by default
    assert out["status"] == "overlap"
    assert "base_reflog_pre_rebase" in out["reason_codes"]
    assert out["base"] != out["onto"]  # base is the pre-rebase fork point, not the new tip
    [hit] = out["overlaps"]
    assert hit["symbol"] == "parse_config"
    assert hit["change"] == "signature_changed"
    assert {r["kind"] for r in hit["references"]} == {"import", "call"}
    assert {r["file"] for r in hit["references"]} == {"app.py"}
    assert err.startswith("check-rebase-contract-drift: ")
    record = json.loads(err.split(": ", 1)[1])
    assert record["event"] == "rebase_contract_drift"
    assert record["overlaps"] == 1


def test_plain_merge_base_misses_post_rebase_drift_without_reflog(tmp_path):
    """Guards the reflog path: an explicit base equal to onto sees no upstream delta."""
    repo = _scenario(
        tmp_path,
        PY_BASE,
        {"lib.py": PY_BASE["lib.py"].replace("parse_config(path)", "parse_config(path, strict)")},
        {"app.py": "from lib import parse_config\n"},
    )
    onto = _git(repo, "merge-base", "HEAD", "origin/main")
    _, out, _ = _run(repo, "--base", onto)
    assert out["status"] == "clean"
    assert "no_upstream_changes" in out["reason_codes"]


def test_pre_rebase_mode_uses_merge_base(tmp_path):
    repo = _scenario(
        tmp_path,
        PY_BASE,
        {"lib.py": PY_BASE["lib.py"].replace("return open(path).read()", "return open(path).read().strip()")},
        {"app.py": "from lib import parse_config\n"},
        rebase=False,
    )
    _, out, _ = _run(repo)
    assert out["status"] == "overlap"
    assert "base_no_rebase_in_reflog" in out["reason_codes"]
    assert "base_merge_base" in out["reason_codes"]
    assert out["overlaps"][0]["change"] == "body_changed"


def test_disjoint_symbols_stay_silent(tmp_path):
    repo = _scenario(
        tmp_path,
        PY_BASE,
        {"lib.py": PY_BASE["lib.py"].replace("return x", "return x * 2")},
        {"app.py": "from lib import parse_config\n\nCFG = parse_config('a.toml')\n"},
    )
    rc, out, _ = _run(repo, "--strict")
    assert rc == 0
    assert out["status"] == "clean"
    assert out["overlaps"] == [] and out["low_confidence_overlaps"] == []
    assert out["upstream_symbols_changed"] == 1  # render_page changed, branch never calls it


def test_go_method_overlap(tmp_path):
    base = (
        "package store\n\ntype Store struct{}\n\n"
        "func (s *Store) Get(key string) string {\n\treturn key\n}\n\n"
        "func (s *Store) Put(key string) {}\n"
    )
    repo = _scenario(
        tmp_path,
        {"store/store.go": base},
        {"store/store.go": base.replace("Get(key string) string", "Get(ctx Ctx, key string) string")},
        {"cmd/main.go": 'package main\n\nfunc run(s *store.Store) string {\n\treturn s.Get("k")\n}\n'},
    )
    _, out, _ = _run(repo)
    assert [o["symbol"] for o in out["overlaps"]] == ["Store.Get"]
    assert out["overlaps"][0]["language"] == "go"
    assert out["overlaps"][0]["change"] == "signature_changed"


def test_typescript_export_overlap(tmp_path):
    base = "export function formatName(first: string): string {\n  return first;\n}\n"
    repo = _scenario(
        tmp_path,
        {"src/fmt.ts": base},
        {"src/fmt.ts": base.replace("(first: string)", "(first: string, last: string)")},
        {"src/view.ts": "import { formatName } from './fmt';\n\nexport const title = formatName('a');\n"},
    )
    _, out, _ = _run(repo)
    [hit] = out["overlaps"]
    assert (hit["symbol"], hit["language"], hit["change"]) == ("formatName", "tsjs", "signature_changed")


def test_missing_origin_main_falls_back_to_local_main(tmp_path):
    repo = _scenario(
        tmp_path,
        PY_BASE,
        {"lib.py": PY_BASE["lib.py"].replace("parse_config(path)", "parse_config(path, strict)")},
        {"app.py": "from lib import parse_config\n"},
        origin=False,
    )
    _, out, _ = _run(repo)
    assert out["upstream"] == "main"
    assert "upstream_fallback_main" in out["reason_codes"]
    assert out["status"] == "overlap"


def test_no_upstream_ref_is_skipped_not_clean_even_with_strict(tmp_path):
    repo = _scenario(tmp_path, PY_BASE, {"lib.py": "x = 1\n"}, {"app.py": "y = 2\n"}, origin=False, main_name="trunk")
    rc, out, _ = _run(repo, "--strict")
    assert rc == 0
    assert out["status"] == "skipped"
    assert "upstream_missing" in out["reason_codes"]


def test_strict_exits_one_on_overlap_and_appends_telemetry(tmp_path):
    repo = _scenario(
        tmp_path,
        PY_BASE,
        {"lib.py": PY_BASE["lib.py"].replace("parse_config(path)", "parse_config(path, strict)")},
        {"app.py": "from lib import parse_config\n"},
    )
    log = tmp_path / "drift.jsonl"
    rc, _, _ = _run(repo, "--strict", "--telemetry-log", str(log))
    assert rc == 1
    [line] = log.read_text().splitlines()
    assert json.loads(line)["status"] == "overlap"


def test_mention_only_reference_is_low_confidence(tmp_path):
    repo = _scenario(
        tmp_path,
        PY_BASE,
        {"lib.py": PY_BASE["lib.py"].replace("parse_config(path)", "parse_config(path, strict)")},
        {"notes.py": "# see parse_config for the format\nHANDLER = 'parse_config'\n"},
    )
    rc, out, _ = _run(repo, "--strict")
    assert rc == 0
    assert out["status"] == "clean"
    assert [o["symbol"] for o in out["low_confidence_overlaps"]] == ["parse_config"]


def test_branch_defined_name_is_not_attributed_to_upstream(tmp_path):
    repo = _scenario(
        tmp_path,
        PY_BASE,
        {"lib.py": PY_BASE["lib.py"].replace("parse_config(path)", "parse_config(path, strict)")},
        {"local.py": "def parse_config(p):\n    return p\n\n\nX = parse_config(1)\n"},
    )
    _, out, _ = _run(repo)
    assert out["status"] == "clean"


@pytest.mark.parametrize(
    "src,expected",
    [
        ("export const a = 1;\nfunction b() {}\nexport { b };\n", {"a", "b"}),
        ("module.exports.c = () => 1;\n", {"c"}),
        ("function hidden() {}\n", set()),
    ],
)
def test_tsjs_export_forms(src, expected):
    assert set(drift.tsjs_symbols(src)) == expected


def test_python_private_names_and_parse_error():
    syms = drift.python_symbols("def _p(): pass\nclass Q:\n    def m(self): pass\n    def _h(self): pass\n")
    assert set(syms) == {"Q", "Q.m"}
    assert syms["Q.m"].member is True
    assert drift.python_symbols("def broken(:\n") is None


def test_not_a_git_repo_is_skipped(tmp_path):
    rc, out, _ = _run(tmp_path)
    assert rc == 0
    assert out["status"] == "skipped"
    assert out["reason_codes"] == ["not_a_git_repo"]


def test_squash_after_rebase_still_finds_pre_rebase_base(tmp_path):
    """A no-op `rebase -i` squash after the real rebase must not hide the drift."""
    repo = _scenario(
        tmp_path,
        PY_BASE,
        {"lib.py": PY_BASE["lib.py"].replace("parse_config(path)", "parse_config(path, strict)")},
        {"app.py": "from lib import parse_config\n\nCFG = parse_config('a.toml')\n"},
    )
    _commit(repo, {"app.py": "from lib import parse_config\n\nCFG = parse_config('b.toml')\n"}, "fixup")
    env = {**_GIT_ENV, "GIT_SEQUENCE_EDITOR": "perl -pi -e 's/^pick/squash/ if $. == 2'", "GIT_EDITOR": "true"}
    subprocess.run(["git", "-C", str(repo), "rebase", "-q", "-i", "main"], check=True, capture_output=True, env=env)
    assert _git(repo, "rev-list", "--count", "main..HEAD") == "1"
    _, out, _ = _run(repo)
    assert out["status"] == "overlap"
    assert {"base_reflog_pre_rebase", "base_reflog_skipped_noop_rebase"} <= set(out["reason_codes"])


def test_name_collision_without_binding_is_low_confidence(tmp_path):
    """An upstream `run` and `Store.get` must not match `subprocess.run(` or `d.get(`."""
    base = "def run(cmd):\n    return cmd\n\n\nclass Store:\n    def get(self, k):\n        return k\n"
    repo = _scenario(
        tmp_path,
        {"tools/runner.py": base},
        {"tools/runner.py": base.replace("run(cmd)", "run(cmd, check)").replace("get(self, k)", "get(self, k, d)")},
        {"app.py": "import subprocess\n\nsubprocess.run(['ls'])\nVALUE = {}.get('x')\n"},
    )
    _, out, _ = _run(repo, "--strict")
    assert out["status"] == "clean"
    assert {o["symbol"] for o in out["low_confidence_overlaps"]} == {"run", "Store.get"}
    assert all(r["bound"] is False for o in out["low_confidence_overlaps"] for r in o["references"])


def test_module_qualified_and_aliased_calls_bind(tmp_path):
    base = "def run(cmd):\n    return cmd\n"
    repo = _scenario(
        tmp_path,
        {"tools/runner.py": base},
        {"tools/runner.py": base.replace("run(cmd)", "run(cmd, check)")},
        {"app.py": "from tools import runner as r\n\nr.run('ls')\n"},
    )
    _, out, _ = _run(repo)
    [hit] = out["overlaps"]
    assert hit["symbol"] == "run"
    assert hit["references"][0]["bound"] is True


@pytest.mark.parametrize(
    "lang,sym,member,up_path,up_src,ref_src,expected",
    [
        ("python", "parse", False, "pkg/cfg.py", "", "from pkg.cfg import (\n    load,\n    parse,\n)\n", True),
        ("python", "parse", False, "pkg/cfg.py", "", "from pkg.mycfg import parse\n", False),
        ("go", "Get", False, "store/store.go", "package kv\n", 'import x "a/b/store"\nx.Get()\n', True),
        ("go", "Get", False, "store/store.go", "package kv\n", "kv.Get()\n", True),
        ("go", "Get", False, "store/store.go", "package kv\n", "cache.Get()\n", False),
        ("tsjs", "fmt", False, "src/util/index.ts", "", "import { fmt } from '../util';\n", True),
        ("tsjs", "fmt", False, "src/util.ts", "", "const u = require('./util.js');\nu.fmt();\n", True),
        ("tsjs", "fmt", False, "src/util.ts", "", "import { fmt } from './my-util';\n", False),
        ("tsjs", "Box.open", True, "src/box.ts", "", "import { Box } from './box';\n", True),
    ],
)
def test_has_binding_forms(lang, sym, member, up_path, up_src, ref_src, expected):
    assert drift.has_binding(lang, sym, member, up_path, up_src, "other/file", ref_src) is expected

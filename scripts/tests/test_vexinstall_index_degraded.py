"""An index generator that fails to load never produces a routing-less installed index.

``python3 -m vexinstall`` puts the caller's cwd first on ``sys.path``. A cwd with its own
``scripts/`` dir shadowed this checkout's ``scripts`` package, ``generate-skill-index.py`` failed
to import, and the engine fell back to description-only entries: every skill listed, no
``triggers``/``force_route``/``category``, so force-routed skills stopped routing. These tests pin
the fix: the cwd no longer shadows, a failed load keeps the previous index with one warning
(reason ``index_generator_load_failed``), doctor flags a routing-less index, and the router skips one.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from scripts.tests.vexinstall_support import SCRIPTS_DIR, Env, _w, commit_all, world

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vexinstall import common
from vexinstall import index as index_mod

__all__ = ["world"]

ROUTED_SKILL = (
    "---\nname: alpha\ndescription: alpha skill. Use for alpha work.\n"
    "routing:\n  triggers: [alpha thing]\n  force_route: true\n  category: meta\n---\n\n# alpha\n"
)


def _routed_world(env: Env) -> Env:
    _w(env.repo / "skills" / "meta" / "alpha" / "SKILL.md", ROUTED_SKILL)
    commit_all(env.repo, "routed skill")
    return env


def _idx(env: Env, target: str = "claude") -> Path:
    return env.root(target) / "vexjoy" / "index" / "skills.json"


def _ok(res) -> None:
    assert res.code == 0, f"exit {res.code}\nout={res.out}\nerr={res.err}"


@pytest.fixture
def broken_generator(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every generator load raises; returns the list of attempted filenames."""
    calls: list[str] = []

    def fail(filename: str):
        calls.append(filename)
        raise ModuleNotFoundError("No module named 'yaml'")

    monkeypatch.setattr(index_mod, "_MODULES", {})
    monkeypatch.setattr(index_mod, "_LOAD_ERRORS", {})
    monkeypatch.setattr(index_mod, "_try_load", fail)
    return calls


@pytest.fixture(autouse=True)
def _fresh_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(index_mod, "_MODULES", {})
    monkeypatch.setattr(index_mod, "_LOAD_ERRORS", {})


def test_normal_index_carries_routing(world: Env) -> None:
    _routed_world(world)
    res = world.run("apply", "--target", "claude")
    _ok(res)
    assert not any("[index]" in line for line in res.err)
    entry = json.loads(_idx(world).read_text())["skills"]["alpha"]
    assert entry["triggers"] == ["alpha thing"] and entry["force_route"] is True and entry["category"] == "meta"
    doctor = world.run("doctor", "--target", "claude")
    assert not [f for f in doctor.data["findings"] if f["check"].startswith("index-")]


def test_load_failure_keeps_previous_index(world: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _routed_world(world)
    _ok(world.run("apply", "--target", "claude"))
    good = _idx(world).read_bytes()

    monkeypatch.setattr(index_mod, "_MODULES", {})
    monkeypatch.setattr(index_mod, "_try_load", lambda _f: (_ for _ in ()).throw(ImportError("boom")))
    _w(world.repo / "skills" / "meta" / "beta" / "SKILL.md", ROUTED_SKILL.replace("alpha", "beta"))
    commit_all(world.repo, "change so the index would differ")

    res = world.run("apply", "--target", "claude")
    _ok(res)  # exit 0: install.sh must still reach install_deps, which may fix a missing module
    assert _idx(world).read_bytes() == good
    lines = [line for line in res.err if "[index] claude skills" in line]
    assert len(lines) == 1, res.err
    assert "kept previous index" in lines[0]
    assert "generate-skill-index.py failed to load: ImportError: boom" in lines[0]
    assert "reason=index_generator_load_failed" in lines[0]
    probs = res.data["index_problems"]
    assert {(p["kind"], p["action"], p["reason"]) for p in probs} >= {
        ("skills", "kept_previous", "index_generator_load_failed")
    }

    sync = world.run("sync", "--index-only", "--target", "claude")
    assert sync.code == 0
    assert _idx(world).read_bytes() == good
    assert any("kept previous index" in line and line.startswith("[sync] warning:") for line in sync.err)


def test_load_failure_without_previous_index_writes_nothing(world: Env, broken_generator: list[str]) -> None:
    _routed_world(world)
    res = world.run("apply", "--target", "claude")
    _ok(res)
    assert not _idx(world).exists()
    assert not (world.root("claude") / "vexjoy" / "index" / "agents.json").exists()
    line = next(line for line in res.err if "[index] claude skills" in line)
    assert "no index written" in line and "ModuleNotFoundError" in line
    assert all(str(_idx(world)) != p for p in res.data["index"])
    assert broken_generator.count("generate-skill-index.py") == 2  # one retry, then give up


def test_failed_load_is_not_memoized(world: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _routed_world(world)
    real = index_mod._try_load
    state = {"fail": 1}

    def flaky(filename: str):
        if state["fail"] > 0:
            state["fail"] -= 1
            raise ImportError("transient")
        return real(filename)

    monkeypatch.setattr(index_mod, "_try_load", flaky)
    _ok(world.run("apply", "--target", "claude"))  # the retry inside _load succeeds
    assert json.loads(_idx(world).read_text())["skills"]["alpha"]["force_route"] is True

    state["fail"] = 2
    monkeypatch.setattr(index_mod, "_MODULES", {})
    assert index_mod._load("generate-skill-index.py") is None
    assert "transient" in index_mod.load_error("generate-skill-index.py")
    assert index_mod._load("generate-skill-index.py") is not None  # a later call loads again
    assert index_mod.load_error("generate-skill-index.py") == ""


def test_doctor_flags_routing_less_index(world: Env) -> None:
    _routed_world(world)
    _ok(world.run("apply", "--target", "claude"))
    data = json.loads(_idx(world).read_text())
    data["skills"] = {
        k: {"description": v.get("description", ""), "file": v["file"]} for k, v in data["skills"].items()
    }
    _idx(world).write_text(json.dumps(data))
    doctor = world.run("doctor", "--target", "claude")
    assert doctor.code == 1
    hits = [f for f in doctor.data["findings"] if f["check"] == "index-no-routing"]
    assert len(hits) == 1 and hits[0]["level"] == "error" and "1 force-routed" in hits[0]["detail"]


def test_doctor_flags_unloadable_generator(world: Env, broken_generator: list[str]) -> None:
    doctor = world.run("doctor", "--target", "claude")
    hits = {f["path"] for f in doctor.data["findings"] if f["check"] == "index-generator-unavailable"}
    assert hits == {"generate-skill-index.py", "generate-agent-index.py"}
    assert doctor.code == 1


@pytest.mark.parametrize("regular", [True, False], ids=["regular-package", "namespace-dir"])
def test_cwd_with_scripts_dir_does_not_shadow_generator(world: Env, tmp_path: Path, regular: bool) -> None:
    """The incident: ``-m vexinstall`` run from a project whose own ``scripts/`` dir shadowed ours."""
    _routed_world(world)
    _ok(world.run("apply", "--target", "claude"))
    other = tmp_path / "other-project"
    (other / "scripts").mkdir(parents=True)
    if regular:
        (other / "scripts" / "__init__.py").write_text("")
    _idx(world).unlink()
    env = {**os.environ, "PYTHONPATH": str(SCRIPTS_DIR), "HOME": str(world.home)}
    argv = [sys.executable, "-m", "vexinstall", "sync", "--index-only", "--target", "claude"]
    argv += ["--home", str(world.home), "--source-root", str(world.repo)]
    proc = subprocess.run(argv, cwd=other, env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert "[index]" not in proc.stderr
    entry = json.loads(_idx(world).read_text())["skills"]["alpha"]
    assert entry["triggers"] == ["alpha thing"] and entry["force_route"] is True


def test_pin_scripts_package_evicts_foreign_package(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    saved = {n: m for n, m in sys.modules.items() if n == "scripts" or n.startswith("scripts.")}
    monkeypatch.setattr(sys, "path", list(sys.path))
    foreign = types.ModuleType("scripts")
    foreign.__path__ = [str(tmp_path / "scripts")]  # type: ignore[attr-defined]
    try:
        for name in saved:
            del sys.modules[name]
        sys.modules["scripts"] = foreign
        sys.modules["scripts.lib"] = types.ModuleType("scripts.lib")
        assert common.pin_scripts_package(SCRIPTS_DIR) is True
        assert "scripts" not in sys.modules and "scripts.lib" not in sys.modules
        assert sys.path[0] == str(SCRIPTS_DIR.parent)
        mod = importlib.import_module("scripts.lib.script_loader")
        assert Path(mod.__file__).resolve().parent.parent == SCRIPTS_DIR
        assert common.pin_scripts_package(SCRIPTS_DIR) is False
    finally:
        for name in [n for n in sys.modules if n == "scripts" or n.startswith("scripts.")]:
            del sys.modules[name]
        sys.modules.update(saved)


@pytest.fixture
def merge(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    monkeypatch.delenv("VEXJOY_INDEX_DIR", raising=False)
    return importlib.import_module("routing_index_merge")


def _jw(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_router_skips_routing_less_installed_index(merge, tmp_path: Path) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    repo_idx = _jw(repo / "skills" / "INDEX.json", {"skills": {"a": {"file": "f", "triggers": ["a"]}}})
    _jw(home / ".claude" / "vexjoy" / "index" / "skills.json", {"skills": {"a": {"file": "f", "description": "d"}}})
    assert merge.resolve_index("skills", "claude", repo_root=repo, home=home) == repo_idx


def test_router_keeps_installed_index_when_repo_has_no_routing(merge, tmp_path: Path) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    _jw(repo / "skills" / "INDEX.json", {"skills": {"a": {"file": "f"}}})
    inst = _jw(home / ".claude" / "vexjoy" / "index" / "skills.json", {"skills": {"a": {"file": "f"}}})
    assert merge.resolve_index("skills", "claude", repo_root=repo, home=home) == inst
    routed = _jw(inst, {"skills": {"a": {"file": "f", "force_route": True}}})
    _jw(repo / "skills" / "INDEX.json", {"skills": {"a": {"file": "f", "triggers": ["a"]}}})
    assert merge.resolve_index("skills", "claude", repo_root=repo, home=home) == routed

"""The repo carries no quoted chat prompts, dated attributions, or personal authority words.

The matcher lives in scripts/check-prompt-leak.py. Literals that would trip the
scan are split so this file stays clean.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
W = "own" + "er"
D = "2026-12-07"
V = "verba" + "tim"
L = "not" + "que"
H = "/home/" + "feed" + "gen"


def _load():
    spec = importlib.util.spec_from_file_location("check_prompt_leak", REPO / "scripts" / "check-prompt-leak.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


leak = _load()


def test_repo_has_no_findings() -> None:
    findings = leak.scan_repo(REPO)
    shown = "\n".join(f"{p}:{n}: {r}" for p, n, r in findings[:50])
    assert not findings, f"{len(findings)} finding(s); state rules plainly, without quotes or attribution:\n{shown}"


@pytest.mark.parametrize(
    "line",
    [
        f"Ask the {W} before merging.",
        f"stays a draft until an {W} reads it.",
        f"repost is presented as if the profile {W} wrote it.",
        f"Bypasses stay {W}-only: ask first.",
        f"{W}-only, see ADR-122",
        f'  "{W}": {{',
        f"Order.filter(id=order_id, {W}=user)",
        f"{W.capitalize()} approval is required.",
        f"the {W}'s call only",
        f"action items with {W}s",
        f"_{W.upper()}_TERMS_FILE = 'x'",
        f"def _{W}_terms():",
        f"gh api repos/{W}/repo and also ask the {W}",
        f'{W.capitalize()}, {D}: "never ever"',
        f'({D}: "you cannot fix what you cannot measure")',
        f'{D}, "make it generic"',
        f'The maintainer, {V}: "do the thing"',
        f"Lead, {V}, {D}: medium over high",
    ],
)
def test_bad_lines_fail(line: str) -> None:
    assert leak.scan_line(line), line


@pytest.mark.parametrize(
    "line",
    [
        f"gh api repos/{W}/repo/pulls",
        f"gh api repos/{{{W}}}/{{repo}}/pulls",
        f"gh pr merge 12 -R {W.upper()}/REPO",
        f"host, {W}, repo = slug",
        f"def _gh_is_fork({W}: str, repo: str) -> bool:",
        f"login = data['{W}']['login']",
        f"name = repo.{W}.login",
        f"gh repo list --{W} acme",
        "see .github/CODE" + W.upper() + "S",
        f"ensure_{W}_only_dir(path)",
        f"created {W}-only (0600)",
        f"Write PID atomically with {W}-only permissions",
        f"runtime state readable by the file {W} only.",
        f"verify `author_association` against `MEMBER`, `{W.upper()}`, or `COLLABORATOR`",
        f"""contains(fromJSON('["MEMBER","{W.upper()}","COLLABORATOR"]'),""",
        f"    {W}: root",
        f'        resource_{W}_key=os.environ["X_ACCESS_TOKEN"],',
        "the agent took ownership of the task queue in Rust terms",
        '"date": "2026-09-18",',
        "Request (verbatim)",
        "text that MUST be shown to the user verbatim",
        "plain rule with no attribution",
    ],
)
def test_allowed_lines_pass(line: str) -> None:
    assert not leak.scan_line(line), (line, leak.scan_line(line))


def test_allowed_span_does_not_hide_bad_use_on_same_line() -> None:
    assert leak.scan_line(f"repos/{W}/repo needs {W} approval") == ["personal authority word"]


def test_cli_exit_code_on_bad_file(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "doc.md").write_text(f"Ask the {W} first.\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "doc.md"], check=True)
    assert leak.main(["--repo", str(tmp_path)]) == 1
    (tmp_path / "doc.md").write_text("Ask the user first.\n", encoding="utf-8")
    assert leak.main(["--repo", str(tmp_path)]) == 0


def test_vendored_snapshot_is_skipped(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    snap = tmp_path / "ref" / "upstream"
    snap.mkdir(parents=True)
    (snap / "UPSTREAM_REVISION").write_text("abc\n", encoding="utf-8")
    (snap / "guide.md").write_text(f"file a bug against the {W}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    assert leak.main(["--repo", str(tmp_path)]) == 0


def test_marketplace_object_allowed_only_in_marketplace_json() -> None:
    line = f'  "{W}": {{'
    assert not leak.scan_line(line, "plugins/x/.claude-plugin/marketplace.json")
    assert leak.scan_line(line, "skills/x/config.json")


ACCOUNT_REASON = "hardcoded personal GitHub account (use the configured account; see hooks/lib/gh_account.py)"
HOME_REASON = "hardcoded personal home path (use $HOME or a generic /home/user)"


@pytest.mark.parametrize(
    "line",
    [
        f'MY_GH_ACCOUNT = "{L}"',
        f"non-fork `github.com/{L}` repos",
        f"https://github.com/{L}/other-repo",
        f"{L.capitalize()} forks",
        f"github.com/{L}/vexjoy-agent-fork",
        f"git@github.com:{L}/vexjoy-agentx.git",
        f"clone github.com/{L}/vexjoy-agent, then ask {L}",
    ],
)
def test_personal_account_fails(line: str) -> None:
    assert ACCOUNT_REASON in leak.scan_line(line), line


@pytest.mark.parametrize(
    "line",
    [
        f"git clone https://github.com/{L}/vexjoy-agent.git",
        f"see https://github.com/{L}/vexjoy-agent/pull/688",
        f"module github.com/{L}/vexjoy-agent/hooks/gate",
        f"gh pr create --repo {L}/vexjoy-agent --fill",
        f"({L}/vexjoy-agent)",
        "the user's own example-user/tools repo",
        f"{L}que-adjacent words like {L}queue",
    ],
)
def test_project_slug_and_lookalikes_pass(line: str) -> None:
    assert ACCOUNT_REASON not in leak.scan_line(line), (line, leak.scan_line(line))


@pytest.mark.parametrize("line", [f"cd {H}/vexjoy-agent", f"rm -rf {H}", f"HOME={H} run", f"{H}/.claude/hooks"])
def test_personal_home_path_fails(line: str) -> None:
    assert HOME_REASON in leak.scan_line(line), line


@pytest.mark.parametrize("line", ["cd /home/user/vexjoy-agent", "$HOME/.claude", f"{H}s-shared/x", "/home/feedback"])
def test_generic_home_path_passes(line: str) -> None:
    assert HOME_REASON not in leak.scan_line(line), line


def test_cli_fails_on_personal_account_file(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "hook.py").write_text(f'ACCOUNT = "{L}"\n', encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "hook.py"], check=True)
    assert leak.main(["--repo", str(tmp_path)]) == 1
    (tmp_path / "hook.py").write_text(f'URL = "https://github.com/{L}/vexjoy-agent"\n', encoding="utf-8")
    assert leak.main(["--repo", str(tmp_path)]) == 0

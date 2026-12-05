"""Tests for skills/content/session-reels/scripts/session_reels.py.

Every transcript here is synthetic. Fake secrets are built by concatenation so
no scanner mistakes this file for a leak.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import stat
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "content" / "session-reels" / "scripts" / "session_reels.py"
spec = importlib.util.spec_from_file_location("session_reels", SCRIPT)
sr = importlib.util.module_from_spec(spec)
sys.modules["session_reels"] = sr
spec.loader.exec_module(sr)

REPO = "/work/demo-app"
SID = "11111111-2222-3333-4444-555555555555"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
FAKE_GH = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
FAKE_SK = "sk" + "-proj-" + "Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0Fe"
FAKE_AWS = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
FAKE_JWT = "ey" + "JhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXZhbHVl"
FAKE_PW = "hunter2-" + "Correct9Horse"


def rec(kind, content, ts, **extra):
    o = {"type": kind, "timestamp": ts, "cwd": REPO, "isSidechain": False, "message": {"content": content}}
    o.update(extra)
    return json.dumps(o)


def tool_use(tid, name, inp, ts):
    return rec("assistant", [{"type": "tool_use", "id": tid, "name": name, "input": inp}], ts)


def tool_result(tid, ts, result, content="ok", is_error=False):
    block = {"type": "tool_result", "tool_use_id": tid, "content": content, "is_error": is_error}
    return rec("user", [block], ts, toolUseResult=result)


def transcript(secret_prompt=False, image=True):
    first = "Build a todo list page with a filter"
    if secret_prompt:
        first += f" using token {FAKE_GH} and mail me at someone@example.com"
    lines = [
        json.dumps({"type": "api-request", "id": "x", "params": {"huge": "skip me"}}),
        json.dumps({"type": "ai-title", "aiTitle": "Todo list with filters"}),
        rec("user", "<system-reminder>ignore</system-reminder>" + first, "2026-01-01T10:00:00Z"),
        rec("assistant", [{"type": "text", "text": "I will add the page."}], "2026-01-01T10:00:05Z"),
        tool_use("t1", "Write", {"file_path": f"{REPO}/src/todo.js"}, "2026-01-01T10:00:10Z"),
        tool_result(
            "t1",
            "2026-01-01T10:00:11Z",
            {"type": "create", "filePath": f"{REPO}/src/todo.js", "content": "a\nb\nc\n"},
        ),
        tool_use("t2", "Edit", {"file_path": f"{REPO}/src/app.js"}, "2026-01-01T10:01:00Z"),
        tool_result(
            "t2",
            "2026-01-01T10:01:01Z",
            {"filePath": f"{REPO}/src/app.js", "structuredPatch": [{"lines": [" x", "-old", "+new", "+more"]}]},
        ),
        "{not json at all",
        "",
        rec("user", "Now add tests and commit", "2026-01-01T10:05:00Z"),
        tool_use("t3", "Bash", {"command": "pytest -q", "description": "Run tests"}, "2026-01-01T10:05:10Z"),
        tool_result("t3", "2026-01-01T10:05:20Z", {"stdout": "==== 7 passed in 0.2s ====", "stderr": ""}),
        tool_use("t4", "Bash", {"command": 'git commit -m "added todo filters"'}, "2026-01-01T10:06:00Z"),
        tool_result("t4", "2026-01-01T10:06:01Z", {"stdout": "", "gitOperation": {"commit": {"sha": "abc"}}}),
        tool_use("t5", "Edit", {"file_path": f"{REPO}/.env"}, "2026-01-01T10:07:00Z"),
        tool_result(
            "t5",
            "2026-01-01T10:07:01Z",
            {"filePath": f"{REPO}/.env", "structuredPatch": [{"lines": ["+DB_PASSWORD=" + FAKE_PW]}]},
        ),
        rec("user", "a side chain prompt", "2026-01-01T10:08:00Z", isSidechain=True),
        rec("user", "<command-name>/clear</command-name>", "2026-01-01T10:08:30Z"),
    ]
    if image:
        img = {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(PNG).decode()},
        }
        lines.append(tool_use("t6", "Screenshot", {}, "2026-01-01T10:09:00Z"))
        lines.append(
            rec("user", [{"type": "tool_result", "tool_use_id": "t6", "content": [img]}], "2026-01-01T10:09:01Z")
        )
    return lines


def write_root(tmp_path, lines, sid=SID, project="-work-demo-app"):
    root = tmp_path / "projects"
    (root / project).mkdir(parents=True, exist_ok=True)
    (root / project / f"{sid}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root


def run(*argv):
    return sr.main([str(a) for a in argv])


# --- parsing -----------------------------------------------------------------


def test_parse_counts_and_skips_bad_lines():
    s = sr.parse_session(transcript(), SID)
    assert s["project"] == "demo-app"
    assert s["title"] == "Todo list with filters"
    assert s["prompts"] == 2  # side chain, command wrapper and harness text are not prompts
    assert s["edits"] == 3
    assert s["added"] == 3 + 2 + 1 and s["removed"] == 1
    assert {f["file"] for f in s["files"]} == {"src/todo.js", "src/app.js", ".env"}
    assert s["commits"] == 1
    assert s["tests"] == {"runs": 1, "passed": 7, "failed": -1, "ok": True}
    assert s["image_count"] == 1 and s["images"] == [None]  # counted, bytes only with images=True


def test_parse_failed_tests_and_bash_edit_diff():
    lines = [
        rec("user", "fix it", "2026-01-01T10:00:00Z"),
        tool_use("b", "Bash", {"command": "npm test"}, "2026-01-01T10:00:01Z"),
        tool_result("b", "2026-01-01T10:00:02Z", {"stdout": "Tests: 2 failed, 9 passed"}, is_error=True),
        tool_use("c", "Bash", {"command": "sed -i s/a/b/ x.py"}, "2026-01-01T10:00:03Z"),
        tool_result(
            "c",
            "2026-01-01T10:00:04Z",
            {"bashEditDiff": {"files": [{"filePath": f"{REPO}/x.py", "hunks": [{"lines": ["-a", "+b"]}]}]}},
        ),
    ]
    s = sr.parse_session(lines, "x")
    assert s["tests"]["failed"] == 2 and s["tests"]["passed"] == 9 and s["tests"]["ok"] is False
    assert s["files"][0]["file"] == "x.py" and s["added"] == 1 and s["removed"] == 1


def test_chapters_split_on_prompts():
    chs = sr.chapters(sr.parse_session(transcript(), SID))
    assert [c["index"] for c in chs] == [1, 2]
    assert chs[0]["prompt"].startswith("Build a todo list")
    assert chs[0]["files"] == ["src/todo.js", "src/app.js"]
    assert chs[1]["commits"] == ["added todo filters"] and chs[1]["test"]["passed"] == 7
    assert chs[1]["images"] == [0]


def test_junk_sessions_are_skipped():
    s = sr.parse_session([rec("user", "just a question", "2026-01-01T10:00:00Z")], "q")
    assert sr.is_junk(s)
    assert not sr.is_junk(sr.parse_session(transcript(), SID))


def test_worktree_maps_to_repo():
    assert sr.repo_root("/work/demo-app/.claude/worktrees/agent-1") == "/work/demo-app"
    assert sr.project_name("/work/demo-app/.claude/worktrees/agent-1") == "demo-app"


# --- redaction -----------------------------------------------------------------


@pytest.mark.parametrize(
    "secret",
    [
        FAKE_GH,
        FAKE_SK,
        FAKE_AWS,
        FAKE_JWT,
        "-----BEGIN " + "RSA PRIVATE" + " KEY-----\nMIIEow" + "IBAAKCAQEA\n-----END " + "RSA PRIVATE" + " KEY-----",
        "deadbeef" * 5,
        "Qm9vbGVhbkJ5dGVz" + "U3RyaW5nMTIzNDU2Nzg5MEFCQ0RFRg9z",
    ],
)
def test_redacts_secret_shapes(secret):
    out = sr.redact(f"here: {secret} done")
    assert secret not in out and sr.HIDDEN in out


@pytest.mark.parametrize(
    ("text", "leak"),
    [
        ("Authorization: Bearer abcDEF123456ghiJKL789", "abcDEF123456ghiJKL789"),
        ("postgres://app:" + FAKE_PW + "@db.local/x", FAKE_PW),
        ("API" + "_KEY" + "=" + "plain" + "value99xyz", "plainvalue99xyz"),
        ('{"client_secret": "' + "s3cr3t-value" + '"}', "s3cr3t-value"),
        ("mytool --password " + FAKE_PW, FAKE_PW),
        ("write to someone@example.com", "someone@example.com"),
        ("https://example.org/cb?code=" + "abc123&state=xyz", "abc123"),
    ],
)
def test_redacts_named_secrets(text, leak):
    assert leak not in sr.redact(text)


def test_redaction_keeps_prose_and_strips_home():
    assert sr.redact("tokens: plenty of room") == "tokens: plenty of room"
    assert sr.redact("ran ruff on src/app.py") == "ran ruff on src/app.py"
    assert sr.redact("/home/someone/x/y.py", home=Path("/home/someone")) == "~/x/y.py"
    assert "\x1b" not in sr.redact("\x1b[31mred\x1b[0m")


def test_clip_redacts_before_cutting():
    out = sr.clip("key " + FAKE_GH, 12)
    assert "ghp_A1b" not in out


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "app/.env.local",
        "certs/server.pem",
        "x/tls.key",
        "~/.ssh/config",
        "id_ed25519",
        "creds/credentials.json",
        "token.json",
    ],
)
def test_sensitive_files(path):
    assert sr.is_sensitive_file(path)


def test_ordinary_files_not_sensitive():
    assert not sr.is_sensitive_file("src/keyboard.js")
    assert not sr.is_sensitive_file("docs/environment.md")


def test_sensitive_edit_content_is_dropped():
    s = sr.parse_session(transcript(), SID)
    env = next(b for b in s["beats"] if b["kind"] == "edit" and b["file"] == ".env")
    assert env["hunk"] == []
    assert FAKE_PW not in json.dumps(s)


def test_secrets_in_prompts_never_reach_html():
    s = sr.parse_session(transcript(secret_prompt=True), SID)
    page = sr.render_html([sr.make_reel(s, None, False)])
    assert FAKE_GH not in page and "someone@example.com" not in page


# --- HTML -----------------------------------------------------------------------


class _Counter(HTMLParser):
    def __init__(self):
        super().__init__()
        self.reels = 0
        self.scripts = 0
        self.urls = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "article" and "reel" in (a.get("class") or ""):
            self.reels += 1
        if tag == "script":
            self.scripts += 1
        for key in ("src", "href", "action", "poster"):
            if a.get(key):
                self.urls.append(a[key])


def _no_remote_loads(page):
    assert not re.search(r"""(?:src|href|action|poster)\s*=\s*["']?\s*(?:https?:)?//""", page, re.I)
    assert not re.search(r"url\(\s*['\"]?\s*(?:https?:)?//", page, re.I)
    assert "@import" not in page and "fetch(" not in page and "XMLHttpRequest" not in page


def test_html_escapes_hostile_text():
    hostile = "</script><script>alert(1)</script><img src=x onerror=alert(2)>"
    lines = transcript()
    lines[2] = rec("user", hostile, "2026-01-01T10:00:00Z")
    lines[4] = tool_use("t1", "Write", {"file_path": f'{REPO}/a"><b>.js'}, "2026-01-01T10:00:10Z")
    lines[5] = tool_result(
        "t1", "2026-01-01T10:00:11Z", {"type": "create", "filePath": f'{REPO}/a"><b>.js', "content": "x"}
    )
    page = sr.render_html([sr.make_reel(sr.parse_session(lines, SID), None, False)])
    assert "<script>alert" not in page and "onerror=alert" not in page.replace("onerror=alert(2)&gt;", "")
    assert "&lt;/script&gt;" in page and '"><b>' not in page
    p = _Counter()
    p.feed(page)
    assert p.scripts == 1 and p.reels == 1


def test_html_has_csp_and_no_remote_loads():
    s = sr.parse_session(transcript(), SID)
    s["beats"].append({"kind": "web", "t": 0, "query": "https://example.org/page"})
    page = sr.render_html([sr.make_reel(s, None, False)])
    assert "Content-Security-Policy" in page and "default-src 'none'" in page
    _no_remote_loads(page)


def test_screens_only_with_flag_and_only_real_images():
    lines = transcript()
    bad = {
        "type": "image",
        "source": {"media_type": "image/svg+xml", "data": base64.b64encode(b"<svg onload=x>").decode()},
    }
    lines.append(rec("user", [bad], "2026-01-01T10:10:00Z"))
    s = sr.parse_session(lines, SID, images=True)
    assert s["images"][0]["type"] == "image/png" and s["images"][1] is None
    with_screens = sr.render_html([sr.make_reel(s, None, True)])
    without = sr.render_html([sr.make_reel(s, None, False)])
    assert "data:image/png;base64," in with_screens and "data:image" not in without
    assert "svg" not in with_screens.split("<style>")[0].lower() + with_screens.split("</style>")[1].lower()


def test_reel_length_in_range():
    s = sr.parse_session(transcript(), SID)
    for notes in (None, {"outcomes": [{"chapter": 1, "text": "A todo list you can filter"}]}):
        page = sr.render_reel(sr.make_reel(s, notes, False))
        total = sum(float(x) for x in re.findall(r'data-dur="([\d.]+)"', page))
        assert 15 <= total <= 31


# --- notes ----------------------------------------------------------------------


def test_notes_validation():
    clean, warns = sr.validate_notes(
        {
            "title": "Todo list",
            "outcomes": [{"chapter": 1, "text": "A todo list you can filter"}, {"chapter": 2, "text": "Tests"}],
        },
        n_chapters=2,
    )
    assert clean["outcomes"][1]["text"] == "Tests" and any("words" in w for w in warns)
    for bad in (
        [],
        {"outcomes": []},
        {"outcomes": [{"chapter": 9, "text": "x y z w"}]},
        {"outcomes": [{"text": "a b c d"}]},
    ):
        with pytest.raises(ValueError):
            sr.validate_notes(bad, n_chapters=2)


def test_notes_are_redacted():
    clean, _ = sr.validate_notes(
        {"title": "uses " + FAKE_SK, "outcomes": [{"chapter": 1, "text": "key " + FAKE_GH + " in place"}]}
    )
    assert FAKE_SK not in json.dumps(clean) and FAKE_GH not in json.dumps(clean)


def test_bad_ids_rejected(tmp_path):
    with pytest.raises(SystemExit):
        sr.notes_path(tmp_path, "../../etc/passwd")


# --- CLI, output location and permissions ---------------------------------------


def _files_under(path):
    return {p for p in Path(path).rglob("*")}


def test_build_default_output_in_cwd(tmp_path, monkeypatch):
    root = write_root(tmp_path, transcript())
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setattr(sr, "HOME", tmp_path / "fakehome")
    before = _files_under(tmp_path)
    assert run("--root", root, "build", "--all") == 0
    out = work / "session-reels.html"
    assert out.is_file()
    assert _files_under(tmp_path) - before == {out}
    p = _Counter()
    p.feed(out.read_text(encoding="utf-8"))
    assert p.reels == 1
    if os.name != "nt":
        assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_build_out_and_repo_scope(tmp_path, monkeypatch):
    root = write_root(tmp_path, transcript())
    other = [x.replace(REPO, "/work/other") for x in transcript()]
    write_root(tmp_path, other, sid="99999999-2222-3333-4444-555555555555", project="-work-other")
    monkeypatch.chdir(tmp_path)
    dest = tmp_path / "new" / "feed.html"
    before = _files_under(tmp_path)
    monkeypatch.setattr(sr.os, "getcwd", lambda: "/work/demo-app/.claude/worktrees/w1")
    assert run("--root", root, "build", "--out", dest) == 0
    assert _files_under(tmp_path) - before == {dest.parent, dest}
    assert dest.read_text(encoding="utf-8").count('class="reel"') == 1
    if os.name != "nt":
        assert stat.S_IMODE(dest.parent.stat().st_mode) == 0o700
    assert run("--root", root, "build", "--all", "--out", dest) == 0
    assert dest.read_text(encoding="utf-8").count('class="reel"') == 2


def test_existing_out_dir_mode_untouched(tmp_path, monkeypatch):
    root = write_root(tmp_path, transcript())
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    assert run("--root", root, "build", "--all", "--out", shared / "f.html") == 0
    if os.name != "nt":
        assert stat.S_IMODE(shared.stat().st_mode) == 0o755


def test_multiple_roots_and_default_root(tmp_path, monkeypatch):
    a = write_root(tmp_path / "a", transcript())
    b = write_root(tmp_path / "b", transcript(), sid="99999999-2222-3333-4444-555555555555")
    assert len(sr.session_files([a, b])) == 2
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert sr.default_roots() == [tmp_path / "cfg" / "projects"]
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert sr.default_roots() == [sr.HOME / ".claude" / "projects"]


def test_notes_flow_writes_only_notes_dir(tmp_path, monkeypatch, capsys):
    root = write_root(tmp_path, transcript())
    monkeypatch.chdir(tmp_path)
    nf = tmp_path / "n.json"
    nf.write_text(
        json.dumps(
            {"title": "Filterable todo list", "outcomes": [{"chapter": 1, "text": "A todo list you can filter"}]}
        )
    )
    before = _files_under(tmp_path)
    assert run("--root", root, "notes", SID[:8], nf) == 0
    stored = tmp_path / "session-reels-notes" / f"{SID}.json"
    assert _files_under(tmp_path) - before == {stored.parent, stored, stored.parent / ".gitignore"}
    assert (stored.parent / ".gitignore").read_text() == "*\n"
    if os.name != "nt":
        assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    assert run("--root", root, "build", "--all") == 0
    page = (tmp_path / "session-reels.html").read_text(encoding="utf-8")
    assert "Filterable todo list" in page and "A todo list you can filter" in page
    nf.write_text(json.dumps({"outcomes": [{"chapter": 7, "text": "nope nope nope nope"}]}))
    assert run("--root", root, "notes", SID, nf) == 2


def test_list_and_digest(tmp_path, capsys):
    root = write_root(tmp_path, transcript(secret_prompt=True))
    assert run("--root", root, "list", "--all") == 0
    out = capsys.readouterr().out
    assert SID in out and "+6 -1" in out
    assert run("--root", root, "digest", SID) == 0
    out = capsys.readouterr().out
    assert "## chapter 2" in out and "commit: added todo filters" in out
    assert FAKE_GH not in out and "someone@example.com" not in out


def test_open_uses_file_uri_without_shell(tmp_path, monkeypatch):
    root = write_root(tmp_path, transcript())
    seen = []
    monkeypatch.setattr(sr.webbrowser, "open", lambda uri: seen.append(uri))
    assert run("--root", root, "build", "--all", "--out", tmp_path / "f.html", "--open") == 0
    assert seen == [(tmp_path / "f.html").resolve().as_uri()] and seen[0].startswith("file://")


def test_no_fixed_home_output_paths_in_source():
    src = SCRIPT.read_text(encoding="utf-8")
    assert "cold" not in src
    assert "subprocess" not in src and "http.server" not in src and "socket" not in src


def test_format_change_is_reported(tmp_path, capsys):
    odd = [json.dumps({"kind": "message", "role": "user", "text": f"line {i}"}) for i in range(30)]
    root = write_root(tmp_path, odd)
    assert sr.parse_session(odd, "x")["unreadable"] is True
    assert sr.parse_session(transcript(), SID)["unreadable"] is False
    assert run("--root", root, "list", "--all") == 0
    assert "format may have changed" in capsys.readouterr().err


def test_missing_root_hint(tmp_path, capsys):
    assert run("--root", tmp_path / "nowhere", "list") == 0
    err = capsys.readouterr().err
    assert "no transcripts under" in err and "--root" in err


def test_git_tree_warning_and_rejected_notes(tmp_path, monkeypatch, capsys):
    root = write_root(tmp_path, transcript())
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    notes = repo / "session-reels-notes"
    notes.mkdir()
    (notes / f"{SID}.json").write_text("{not json")
    monkeypatch.chdir(repo)
    assert run("--root", root, "build", "--all") == 0
    err = capsys.readouterr().err
    assert "inside the git work tree" in err
    assert f"notes for {SID} ignored" in err and "1 reels, 0 with notes" in err


def test_repo_match_from_subdirectory(tmp_path):
    repo = tmp_path / "demo-app"
    (repo / ".git").mkdir(parents=True)
    (repo / "src" / "deep").mkdir(parents=True)
    root = write_root(tmp_path, [x.replace(REPO, str(repo)) for x in transcript()])
    assert sr.find_sessions([root], False, here=str(repo / "src" / "deep"))
    assert not sr.find_sessions([root], False, here=str(tmp_path / "elsewhere"))


def test_windows_paths():
    win = "C:\\Users\\someone\\code\\demo-app"
    lines = [x.replace(REPO, win.replace("\\", "\\\\")) for x in transcript()]
    s = sr.parse_session(lines, SID)
    assert s["project"] == "demo-app"
    assert {f["file"] for f in s["files"]} == {"src/todo.js", "src/app.js", ".env"}
    assert sr.redact("see C:\\Users\\someone\\notes.txt and C:/Users/someone/x") == "see ~\\notes.txt and ~/x"
    page = sr.render_html([sr.make_reel(s, None, False)])
    assert "someone" not in page and "Users" not in page
    assert sr.project_name("C:\\Users\\someone") == "home"


def test_sidechain_only_transcript_is_not_flagged():
    lines = [rec("user", f"side {i}", "2026-01-01T10:00:00Z", isSidechain=True) for i in range(30)]
    assert sr.parse_session(lines, "x")["unreadable"] is False


def test_long_paths_keep_their_tail():
    s = sr.parse_session(transcript(), SID)
    s["files"][0]["file"] = "very/" * 30 + "name.js"
    reel = sr.make_reel(s, None, False)
    shown = reel["top_files"][0][0]
    assert shown.endswith("name.js") and len(shown) == 48

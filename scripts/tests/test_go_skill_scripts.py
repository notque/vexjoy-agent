"""Tests for Go skill shell linters/helpers and kb-compile-cron.sh."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_GO_SCRIPTS_DIR = _REPO_ROOT / "skills" / "programming" / "programming" / "scripts"
_KB_CRON = _REPO_ROOT / "skills" / "kb" / "scripts" / "kb-compile-cron.sh"

_ALL_GO_SCRIPTS = sorted(_GO_SCRIPTS_DIR.glob("*.sh"))
_ALL_CHECK_SCRIPTS = [p for p in _ALL_GO_SCRIPTS if p.name.startswith("check-")]
_ALL_TARGET_SCRIPTS = [*_ALL_GO_SCRIPTS, _KB_CRON]

_HAS_BASH = shutil.which("bash") is not None
_HAS_SHELLCHECK = shutil.which("shellcheck") is not None

pytestmark = pytest.mark.skipif(not _HAS_BASH, reason="bash is required to lint/run shell scripts")


def _run_bash(script: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


class TestShellSyntaxAndLint:
    def test_expected_ten_go_scripts_exist(self) -> None:
        assert len(_ALL_GO_SCRIPTS) == 10
        assert len(_ALL_CHECK_SCRIPTS) == 8
        assert _KB_CRON.exists()

    @pytest.mark.parametrize("script", _ALL_TARGET_SCRIPTS, ids=lambda p: p.name)
    def test_bash_syntax_check(self, script: Path) -> None:
        proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"bash -n failed for {script.name}:\n{proc.stderr}"

    @pytest.mark.skipif(not _HAS_SHELLCHECK, reason="shellcheck not installed")
    @pytest.mark.parametrize("script", _ALL_TARGET_SCRIPTS, ids=lambda p: p.name)
    def test_shellcheck_warning_clean(self, script: Path) -> None:
        proc = subprocess.run(
            ["shellcheck", "-S", "warning", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"shellcheck failed for {script.name}:\n{proc.stdout}\n{proc.stderr}"


_FIXTURES: dict[str, tuple[str, str, str]] = {
    # script_name: (filename, bad_go_code, clean_go_code)
    "check-errors.sh": (
        "err.go",
        "package p\nfunc f() error {\n\tif err != nil {\n\t\treturn err\n\t}\n\treturn nil\n}\n",
        'package p\nimport "fmt"\nfunc f(err error) error {\n\tif err != nil {\n\t\treturn fmt.Errorf("wrap: %w", err)\n\t}\n\treturn nil\n}\n',
    ),
    "check-interface-compliance.sh": (
        "iface.go",
        "package p\ntype Store interface {\n\tGet() error\n}\n",
        "package p\ntype Store interface {\n\tGet() error\n}\ntype mem struct{}\nvar _ Store = (*mem)(nil)\n",
    ),
    "check-sapcc-auth-ordering.sh": (
        "handler.go",
        "package p\nfunc (a *API) GetItem(w http.ResponseWriter, r *http.Request) {\n\tdb.Get(r)\n\ta.authenticate(r)\n}\n",
        "package p\nfunc (a *API) GetItem(w http.ResponseWriter, r *http.Request) {\n\ta.authenticate(r)\n\tdb.Get(r)\n}\n",
    ),
    "check-sapcc-httptest.sh": (
        "handler_test.go",
        "package p\nfunc TestH(t *testing.T) {\n\trec := httptest.NewRecorder()\n\t_ = rec\n}\n",
        "package p\nfunc TestH(t *testing.T) {\n\th := httptest.NewHandler(nil)\n\t_ = h\n}\n",
    ),
    "check-sapcc-identify-endpoint.sh": (
        "endpoint.go",
        "package p\nfunc (a *API) HandleFoo(w http.ResponseWriter, r *http.Request) {\n\tw.WriteHeader(200)\n}\n",
        'package p\nfunc (a *API) HandleFoo(w http.ResponseWriter, r *http.Request) {\n\thttpapi.IdentifyEndpoint(r, "/v1/foo")\n\tw.WriteHeader(200)\n}\n',
    ),
    "check-sapcc-json-strict.sh": (
        "decode.go",
        "package p\nfunc dec(r io.Reader, dst any) error {\n\tdec := json.NewDecoder(r)\n\treturn dec.Decode(dst)\n}\n",
        "package p\nfunc dec(r io.Reader, dst any) error {\n\tdec := json.NewDecoder(r)\n\tdec.DisallowUnknownFields()\n\treturn dec.Decode(dst)\n}\n",
    ),
    "check-sapcc-time-now.sh": (
        "clock.go",
        "package p\nfunc now() time.Time {\n\treturn time.Now()\n}\n",
        "package p\nfunc now() time.Time {\n\treturn time.Now() // time.Now OK\n}\n",
    ),
    "check-sapcc-todo-format.sh": (
        "todo.go",
        "package p\n// TODO: fix\nfunc f() {}\n",
        "package p\n// TODO(alice): remove fallback after migration https://example.com/issue/42\nfunc f() {}\n",
    ),
}


@pytest.mark.skipif(os.name != "posix", reason="Go check script execution uses POSIX find/grep/sed")
class TestGoCheckScriptsExecution:
    @pytest.mark.parametrize("script_name", sorted(_FIXTURES))
    def test_positive_and_negative_fixtures_with_json(self, tmp_path: Path, script_name: str) -> None:
        script = _GO_SCRIPTS_DIR / script_name
        filename, bad_code, clean_code = _FIXTURES[script_name]

        bad_dir = tmp_path / "bad"
        bad_dir.mkdir()
        (bad_dir / filename).write_text(bad_code, encoding="utf-8")

        bad_proc = _run_bash(script, "--json", str(bad_dir))
        assert bad_proc.returncode == 1, f"{script_name} bad fixture stderr={bad_proc.stderr} stdout={bad_proc.stdout}"
        bad_data = json.loads(bad_proc.stdout)
        if script_name == "check-interface-compliance.sh":
            assert bad_data["count_missing"] == 1
            assert isinstance(bad_data["missing"][0]["line"], int)
        else:
            assert bad_data["total"] == 1
            assert isinstance(bad_data["findings"][0]["line"], int)
            if script_name == "check-sapcc-auth-ordering.sh":
                assert bad_data["findings"][0]["handler"] == "GetItem"
            elif script_name == "check-sapcc-identify-endpoint.sh":
                assert bad_data["findings"][0]["handler"] == "HandleFoo"

        clean_dir = tmp_path / "clean"
        clean_dir.mkdir()
        (clean_dir / filename).write_text(clean_code, encoding="utf-8")

        clean_proc = _run_bash(script, "--json", str(clean_dir))
        assert clean_proc.returncode == 0, (
            f"{script_name} clean fixture stderr={clean_proc.stderr} stdout={clean_proc.stdout}"
        )
        clean_data = json.loads(clean_proc.stdout)
        if script_name == "check-interface-compliance.sh":
            assert clean_data["count_missing"] == 0
        else:
            assert clean_data["total"] == 0

    @pytest.mark.skipif(os.name != "posix", reason="Colon in directory name is invalid on Windows")
    @pytest.mark.parametrize("script_name", sorted(_FIXTURES))
    def test_colon_in_path_preserves_file_and_int_line_in_json(self, tmp_path: Path, script_name: str) -> None:
        script = _GO_SCRIPTS_DIR / script_name
        filename, bad_code, _ = _FIXTURES[script_name]

        colon_dir = tmp_path / "pkg:v1:api"
        colon_dir.mkdir()
        target_file = colon_dir / filename
        target_file.write_text(bad_code, encoding="utf-8")

        proc = _run_bash(script, "--json", str(colon_dir))
        assert proc.returncode == 1, f"{script_name} stderr={proc.stderr} stdout={proc.stdout}"
        data = json.loads(proc.stdout)
        items = data["missing"] if script_name == "check-interface-compliance.sh" else data["findings"]
        assert len(items) == 1
        assert items[0]["file"] == str(target_file)
        assert isinstance(items[0]["line"], int)
        assert items[0]["line"] >= 1


@pytest.mark.skipif(os.name != "posix", reason="Uses POSIX bash stub binaries")
class TestBenchAndUtilityScripts:
    def test_bench_compare_limit_truncates_text_and_json_output(self, tmp_path: Path) -> None:
        fake_bin = tmp_path / "bin"
        fake_bin.mkdir()
        fake_go = fake_bin / "go"
        fake_go.write_text(
            "#!/usr/bin/env bash\n"
            "echo 'goos: linux'\n"
            "echo 'BenchmarkOne-8   100   10 ns/op'\n"
            "echo 'BenchmarkTwo-8   100   20 ns/op'\n"
            "echo 'BenchmarkThree-8 100   30 ns/op'\n"
            "echo 'PASS'\n",
            encoding="utf-8",
        )
        fake_go.chmod(0o755)
        env = dict(os.environ, PATH=f"{fake_bin}:{os.environ.get('PATH', '')}")

        text_proc = _run_bash(_GO_SCRIPTS_DIR / "bench-compare.sh", "--limit", "2", "./...", env=env)
        assert text_proc.returncode == 0, text_proc.stderr
        bench_lines = [line for line in text_proc.stdout.splitlines() if line.startswith("Benchmark")]
        assert len(bench_lines) == 2
        assert "showing first 2 (--limit 2)" in text_proc.stdout

        json_proc = _run_bash(_GO_SCRIPTS_DIR / "bench-compare.sh", "--json", "--limit", "2", "./...", env=env)
        assert json_proc.returncode == 0, json_proc.stderr
        payload = json.loads(json_proc.stdout)
        assert payload["benchmarks_found"] == 3
        assert payload["truncated"] is True
        json_bench_lines = [line for line in payload["output"].splitlines() if line.startswith("Benchmark")]
        assert len(json_bench_lines) == 2

    def test_gen_table_test_json_and_parallel(self) -> None:
        proc = _run_bash(_GO_SCRIPTS_DIR / "gen-table-test.sh", "--json", "--parallel", "ParseConfig", "config")
        assert proc.returncode == 0
        meta = json.loads(proc.stdout)
        assert meta == {
            "func": "ParseConfig",
            "package": "config",
            "output_file": "",
            "parallel": True,
            "written": False,
        }
        assert "t.Parallel()" in proc.stderr

    def test_kb_compile_cron_skips_invalid_autodiscovered_topic_dirs(self, tmp_path: Path) -> None:
        # Stage a mini repo layout with a copy of kb-compile-cron.sh and stub claude
        repo = tmp_path / "repo"
        script_copy = repo / "skills" / "kb" / "scripts" / "kb-compile-cron.sh"
        script_copy.parent.mkdir(parents=True)
        shutil.copy2(_KB_CRON, script_copy)

        bad_topic = repo / "research" / "evil topic;id"
        bad_topic.mkdir(parents=True)
        (bad_topic / "kb.yaml").write_text("name: evil\n", encoding="utf-8")

        # No valid topics -> script should skip the invalid topic with a warning and exit 0 cleanly
        proc = _run_bash(script_copy)
        assert proc.returncode == 0, proc.stderr
        assert "Skipping invalid topic directory name" in proc.stderr
        assert "No KB topics found" in proc.stdout

package main

import (
	"bytes"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"
)

func bashEvent(t *testing.T, command string) []byte {
	t.Helper()
	b, err := json.Marshal(map[string]any{
		"tool_name":       "Bash",
		"hook_event_name": "PreToolUse",
		"cwd":             "/tmp",
		"tool_input":      map[string]any{"command": command},
	})
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func checkFor(t *testing.T, hook string, raw []byte) string {
	t.Helper()
	p, why := parsePayload(raw)
	if why != "" {
		return why
	}
	return rules[hook].check(p)
}

// TestRulesSendTriggersToPython pins each rule's trigger words: an input the
// Python hook acts on must never be skipped.
func TestRulesSendTriggersToPython(t *testing.T) {
	cases := []struct {
		hook, command string
		skip          bool
	}{
		{"pretool-branch-safety.py", "ls -la", true},
		{"pretool-branch-safety.py", "git commit -m x", false},
		{"pretool-branch-safety.py", "GIT COMMIT -m x", false},
		{"ci-merge-gate.py", "gh pr view 3", true},
		{"ci-merge-gate.py", "git merge main", true},
		{"ci-merge-gate.py", "gh pr merge 3", false},
		{"ci-merge-gate.py", "GH PR MERGE 3", false},
		{"ci-merge-gate.py", "gh api repos/x/y", true},
		{"ci-merge-gate.py", "gh api -X PUT repos/x/y/pulls/3/merge", false},
		{"ci-merge-gate.py", "gh api graphql --input q.json", false},
		{"ci-merge-gate.py", "curl example.test/graphql", true},
		{"pretool-review-before-push-gate.py", "git status", true},
		{"pretool-review-before-push-gate.py", "git push", false},
		{"pretool-review-before-push-gate.py", "gh pr create", false},
		{"pretool-ruff-format-gate.py", "git status", true},
		{"pretool-ruff-format-gate.py", `git pu"sh"`, false},
		{"pretool-ruff-format-gate.py", `git pu\sh`, false},
		{"pretool-ruff-format-gate.py", "cd ~nobody && ls", false},
		{"pretool-private-name-leak-gate.py", "ls", true},
		{"pretool-private-name-leak-gate.py", "gh pr create", false},
		{"pretool-private-name-leak-gate.py", "git -C x push", false},
		{"security-review-hook.py", "ls", true},
		{"security-review-hook.py", "git Commit", false},
		{"adr-lifecycle-on-merge.py", "ls", true},
		{"adr-lifecycle-on-merge.py", "gh pr merge 3", false},
		{"posttool-rename-sweep.py", "git status", true},
		{"posttool-rename-sweep.py", "git mv a b", false},
		{"posttool-bash-injection-scan.py", "ls -la", true},
		{"posttool-bash-injection-scan.py", "ls 2>&1", false},
		{"posttool-bash-injection-scan.py", "echo x | tee f", false},
		{"posttool-bash-injection-scan.py", "cp a b", false},
		{"posttool-session-reads.py", "ls", true},
		{"posttool-session-reads.py", "  cat README.md", false},
		{"posttool-session-reads.py", "\ttail -n 3 f", false},
		{"posttool-session-reads.py", "git log | head", true},
	}
	for _, c := range cases {
		got := checkFor(t, c.hook, bashEvent(t, c.command)) == ""
		if got != c.skip {
			t.Errorf("%s %q: skip=%v, want %v", c.hook, c.command, got, c.skip)
		}
	}
}

func TestSecurityReviewOnlySkipsPreToolUse(t *testing.T) {
	raw := []byte(`{"tool_name":"Bash","hook_event_name":"PostToolUse","tool_input":{"command":"ls"}}`)
	if why := checkFor(t, "security-review-hook.py", raw); why == "" {
		t.Fatal("PostToolUse event skipped; handle_post_tool_use prints output")
	}
}

// TestOddInputGoesToPython covers fail-closed parsing: anything the gate
// cannot prove it reads the way Python does runs Python.
func TestOddInputGoesToPython(t *testing.T) {
	deep := strings.Repeat("[", 100) + strings.Repeat("]", 100)
	cases := map[string]string{
		"empty":          "",
		"not json":       "{",
		"list":           "[]",
		"trailing":       `{"tool_name":"Bash","tool_input":{"command":"ls"}} {}`,
		"nan":            `{"tool_name":"Bash","tool_input":{"command":"ls"},"x":NaN}`,
		"string input":   `{"tool_name":"Bash","tool_input":"ls"}`,
		"no command":     `{"tool_name":"Bash","tool_input":{}}`,
		"int command":    `{"tool_name":"Bash","tool_input":{"command":3}}`,
		"other tool":     `{"tool_name":"Read","tool_input":{"command":"ls"}}`,
		"unicode cmd":    `{"tool_name":"Bash","tool_input":{"command":"ls é"}}`,
		"escaped ctrl":   `{"tool_name":"Bash","tool_input":{"command":"ls \u000b"}}`,
		"lone surrogate": `{"tool_name":"Bash","tool_input":{"command":"\ud800"}}`,
		"bom":            "\xef\xbb\xbf" + `{"tool_name":"Bash","tool_input":{"command":"ls"}}`,
		"deep":           `{"tool_name":"Bash","tool_input":{"command":"ls"},"x":` + deep + `}`,
		"bad utf8":       "{\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"ls\"},\"x\":\"\xff\"}",
	}
	for name, raw := range cases {
		if why := checkFor(t, "pretool-branch-safety.py", []byte(raw)); why == "" {
			t.Errorf("%s: skipped, want python", name)
		}
	}
}

func TestEnvForcesPython(t *testing.T) {
	in := stdinResult{buf: bashEvent(t, "ls"), complete: true}
	hook := filepath.Join("..", "pretool-private-name-leak-gate.py")
	if why := decide(hook, nil, in); why != "" {
		t.Fatalf("plain ls not skipped: %s", why)
	}
	t.Setenv("PRIVATE_NAME_GATE_BYPASS", "1")
	if decide(hook, nil, in) == "" {
		t.Fatal("bypass env set (python prints BYPASSED) but call was skipped")
	}
	t.Setenv("PRIVATE_NAME_GATE_BYPASS", "")
	t.Setenv("CLAUDE_HOOKS_DEBUG", "1")
	if decide(hook, nil, in) == "" {
		t.Fatal("CLAUDE_HOOKS_DEBUG set but call was skipped")
	}
	t.Setenv("CLAUDE_HOOKS_DEBUG", "")
	t.Setenv("VEXJOY_GATE", "off")
	if decide(hook, nil, in) == "" {
		t.Fatal("VEXJOY_GATE=off but call was skipped")
	}
}

func TestUnlistedHookAndExtraArgsGoToPython(t *testing.T) {
	in := stdinResult{buf: bashEvent(t, "ls"), complete: true}
	if decide(filepath.Join("..", "pretool-unified-gate.py"), nil, in) == "" {
		t.Fatal("unified gate has no rule and must always run python")
	}
	if decide(filepath.Join("..", "pretool-branch-safety.py"), []string{"--x"}, in) == "" {
		t.Fatal("extra hook arguments must run python")
	}
	if decide(filepath.Join("..", "pretool-branch-safety.py"), nil, stdinResult{buf: in.buf}) == "" {
		t.Fatal("incomplete stdin must run python")
	}
}

// TestPinsMatchRepo fails when a gated hook or a lib module it imports
// changed: redo its audit in README.md, then `go run . -pins ../ > pins.json`.
func TestPinsMatchRepo(t *testing.T) {
	got, err := computePins("..")
	if err != nil {
		t.Fatal(err)
	}
	want, err := loadPins()
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatal("pins.json is stale: a gated hook or its lib changed; re-audit, then regenerate with `go run . -pins ../ > pins.json`")
	}
}

func TestEditedHookLosesItsRule(t *testing.T) {
	dir := t.TempDir()
	pins, err := computePins("..")
	if err != nil {
		t.Fatal(err)
	}
	for rel := range pins["pretool-branch-safety.py"] {
		src, err := os.ReadFile(filepath.Join("..", rel))
		if err != nil {
			t.Fatal(err)
		}
		if err := os.MkdirAll(filepath.Dir(filepath.Join(dir, rel)), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, rel), src, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	hook := filepath.Join(dir, "pretool-branch-safety.py")
	in := stdinResult{buf: bashEvent(t, "ls"), complete: true}
	if why := decide(hook, nil, in); why != "" {
		t.Fatalf("unchanged copy not skipped: %s", why)
	}
	f, err := os.OpenFile(filepath.Join(dir, "lib", "git_cmd.py"), os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		t.Fatal(err)
	}
	f.WriteString("\n# edited\n")
	f.Close()
	if decide(hook, nil, in) == "" {
		t.Fatal("lib edited after audit but call was skipped")
	}
}

func TestStdoutForMatchesPythonPrint(t *testing.T) {
	want := emptyPostToolUse + "\n"
	if runtime.GOOS == "windows" {
		want = emptyPostToolUse + "\r\n"
	}
	if got := stdoutFor(emptyPostToolUse); got != want {
		t.Fatalf("got %q, want %q", got, want)
	}
	if stdoutFor("") != "" {
		t.Fatal("silent rule must print nothing")
	}
}

// TestPythonPathPassesBytesThrough runs a stand-in pyrun.sh and checks that
// stdin, stdout, stderr, and the exit code cross the gate unchanged.
func TestPythonPathPassesBytesThrough(t *testing.T) {
	if _, err := exec.LookPath("sh"); err != nil {
		t.Skip("no sh")
	}
	dir := t.TempDir()
	pyrun := filepath.Join(dir, "pyrun.sh")
	script := "printf 'inner=%s args=%s|' \"$VEXJOY_GATE_INNER\" \"$*\"; cat; printf 'err-line' >&2; exit 3\n"
	if err := os.WriteFile(pyrun, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	hook := filepath.Join(dir, "unknown-hook.py")
	in := []byte(`{"tool_name":"Bash","tool_input":{"command":"git commit"}}`)
	var out, errb bytes.Buffer
	code := run([]string{"--pyrun", pyrun, hook}, bytes.NewReader(in), &out, &errb)
	if code != 3 {
		t.Fatalf("exit %d, want 3", code)
	}
	if want := "inner=1 args=" + hook + "|" + string(in); out.String() != want {
		t.Fatalf("stdout %q, want %q", out.String(), want)
	}
	if errb.String() != "err-line" {
		t.Fatalf("stderr %q", errb.String())
	}
}

func TestOversizedStdinStreamsWhole(t *testing.T) {
	if _, err := exec.LookPath("sh"); err != nil {
		t.Skip("no sh")
	}
	dir := t.TempDir()
	pyrun := filepath.Join(dir, "pyrun.sh")
	if err := os.WriteFile(pyrun, []byte("wc -c | tr -d ' '\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	big := bytes.Repeat([]byte("a"), 3*maxPayload+7)
	var out, errb bytes.Buffer
	code := run([]string{"--pyrun", pyrun, filepath.Join("..", "pretool-branch-safety.py")}, bytes.NewReader(big), &out, &errb)
	if code != 0 || strings.TrimSpace(out.String()) != "3145735" {
		t.Fatalf("code %d out %q err %q", code, out.String(), errb.String())
	}
}

// TestPyrunRoutesExactlyTheGatedHooks keeps pyrun.sh's case list equal to
// the rule table: a hook missing there never reaches its rule, and a hook
// listed without a rule pays the gate's start-up for nothing.
func TestPyrunRoutesExactlyTheGatedHooks(t *testing.T) {
	src, err := os.ReadFile(filepath.Join("..", "lib", "pyrun.sh"))
	if err != nil {
		t.Fatal(err)
	}
	s := string(src)
	start := strings.Index(s, "case ${1##*/} in")
	end := strings.Index(s[start:], ")\n")
	if start < 0 || end < 0 {
		t.Fatal("pyrun.sh gate case list not found")
	}
	list := strings.NewReplacer("case ${1##*/} in", "", "\\", "", "\n", " ").Replace(s[start : start+end])
	got := map[string]bool{}
	for _, f := range strings.Split(list, "|") {
		if f = strings.TrimSpace(f); f != "" {
			got[f] = true
		}
	}
	want := map[string]bool{}
	for name := range rules {
		want[name] = true
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("pyrun.sh routes %v, rules hold %v", got, want)
	}
}

// handOver builds a stand-in pyrun.sh, hookrun.py, hook, and python in a
// temp dir. The python and pyrun.sh print which one ran, the gate variables
// they saw, their arguments, and stdin.
func handOver(t *testing.T) (dir, pyrun, hook, py string) {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("stand-ins are sh scripts")
	}
	if _, err := exec.LookPath("sh"); err != nil {
		t.Skip("no sh")
	}
	dir = t.TempDir()
	pyrun = filepath.Join(dir, "lib", "pyrun.sh")
	hook = filepath.Join(dir, "hook.py")
	py = filepath.Join(dir, "bin", "python3")
	show := `printf '%s inner=%s py=%s args=%s|' "$0" "$VEXJOY_GATE_INNER" "$VEXJOY_GATE_PY" "$*"; cat; printf 'err' >&2; exit 4` + "\n"
	for path, body := range map[string]string{
		pyrun:                                   show,
		py:                                      "#!/bin/sh\n" + show,
		hook:                                    "print('hook')\n",
		filepath.Join(dir, "lib", "hookrun.py"): "# launcher\n",
	} {
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(body), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	return dir, pyrun, hook, py
}

func runHandOver(t *testing.T, pyrun, hook string) (int, string, string) {
	t.Helper()
	in := `{"tool_name":"Bash","tool_input":{"command":"x"}}`
	var out, errb bytes.Buffer
	code := run([]string{"--pyrun", pyrun, hook}, strings.NewReader(in), &out, &errb)
	return code, strings.TrimSuffix(out.String(), in), errb.String()
}

// TestHandedOverPythonRunsTheLauncherDirectly: with VEXJOY_GATE_PY the gate
// runs python on lib/hookrun.py itself, with no second sh, and neither gate
// variable reaches python.
func TestHandedOverPythonRunsTheLauncherDirectly(t *testing.T) {
	dir, pyrun, hook, py := handOver(t)
	t.Setenv("VEXJOY_GATE_PY", py)
	t.Setenv("VEXJOY_GATE_INNER", "")
	t.Setenv("VEXJOY_HOOKRUN", "")
	code, out, errb := runHandOver(t, pyrun, hook)
	want := py + " inner= py= args=" + filepath.Join(dir, "lib", "hookrun.py") + " " + hook + "|"
	if code != 4 || out != want || errb != "err" {
		t.Fatalf("code %d out %q err %q, want 4 %q", code, out, errb, want)
	}
}

func TestHookrunOffRunsTheHookDirectly(t *testing.T) {
	_, pyrun, hook, py := handOver(t)
	t.Setenv("VEXJOY_GATE_PY", py)
	t.Setenv("VEXJOY_HOOKRUN", "off")
	if code, out, _ := runHandOver(t, pyrun, hook); code != 4 || out != py+" inner= py= args="+hook+"|" {
		t.Fatalf("code %d out %q", code, out)
	}
}

func TestMissingLauncherRunsTheHookDirectly(t *testing.T) {
	dir, pyrun, hook, py := handOver(t)
	if err := os.Remove(filepath.Join(dir, "lib", "hookrun.py")); err != nil {
		t.Fatal(err)
	}
	t.Setenv("VEXJOY_GATE_PY", py)
	t.Setenv("VEXJOY_HOOKRUN", "")
	if code, out, _ := runHandOver(t, pyrun, hook); code != 4 || out != py+" inner= py= args="+hook+"|" {
		t.Fatalf("code %d out %q", code, out)
	}
}

// TestUnusableHandedOverPythonFallsBackToPyrun: a missing or non-executable
// python, or a hook path the gate cannot see, goes through sh pyrun.sh.
func TestUnusableHandedOverPythonFallsBackToPyrun(t *testing.T) {
	dir, pyrun, hook, py := handOver(t)
	noexec := filepath.Join(dir, "bin", "noexec")
	if err := os.WriteFile(noexec, []byte("#!/bin/sh\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct{ py, hook string }{
		{filepath.Join(dir, "gone", "python3"), hook},
		{noexec, hook},
		{dir, hook},
		{py, "/c/not/a/native/path/hook.py"},
	} {
		t.Setenv("VEXJOY_GATE_PY", c.py)
		code, out, _ := runHandOver(t, pyrun, c.hook)
		if want := pyrun + " inner=1 py= args=" + c.hook + "|"; code != 4 || out != want {
			t.Fatalf("py %s hook %s: code %d out %q, want %q", c.py, c.hook, code, out, want)
		}
	}
}

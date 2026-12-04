package main

import (
	"os"
	"runtime"
	"strings"
)

// emptyPostToolUse is the exact line hook_utils.empty_output("PostToolUse")
// prints: json.dumps of {"hookSpecificOutput": {"hookEventName": ...}} plus
// print()'s newline.
const emptyPostToolUse = `{"hookSpecificOutput": {"hookEventName": "PostToolUse"}}`

// rule says when one hook is a provable no-op. Every check names the Python
// condition it mirrors; hooks/gate/README.md holds the audit table.
type rule struct {
	// env names variables that send the call to python whenever they are
	// set: bypass and debug switches that change what the hook prints.
	env []string
	// check returns "" when python would exit 0 with output equal to stdout
	// and no side effect, else the reason python must run.
	check func(p *payload) string
	// stdout is the exact text python prints on the no-op path ("" = none).
	stdout string
}

// globalEnv forces python for every hook. CLAUDE_HOOKS_DEBUG makes hooks
// print and log debug lines; VEXJOY_GATE=off switches the gate off.
var globalEnv = []string{"CLAUDE_HOOKS_DEBUG"}

// rules is keyed by hook file name. A hook not listed always runs python.
//
// pretool-unified-gate.py is deliberately absent: its six Bash checks
// (dangerous commands, secrets, sysadmin footguns, public dev servers,
// .gitignore, git submission) span ~200 patterns with stderr advisories on
// allow paths, and no short substring is a proven precondition for all.
var rules = map[string]rule{
	// GIT_COMMIT_RE (git_cmd.py, IGNORECASE) ends in the literal "commit";
	// main() exits 0 before any other work when it does not match.
	"pretool-branch-safety.py": {
		env:   []string{"BRANCH_SAFETY_BYPASS"},
		check: bashCommandLacksAll("commit"),
	},
	// main(): `if "gh" not in cmd_lower or "merge" not in cmd_lower: return`.
	"ci-merge-gate.py": {
		env:   []string{"CI_MERGE_GATE_BYPASS"},
		check: bashCommandLacksAny("gh", "merge"),
	},
	// main(): `not _QUICK_RE.search(command)` with
	// _QUICK_RE = \bpush\b|\bgh(?:\.exe)?\b (IGNORECASE) returns at once.
	"pretool-review-before-push-gate.py": {
		env:   []string{"REVIEW_PUSH_GATE_BYPASS"},
		check: bashCommandLacksAll("push", "gh"),
	},
	// _push_cwds() records a push only for a shlex token equal to "push";
	// shlex drops quotes and backslashes, so the text with ' " \ removed
	// must contain "push". Before that it runs expanduser() on cd, -C, and
	// cwd paths, which raises on ~user, so any "~" goes to python.
	"pretool-ruff-format-gate.py": {
		env:   []string{"RUFF_FORMAT_GATE_BYPASS"},
		check: ruffGateNoop,
	},
	// main(): `not _CMD_RE.search(command)` exits 0; every _CMD_RE branch
	// holds the literal "commit", "push", or "gh" (case-sensitive).
	"pretool-private-name-leak-gate.py": {
		env:   []string{"PRIVATE_NAME_GATE_BYPASS"},
		check: bashCommandLacksAll("commit", "push", "gh"),
	},
	// main() dispatches on hook_event_name; handle_pre_tool_use() exits 0
	// when GIT_COMMIT_RE (literal "commit", IGNORECASE) does not match.
	"security-review-hook.py": {
		env:   []string{"VEXJOY_SECURITY_REVIEW_DISABLE", "VEXJOY_SECURITY_REVIEW_SKIP"},
		check: securityReviewPreNoop,
	},
	// main(): `"git" not in command or "commit" not in command` returns.
	// The bypass branch prints to stderr before reading stdin.
	"pretool-commit-verification-gate.py": {
		env:   []string{"COMMIT_VERIFY_GATE_BYPASS"},
		check: bashCommandLacksAny("git", "commit"),
	},
	// _command_has_merge(): `"merge" not in command` -> False, so main()
	// prints empty_output(EVENT_NAME).
	"adr-lifecycle-on-merge.py": {
		env:    []string{"ADR_LIFECYCLE_ON_MERGE_BYPASS"},
		check:  bashCommandLacksAll("merge"),
		stdout: emptyPostToolUse,
	},
	// main(): `if "git mv" not in command: return` (exact, case-sensitive).
	"posttool-rename-sweep.py": {
		env:   []string{"POSTTOOL_RENAME_SWEEP_BYPASS"},
		check: renameSweepNoop,
	},
	// _extract_written_paths(): every _WRITE_PATTERNS regex needs ">",
	// "tee", or "cp"; no candidate path -> empty_output(EVENT_NAME).
	"posttool-bash-injection-scan.py": {
		env:    []string{"POSTTOOL_BASH_INJECTION_SCAN_BYPASS"},
		check:  bashCommandLacksAll(">", "tee", "cp"),
		stdout: emptyPostToolUse,
	},
	// bash_read_paths(): `_READ_CMD_RE.match(command)` with
	// ^\s*(cat|sed|head|tail|less|bat)\b fails -> no paths -> main()
	// returns before touching .claude/session-reads.txt. Read events always
	// record, so only Bash is gated.
	"posttool-session-reads.py": {
		env:   []string{"POSTTOOL_SESSION_READS_BYPASS"},
		check: sessionReadsNoop,
	},
}

// stdoutFor returns the bytes python's print() writes for line: text-mode
// stdout turns "\n" into "\r\n" on Windows.
func stdoutFor(line string) string {
	if line == "" {
		return ""
	}
	if runtime.GOOS == "windows" {
		return line + "\r\n"
	}
	return line + "\n"
}

// envForcesPython returns the first listed variable that is set and not empty.
func envForcesPython(names []string) string {
	for _, n := range names {
		if os.Getenv(n) != "" {
			return n
		}
	}
	return ""
}

// bashCommand returns tool_input.command for a Bash event when every field
// on the way is the expected JSON type and the command is plain ASCII.
func bashCommand(p *payload) (string, string) {
	if name, _ := str(p.event, "tool_name"); name != "Bash" {
		return "", "tool_name is not Bash"
	}
	ti, ok := p.event["tool_input"].(map[string]any)
	if !ok {
		return "", "tool_input is not an object"
	}
	cmd, ok := str(ti, "command")
	if !ok {
		return "", "tool_input.command is missing or not a string"
	}
	if !plain(cmd) {
		return "", "command has non-ASCII or control characters"
	}
	return cmd, ""
}

// bashCommandLacksAll is a no-op check when the lower-cased command holds
// none of words. Lower-casing makes the test a superset of both the
// case-sensitive and the IGNORECASE Python conditions.
func bashCommandLacksAll(words ...string) func(*payload) string {
	return func(p *payload) string {
		cmd, why := bashCommand(p)
		if why != "" {
			return why
		}
		low := strings.ToLower(cmd)
		for _, w := range words {
			if strings.Contains(low, w) {
				return "command contains " + w
			}
		}
		return ""
	}
}

// bashCommandLacksAny is a no-op check when the lower-cased command misses
// at least one of words (Python: `a not in cmd or b not in cmd`).
func bashCommandLacksAny(words ...string) func(*payload) string {
	return func(p *payload) string {
		cmd, why := bashCommand(p)
		if why != "" {
			return why
		}
		low := strings.ToLower(cmd)
		for _, w := range words {
			if !strings.Contains(low, w) {
				return ""
			}
		}
		return "command contains " + strings.Join(words, " and ")
	}
}

func ruffGateNoop(p *payload) string {
	cmd, why := bashCommand(p)
	if why != "" {
		return why
	}
	if strings.Contains(cmd, "~") {
		return "command contains ~ (expanduser can raise)"
	}
	// default_cwd = event.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR")
	var cwd string
	switch v := p.event["cwd"].(type) {
	case nil:
	case string:
		cwd = v
	default:
		return "cwd is not a string"
	}
	if cwd == "" {
		cwd = os.Getenv("CLAUDE_PROJECT_DIR")
	}
	if !plain(cwd) || strings.HasPrefix(cwd, "~") {
		return "cwd is not a plain path"
	}
	stripped := strings.NewReplacer("'", "", `"`, "", `\`, "").Replace(strings.ToLower(cmd))
	if strings.Contains(stripped, "push") {
		return "command may hold a push token"
	}
	return ""
}

func securityReviewPreNoop(p *payload) string {
	if ev, _ := str(p.event, "hook_event_name"); ev != "PreToolUse" {
		return "hook_event_name is not PreToolUse"
	}
	return bashCommandLacksAll("commit")(p)
}

func renameSweepNoop(p *payload) string {
	cmd, why := bashCommand(p)
	if why != "" {
		return why
	}
	if strings.Contains(cmd, "git mv") {
		return "command contains git mv"
	}
	return ""
}

func sessionReadsNoop(p *payload) string {
	cmd, why := bashCommand(p)
	if why != "" {
		return why
	}
	// plain() leaves space, tab, LF, and CR as the only \s characters.
	head := strings.ToLower(strings.TrimLeft(cmd, " \t\n\r"))
	for _, w := range []string{"cat", "sed", "head", "tail", "less", "bat"} {
		if strings.HasPrefix(head, w) {
			return "command starts with " + w
		}
	}
	return ""
}

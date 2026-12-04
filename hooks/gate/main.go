// Command vexgate answers the common no-op hook call without starting
// python, and runs the python hook for everything else.
//
// hooks/lib/pyrun.sh execs it as
//
//	vexgate --pyrun <pyrun.sh> <hook.py> [args...]
//
// with the hook's stdin. vexgate reads stdin once and looks up the hook's
// rule. When the rule proves the hook is a no-op (exit 0, the same stdout,
// no stderr, no side effect) it prints that stdout and exits 0. Otherwise it
// runs the python hook (runPython: the python pyrun.sh handed over on
// lib/hookrun.py, else `sh <pyrun.sh> <hook.py> [args...]` with
// VEXJOY_GATE_INNER=1), feeds it the same stdin bytes, and passes stdout,
// stderr, and the exit code through. Any doubt runs python. See README.md for
// the per-hook audit.
//
// Other modes:
//
//	vexgate -explain <hook.py>  print "skip" or "python: <reason>" for stdin
//	vexgate -pins <hooks dir>   print the pin JSON for the gated hooks
//	vexgate -version            print the build's pin digest
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
)

func main() {
	os.Exit(run(os.Args[1:], os.Stdin, os.Stdout, os.Stderr))
}

func run(args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	if len(args) == 0 {
		fmt.Fprintln(stderr, "usage: vexgate --pyrun <pyrun.sh> <hook.py> [args...]")
		return 1
	}
	switch args[0] {
	case "-pins":
		if len(args) != 2 {
			fmt.Fprintln(stderr, "usage: vexgate -pins <hooks dir>")
			return 1
		}
		p, err := computePins(args[1])
		if err != nil {
			fmt.Fprintln(stderr, "vexgate:", err)
			return 1
		}
		b, _ := json.MarshalIndent(p, "", "  ")
		fmt.Fprintln(stdout, string(b))
		return 0
	case "-version":
		sum := sha256.Sum256(pinsJSON)
		fmt.Fprintln(stdout, "vexgate pins", hex.EncodeToString(sum[:8]))
		return 0
	case "-explain":
		if len(args) != 2 {
			fmt.Fprintln(stderr, "usage: vexgate -explain <hook.py> < event.json")
			return 1
		}
		in := readStdin(stdin)
		if why := decide(args[1], nil, in); why != "" {
			fmt.Fprintln(stdout, "python:", why)
		} else {
			fmt.Fprintln(stdout, "skip")
		}
		return 0
	}

	pyrun := ""
	if args[0] == "--pyrun" && len(args) >= 3 {
		pyrun, args = args[1], args[2:]
	}
	hook, extra := args[0], args[1:]
	if pyrun == "" {
		pyrun = filepath.Join(filepath.Dir(hook), "lib", "pyrun.sh")
	}

	in := readStdin(stdin)
	if why := decide(hook, extra, in); why == "" {
		io.WriteString(stdout, stdoutFor(rules[filepath.Base(hook)].stdout))
		return 0
	}
	var body io.Reader = bytes.NewReader(in.buf)
	if in.rest != nil {
		body = io.MultiReader(body, in.rest)
	}
	return runPython(pyrun, hook, extra, body, stdout, stderr)
}

// decide returns "" when the hook is a provable no-op for this input, else
// the reason python must run.
func decide(hook string, extra []string, in stdinResult) string {
	if os.Getenv("VEXJOY_GATE") == "off" {
		return "VEXJOY_GATE=off"
	}
	if len(extra) > 0 {
		return "hook has extra arguments"
	}
	name := filepath.Base(hook)
	r, ok := rules[name]
	if !ok {
		return "no rule for " + name
	}
	if v := envForcesPython(globalEnv); v != "" {
		return v + " is set"
	}
	if v := envForcesPython(r.env); v != "" {
		return v + " is set"
	}
	if !in.complete {
		return "stdin not fully read"
	}
	p, why := parsePayload(in.buf)
	if why != "" {
		return why
	}
	if why := r.check(p); why != "" {
		return why
	}
	// Last, since it reads files: the audited code must be the code python runs.
	pins, err := loadPins()
	if err != nil {
		return err.Error()
	}
	return pinsMatch(pins, filepath.Dir(hook), name)
}

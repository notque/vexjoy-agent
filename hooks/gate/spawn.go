package main

import (
	"fmt"
	"io"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strings"
)

// runPython runs the python hook and returns its exit code. stdout and
// stderr are the gate's own descriptors, so the bytes pass through
// untouched.
//
// When pyrun.sh handed over its pinned python (VEXJOY_GATE_PY), the gate runs
// `<python> <lib/hookrun.py> <hook> [extra...]` itself, as pyrun.sh would,
// which saves a second sh start. Anything doubtful about that (python, hook,
// or launcher not a usable file here, or the start fails) falls back to
// `sh <pyrun> <hook> [extra...]` with VEXJOY_GATE_INNER=1, so pyrun.sh picks
// the interpreter exactly as it does without the gate and skips the gate.
// Neither variable reaches the hook.
func runPython(pyrun, hook string, extra []string, body io.Reader, stdout, stderr io.Writer) int {
	env := cleanEnv(os.Environ())
	if py, args := directArgs(pyrun, hook, extra); py != "" {
		if code, started := spawn(py, args, env, body, stdout, stderr, hook); started {
			return code
		}
	}
	sh, err := exec.LookPath("sh")
	if err != nil {
		fmt.Fprintf(stderr, "[vexgate] no sh on PATH to run %s: %v\n", hook, err)
		return 1
	}
	code, started := spawn(sh, append([]string{pyrun, hook}, extra...), append(env, "VEXJOY_GATE_INNER=1"), body, stdout, stderr, hook)
	if !started {
		fmt.Fprintf(stderr, "[vexgate] cannot start python for %s\n", hook)
	}
	return code
}

// directArgs returns the handed-over python and its arguments, or "" when
// the gate must go through sh pyrun.sh. Every path must be a regular file
// the gate itself can see, so a path only sh understands (Git Bash's /c/...
// on Windows) never reaches a native python, which would exit 2 on it.
func directArgs(pyrun, hook string, extra []string) (string, []string) {
	py := os.Getenv("VEXJOY_GATE_PY")
	if py == "" || !isFile(py, true) || !isFile(hook, false) {
		return "", nil
	}
	args := []string{hook}
	if os.Getenv("VEXJOY_HOOKRUN") != "off" && strings.HasSuffix(hook, ".py") {
		hr := filepath.Join(filepath.Dir(pyrun), "hookrun.py")
		if f, err := os.Open(hr); err == nil {
			f.Close()
			if isFile(hr, false) {
				args = []string{hr, hook}
			}
		}
	}
	return py, append(args, extra...)
}

// isFile reports whether path is a regular file (following links) and,
// when exe is set outside Windows, has an execute bit.
func isFile(path string, exe bool) bool {
	fi, err := os.Stat(path)
	if err != nil || !fi.Mode().IsRegular() {
		return false
	}
	return !exe || runtime.GOOS == "windows" || fi.Mode().Perm()&0o111 != 0
}

// cleanEnv drops the gate's own hand-over variables.
func cleanEnv(env []string) []string {
	out := env[:0:0]
	for _, kv := range env {
		if strings.HasPrefix(kv, "VEXJOY_GATE_PY=") || strings.HasPrefix(kv, "VEXJOY_GATE_INNER=") {
			continue
		}
		out = append(out, kv)
	}
	return out
}

// spawn runs name with args, feeds it body, forwards signals, and returns
// the exit code. started is false when the process never started; body is
// then unread.
func spawn(name string, args, env []string, body io.Reader, stdout, stderr io.Writer, hook string) (code int, started bool) {
	cmd := exec.Command(name, args...)
	cmd.Env = env
	cmd.Stdin = body
	cmd.Stdout = stdout
	cmd.Stderr = stderr
	setChildAttrs(cmd)

	// Pdeathsig (Linux) is tied to the thread that forks the child.
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()

	sigs := make(chan os.Signal, 4)
	signal.Notify(sigs, forwardedSignals...)
	defer signal.Stop(sigs)

	if err := cmd.Start(); err != nil {
		return 1, false
	}
	done := make(chan struct{})
	go func() {
		for {
			select {
			case s := <-sigs:
				_ = cmd.Process.Signal(s)
			case <-done:
				return
			}
		}
	}()
	err := cmd.Wait()
	close(done)
	if cmd.ProcessState == nil {
		fmt.Fprintf(stderr, "[vexgate] python for %s did not run: %v\n", hook, err)
		return 1, true
	}
	if code := exitCode(cmd.ProcessState); code >= 0 {
		return code, true
	}
	return 1, true
}

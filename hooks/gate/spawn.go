package main

import (
	"fmt"
	"io"
	"os"
	"os/exec"
	"os/signal"
	"runtime"
)

// runPython runs `sh <pyrun> <hook> [extra...]` so pyrun.sh picks the
// interpreter exactly as it does without the gate. VEXJOY_GATE_INNER=1 keeps
// pyrun.sh from exec'ing the gate again; pyrun.sh unsets it before python.
// stdout and stderr are the gate's own descriptors, so the bytes pass
// through untouched. It returns the child's exit code.
func runPython(pyrun, hook string, extra []string, body io.Reader, stdout, stderr io.Writer) int {
	sh, err := exec.LookPath("sh")
	if err != nil {
		fmt.Fprintf(stderr, "[vexgate] no sh on PATH to run %s: %v\n", hook, err)
		return 1
	}
	cmd := exec.Command(sh, append([]string{pyrun, hook}, extra...)...)
	cmd.Env = append(os.Environ(), "VEXJOY_GATE_INNER=1")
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
		fmt.Fprintf(stderr, "[vexgate] cannot start python for %s: %v\n", hook, err)
		return 1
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
	err = cmd.Wait()
	close(done)
	if cmd.ProcessState == nil {
		fmt.Fprintf(stderr, "[vexgate] python for %s did not run: %v\n", hook, err)
		return 1
	}
	if code := exitCode(cmd.ProcessState); code >= 0 {
		return code
	}
	return 1
}

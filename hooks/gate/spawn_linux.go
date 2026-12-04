//go:build linux

package main

import (
	"os/exec"
	"syscall"
)

// setChildAttrs makes the kernel send SIGTERM to python if the gate dies
// (Claude Code kills the gate on hook timeout).
func setChildAttrs(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGTERM}
}

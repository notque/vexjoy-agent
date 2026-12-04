//go:build !linux

package main

import "os/exec"

// setChildAttrs has no parent-death signal outside Linux; forwarded signals
// still reach python, but a SIGKILL of the gate leaves it running to its end.
func setChildAttrs(cmd *exec.Cmd) {}

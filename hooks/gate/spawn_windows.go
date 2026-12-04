//go:build windows

package main

import "os"

var forwardedSignals = []os.Signal{os.Interrupt}

func exitCode(ps *os.ProcessState) int { return ps.ExitCode() }

package main

import (
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
)

// pinsJSON maps each gated hook to the SHA-256 of every file its no-op path
// depends on: the hook and the hooks/lib modules it imports, transitively.
// A rule applies only while every file still hashes to its pin, so a hook
// edited after its audit runs in python until the audit is redone and the
// pins regenerated (`go run . -pins ../ > pins.json`).
//
//go:embed pins.json
var pinsJSON []byte

// pinSet is hook name -> path relative to the hooks dir -> hex digest.
type pinSet map[string]map[string]string

func loadPins() (pinSet, error) {
	var p pinSet
	if err := json.Unmarshal(pinsJSON, &p); err != nil {
		return nil, fmt.Errorf("parse embedded pins: %w", err)
	}
	return p, nil
}

// fileDigest hashes a file with CRLF folded to LF, so a Windows checkout
// with autocrlf matches the same pin.
func fileDigest(path string) (string, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	b = bytes.ReplaceAll(b, []byte("\r\n"), []byte("\n"))
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:]), nil
}

// pinsMatch reports whether every pinned file for hook under hooksDir still
// hashes to its pin. A missing pin or any read error is a mismatch.
func pinsMatch(pins pinSet, hooksDir, hook string) string {
	files, ok := pins[hook]
	if !ok || len(files) == 0 {
		return "no pins for hook"
	}
	for rel, want := range files {
		got, err := fileDigest(filepath.Join(hooksDir, filepath.FromSlash(rel)))
		if err != nil {
			return "cannot hash " + rel
		}
		if got != want {
			return rel + " changed since its audit"
		}
	}
	return ""
}

var importRE = regexp.MustCompile(`(?m)^[ \t]*(?:from[ \t]+([A-Za-z_]\w*)[ \t]+import|import[ \t]+([A-Za-z_]\w*))`)

// dependencies returns hook plus every hooks/lib module it imports,
// following imports inside lib transitively.
func dependencies(hooksDir, hook string) ([]string, error) {
	seen := map[string]bool{hook: true}
	queue := []string{hook}
	for len(queue) > 0 {
		rel := queue[0]
		queue = queue[1:]
		src, err := os.ReadFile(filepath.Join(hooksDir, filepath.FromSlash(rel)))
		if err != nil {
			return nil, err
		}
		for _, m := range importRE.FindAllSubmatch(src, -1) {
			mod := string(m[1])
			if mod == "" {
				mod = string(m[2])
			}
			dep := "lib/" + mod + ".py"
			if seen[dep] {
				continue
			}
			if _, err := os.Stat(filepath.Join(hooksDir, "lib", mod+".py")); err != nil {
				continue // stdlib or third-party module
			}
			seen[dep] = true
			queue = append(queue, dep)
		}
	}
	out := make([]string, 0, len(seen))
	for k := range seen {
		out = append(out, k)
	}
	sort.Strings(out)
	return out, nil
}

// computePins builds the pin set for every hook in rules from hooksDir.
func computePins(hooksDir string) (pinSet, error) {
	out := pinSet{}
	for hook := range rules {
		deps, err := dependencies(hooksDir, hook)
		if err != nil {
			return nil, fmt.Errorf("dependencies of %s: %w", hook, err)
		}
		m := map[string]string{}
		for _, d := range deps {
			sum, err := fileDigest(filepath.Join(hooksDir, filepath.FromSlash(d)))
			if err != nil {
				return nil, err
			}
			m[d] = sum
		}
		out[hook] = m
	}
	return out, nil
}

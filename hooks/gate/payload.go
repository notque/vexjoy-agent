package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"os"
	"runtime"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	// maxPayload is the largest stdin the gate judges. Larger input goes to
	// python untouched (the hooks read up to 10 MiB and truncate the rest).
	maxPayload = 1 << 20
	// maxDepth bounds JSON nesting. Python's json and the hooks' recursive
	// helpers can raise RecursionError on deep input; the gate never guesses.
	maxDepth = 64
	// stdinWait matches the hooks' read_stdin(timeout=2).
	stdinWait = 2 * time.Second
)

// stdinResult is what readStdin collected: the buffered bytes and, when the
// read stopped early (cap or timeout), the reader that yields the rest.
type stdinResult struct {
	buf      []byte
	complete bool
	rest     io.Reader
}

// readStdin reads r until EOF, maxPayload+1 bytes, or stdinWait, whichever
// comes first. A partial read keeps the unread stream in rest, so python
// still sees every byte in order.
func readStdin(r io.Reader) stdinResult {
	ch := make(chan chunk, 4)
	go func() {
		for {
			b := make([]byte, 64*1024)
			n, err := r.Read(b)
			if n > 0 || err != nil {
				ch <- chunk{b[:n], err}
			}
			if err != nil {
				close(ch)
				return
			}
		}
	}()
	var buf bytes.Buffer
	timer := time.NewTimer(stdinWait)
	defer timer.Stop()
	for {
		select {
		case c, ok := <-ch:
			if !ok {
				return stdinResult{buf: buf.Bytes(), complete: true}
			}
			buf.Write(c.b)
			if c.err != nil {
				// EOF or a read error: python would see the same truncated stream.
				return stdinResult{buf: buf.Bytes(), complete: errors.Is(c.err, io.EOF)}
			}
			if buf.Len() > maxPayload {
				return stdinResult{buf: buf.Bytes(), rest: &chanReader{ch: ch}}
			}
		case <-timer.C:
			return stdinResult{buf: buf.Bytes(), rest: &chanReader{ch: ch}}
		}
	}
}

// chunk is one read from stdin.
type chunk struct {
	b   []byte
	err error
}

// chanReader drains the chunks the stdin goroutine still produces.
type chanReader struct {
	ch   chan chunk
	cur  []byte
	done bool
}

func (c *chanReader) Read(p []byte) (int, error) {
	for len(c.cur) == 0 {
		if c.done {
			return 0, io.EOF
		}
		v, ok := <-c.ch
		if !ok {
			c.done = true
			return 0, io.EOF
		}
		c.cur = v.b
		if v.err != nil {
			c.done = true
			if len(c.cur) == 0 {
				return 0, io.EOF
			}
		}
	}
	n := copy(p, c.cur)
	c.cur = c.cur[n:]
	return n, nil
}

// payload is the parsed hook event, kept only when every check that the
// rules depend on passed.
type payload struct {
	event map[string]any
}

// parsePayload returns the event, or a reason the input is not one the
// gate may judge.
func parsePayload(raw []byte) (*payload, string) {
	if len(raw) == 0 {
		return nil, "empty stdin"
	}
	if len(raw) > maxPayload {
		return nil, "stdin over size cap"
	}
	if !utf8.Valid(raw) {
		return nil, "stdin is not valid UTF-8"
	}
	if !asciiOnly(raw) && !pythonDecodesUTF8() {
		return nil, "non-ASCII stdin and python may not decode it as UTF-8"
	}
	if depth(raw) > maxDepth {
		return nil, "JSON nesting too deep"
	}
	var v any
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if err := dec.Decode(&v); err != nil {
		return nil, "JSON parse error"
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return nil, "trailing data after JSON"
	}
	ev, ok := v.(map[string]any)
	if !ok {
		return nil, "event is not a JSON object"
	}
	return &payload{event: ev}, ""
}

// depth returns the deepest bracket nesting outside JSON strings.
func depth(raw []byte) int {
	d, maxD := 0, 0
	inStr, esc := false, false
	for _, c := range raw {
		switch {
		case inStr && esc:
			esc = false
		case inStr && c == '\\':
			esc = true
		case inStr && c == '"':
			inStr = false
		case inStr:
		case c == '"':
			inStr = true
		case c == '{' || c == '[':
			d++
			if d > maxD {
				maxD = d
			}
		case c == '}' || c == ']':
			d--
		}
	}
	return maxD
}

func asciiOnly(b []byte) bool {
	for _, c := range b {
		if c >= 0x80 {
			return false
		}
	}
	return true
}

// pythonDecodesUTF8 reports whether python's sys.stdin decodes UTF-8 bytes
// exactly as UTF-8. Windows python reads pipes in the ANSI code page unless
// UTF-8 mode is on; POSIX python follows the locale (C and POSIX are coerced
// to UTF-8 by PEP 538/540).
func pythonDecodesUTF8() bool {
	if enc := os.Getenv("PYTHONIOENCODING"); enc != "" {
		return isUTF8Name(strings.SplitN(enc, ":", 2)[0])
	}
	if os.Getenv("PYTHONUTF8") == "1" {
		return true
	}
	if runtime.GOOS == "windows" {
		return false
	}
	loc := os.Getenv("LC_ALL")
	if loc == "" {
		loc = os.Getenv("LC_CTYPE")
	}
	if loc == "" {
		loc = os.Getenv("LANG")
	}
	if loc == "" || loc == "C" || loc == "POSIX" || strings.HasPrefix(loc, "C.") {
		return true
	}
	if i := strings.IndexByte(loc, '.'); i >= 0 {
		cs := loc[i+1:]
		if j := strings.IndexByte(cs, '@'); j >= 0 {
			cs = cs[:j]
		}
		return isUTF8Name(cs)
	}
	// A locale with no charset (en_US) means an 8-bit legacy set on glibc.
	return runtime.GOOS == "darwin"
}

func isUTF8Name(s string) bool {
	s = strings.ToLower(strings.ReplaceAll(s, "-", ""))
	return s == "utf8"
}

// str returns m[key] when it is a JSON string.
func str(m map[string]any, key string) (string, bool) {
	v, ok := m[key]
	if !ok {
		return "", false
	}
	s, ok := v.(string)
	return s, ok
}

// plain reports whether s holds only printable ASCII, tab, LF, and CR. Every
// rule reads only plain strings, so Python's Unicode-aware regex classes
// (\s, \b, IGNORECASE, str.lower) act on s exactly as their ASCII meaning.
func plain(s string) bool {
	for i := 0; i < len(s); i++ {
		c := s[i]
		if c == '\t' || c == '\n' || c == '\r' {
			continue
		}
		if c < 0x20 || c > 0x7e {
			return false
		}
	}
	return true
}

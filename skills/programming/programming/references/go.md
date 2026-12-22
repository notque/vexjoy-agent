# Go

Each rule fixes a failure measured in generated code that built and passed its tests, or records an API newer than most training data.
"Measured" counts are generated outputs.

The `go` line in `go.mod`, not the installed toolchain, decides what compiles. Check it before using a versioned API.

## New APIs (Go 1.25–1.27)

| Do not write | Write | Since |
|---|---|---|
| `wg.Add(1); go func() { defer wg.Done(); ... }()` | `wg.Go(func() { ... })` | 1.25 |
| `time.Sleep` in goroutine or timeout tests | `synctest.Test(t, func(t *testing.T) { ... })` | 1.25 |
| `x := val; &x` | `new(val)`; `new(30)` is a `*int` | 1.26 |
| `var t *T; errors.As(err, &t)` | `t, ok := errors.AsType[*T](err)` | 1.26 |
| Hand-rolled UUID, or `github.com/google/uuid` in new code | `uuid.New()`, `uuid.NewV7()`, `uuid.Parse(s)` from the standard `uuid` package | 1.27 |
| `strings.LastIndex` plus slicing | `before, after, ok := strings.CutLast(s, sep)`; also `bytes.CutLast` | 1.27 |
| Package-level generic helper that belongs to a type | Generic method: `func (b Box[T]) Map[U any](f func(T) U) Box[U]`. Interfaces cannot declare one, and it cannot satisfy an interface method | 1.27 |
| `Outer{Inner: Inner{X: 1}, Y: 2}` for an embedded field | `Outer{X: 1, Y: 2}` | 1.27 |
| Real sockets in a `synctest` bubble | `httptest.NewTestServer(t, h)`, an in-memory network | 1.27 |
| `time.Sleep(d); synctest.Wait()` | `synctest.Sleep(d)` | 1.27 |
| Manual `url.URL` or `url.Values` copy | `u.Clone()`, `vals.Clone()` | 1.27 |
| `GOEXPERIMENT=goroutineleakprofile` | `pprof.Lookup("goroutineleak")`, `/debug/pprof/goroutineleak` | 1.27 |
| `GOEXPERIMENT=jsonv2` | `encoding/json/v2` and `encoding/json/jsontext` are standard | 1.27 |

- `encoding/json` v1 stays the default choice and runs on the v2 engine in 1.27. Do not mix v1 and v2 in one package.
- `go fix ./...` applies the modernizers from 1.26; `go fix -diff ./...` previews them. It does not rewrite `sort.Slice` with a custom less function. Convert that to `slices.SortFunc` by hand.
- Go 1.27 renamed the `waitgroup` modernizer to `waitgroupgo`, removed `fmtappendf`, and added `atomictypes`, `embedlit`, `slicesbackward`, and `unsafefuncs`.
- Go 1.27 `go test` runs the `stdversion` vet check. The `asynctimerchan` GODEBUG is gone, so `time` channels are always unbuffered.

| Error | Cause and fix |
|---|---|
| `X requires go1.27 or later (module is go1.26)` | The `go` line is too low. Use the older API, or raise the line if the task allows it |
| `generic method requires go1.27 or later (-lang was set to go1.26; check go.mod)` | Same cause. Use a package-level generic function |
| `package uuid is not in std` | The toolchain is older than 1.27 |
| `package synctest is not in std` | Wrong path. Import `testing/synctest`. Measured: 1 of 10 guided outputs broke its build this way |
| `the Go language version (go1.26) used to build golangci-lint is lower than the targeted Go version (1.27)` | Rebuild golangci-lint, or run `go run honnef.co/go/tools/cmd/staticcheck@latest ./...`. Say which one you ran |

## Measured failures

| Rule | Measured |
|---|---|
| Every exported name has a doc comment that starts with the name. One file per package, `package main` included, has a package comment | 10 of 12 unguided outputs had no doc comments; 6 of 14 guided ones still missed the package comment |
| Tests use `t.Context()`, never `context.Background()` | 8 of 12 used `context.Background()` |
| Tests with goroutines, timers, or timeouts use `synctest.Test` | 0 of 12 used it; 6 used `time.Sleep` |
| No function both defers and calls `os.Exit`. `main` calls `os.Exit(run())`, and `run` defers | Every unguided CLI `main` broke this |
| A 405 response carries `Allow`. `http.ServeMux` method patterns send it. If errors must be JSON, add a method-less fallback pattern per path that sets `Allow` | 3 of 4 hand-written 405 handlers omitted it |
| When `srv.Shutdown` times out, call `srv.Close()` too: `errors.Join(err, srv.Close())`. Give `Shutdown` a deadline from `context.WithoutCancel(ctx)` | 4 of 4 skipped `Close` |
| UUIDs come from a library, not formatted `crypto/rand` bytes | 4 of 4 hand-rolled them |

Also check for these:

- Name the package once per error message. Wrapping the sentinel `userrepo: not found` with a `userrepo:` prefix prints the name twice.
- Match a driver's typed error and named constant, not the message or a magic number. For `modernc.org/sqlite`: `e, ok := errors.AsType[*sqlite.Error](err)`, then `e.Code() == sqlite3.SQLITE_CONSTRAINT_UNIQUE`, where `sqlite3` is `modernc.org/sqlite/lib`.
- A type that wraps `http.ResponseWriter` defines `Unwrap() http.ResponseWriter`, or `http.ResponseController` cannot reach `Flush` and deadlines.
- Inside a `synctest` bubble, real file and socket I/O does not count as durably blocked.

## Read the library version in use

Protocol knowledge does not tell you what a library version does. Read its source under `$(go env GOMODCACHE)`.

Across a major version, re-read the whole options file before patching. An option that looks equivalent can mean something else.
Example: tablewriter v0 `SetColWidth(N)` wraps each cell at N. In v1, `WithColumnMax(N)` sets `Config.Widths.Global`, which squeezes the columns: `WithColumnMax(8)` on a three-column table left at most one visible character per column.
Use `WithRowMaxWidth(N)` and `WithHeaderMaxWidth(N)`, which set `ColMaxWidths.Global` for rows and headers.

Layout bugs like this pass the compiler and the tests. Render realistic data in a small program and compare the output before and after.

## Verify

Run each command and fix what it reports. Every one must be clean.

```bash
gofmt -l .
go vet ./...
go fix -diff ./...        # 1.26+
go run honnef.co/go/tools/cmd/staticcheck@latest ./...
go test -race -count=1 ./...
```

- When you test a CLI fix, rebuild first. A stale binary tests the old code.
- For dead code, run `go run golang.org/x/tools/cmd/deadcode@latest -test ./...`. Without `-test` it reports test helpers as dead. In a library it reports exported API as dead, so act only on unexported findings.
- For impact analysis, use gopls `go_symbol_references` or grep. In A/B tests on two repos, a tree-sitter call graph added nothing over them.

## Helper scripts

In `${CLAUDE_SKILL_DIR}/scripts/`. Each supports `--help` and `--json`.

| Script | Does |
|---|---|
| `check-errors.sh [path]` | Finds bare `return err` and errors both logged and returned. `--no-bare-return` drops the noisy check |
| `check-interface-compliance.sh [path]` | Finds exported interfaces with no `var _ I = (*T)(nil)` assertion |
| `gen-table-test.sh Func pkg` | Prints a table-driven test scaffold |
| `bench-compare.sh [pkg]` | Runs benchmarks; `--save` and `--baseline` compare runs with `benchstat` |

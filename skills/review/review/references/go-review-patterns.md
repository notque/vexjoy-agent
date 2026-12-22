# Go review patterns

Check `go.mod` first. These are points a linter misses or a reviewer trained on older Go gets wrong.

## Version-dependent idioms

- 1.22+: loop variables are per iteration, so `i := i` and passing the loop variable to a closure are noise. `ServeMux` sends 405 with `Allow`; flag a hand-written 405 without it.
- 1.24+: tests use `t.Context()`, not `context.Background()`; `slog.DiscardHandler`, not a handler on `io.Discard`.
- 1.25+: `wg.Go(f)`, not `wg.Add(1)` + `go` + `defer wg.Done()`; timing tests use `synctest.Test`, not `time.Sleep`.
- 1.26+: `errors.AsType[*T](err)`, not `errors.As`; `go fix -diff ./...` prints nothing.
- 1.27+: the standard `uuid` package, not hand-rolled UUIDs; `strings.CutLast`, not `LastIndex` slicing.

## Defects to look for

- A batch commit callback that clears the whole buffer (`s.events = nil`) loses items added since the batch was read. Remove only the committed items.
- A Prometheus `CounterVec` with known labels and no `.Add(0)` at startup: the series does not exist until the first event, so rate and absence alerts miss it.
- Metric tests on a plain registry. `prometheus.NewPedanticRegistry()` catches inconsistent collectors.
- An implementation type exported beside the interface it satisfies. Export the constructor only.
- The same test copied for each implementation of an interface. Use one suite over all of them.
- SQL in a dialect behind a generic name, such as `SQLStoreFactory` with SQLite-only syntax. Put the dialect in the name.
- Hand-written `rows.Next()` loops, `sql.Open()` in tests, or deep comparison of simple types where the project already has helpers. Look for the helpers first.
- `*_migration.sql` files nothing loads.

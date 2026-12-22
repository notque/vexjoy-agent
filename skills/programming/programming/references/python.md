# Python

Each rule fixes a failure measured in generated code that passed its tests but failed `ruff`, `mypy --strict`, packaging, or review.
"Measured" counts are generated outputs.

Use only features at or below the `requires-python` floor. For a new project with no stated runtime, use the local `python3 --version`.
Keep ruff `target-version` and mypy `python_version` equal to the floor.

## Measured failures

| Rule | Measured |
|---|---|
| `build-backend` is exactly `hatchling.build` or `setuptools.build_meta` | 10 of 14 named a backend that does not exist, so `pip install .` failed |
| Every public module, class, function, and method has a docstring, including `__enter__`, `__exit__`, and route handlers | 14 of 14 unguided and 12 of 14 guided outputs missed some |
| Code passes `mypy --strict`: no bare generics, `Any` from `json` and headers narrowed with `isinstance` before return, special methods annotated | 7 of 14 failed |
| No `List`, `Optional`, `Sequence`, or `Callable` from `typing` | 6 of 14 imported them |
| Code is formatted as `ruff format` would: a call that fits in `line-length` stays on one line; a longer one goes one item per line with a trailing comma | 6 of 14 failed the format check, all on line wrapping |
| `raise ... from err` inside `except` (`B904`) | 6 hits |
| Parsed `Decimal` values are checked with `is_finite()`, because `Decimal("NaN")` parses | 4 of 4 money parsers accepted `NaN` |
| Whole-number decimals are `Decimal(100)`, not `Decimal("100")` (`FURB157`), in tests too. Fractions stay strings | 8 hits in one test file |
| Task groups use `asyncio.TaskGroup` and `asyncio.timeout`, not `gather` with hand-written cancel loops and `wait_for` | 2 of 2 used the old form |
| A variable-length SQL `IN` list is one JSON array: `id IN (SELECT value FROM json_each(?))` with `json.dumps(ids)`, never an f-string of `?` marks | 1 of 2 built it with an f-string |
| Pydantic models hold the validation (`StringConstraints(strip_whitespace=True, min_length=1)`); handlers do not repeat it | Guided outputs re-checked lengths by hand |

## Rules from incidents

| Rule | What happened |
|---|---|
| Catch `FileNotFoundError` for an expected missing file; report every other `OSError` | `except OSError: pass` hid two critical failures |
| Validate each field from stdin JSON or the environment before it reaches a path | A subreddit name in stdin JSON allowed path traversal |
| Put every signal you compute for a model into the prompt, and define each category it can return | A computed offender count never reached the prompt |
| Response models use `extra="ignore"` | `extra="allow"` returned internal fields to clients |
| In Peewee queries write `User.active == True` and suppress `E712` there | The ruff fix breaks the generated SQL |

## Tests

Test files meet the same `ruff` and `mypy` bar as package code. Measured: after one round of fixes, every remaining lint failure was in `tests/`.

- Write the test functions first, then the imports they use. Unused imports were the most common leftover.
- Do not import inside a test function. A local `from x import Name` makes `Name` local to the whole function, so an earlier use raises `UnboundLocalError`.
- Give `pytest.raises` the exact exception and a `match=` (`B017`, `PT011`). Write `@pytest.fixture` without parentheses (`PT001`).
- Keep the result of every `asyncio.create_task` (`RUF006`).
- Work out expected values from the code, not from its name. Measured: a test expected `None` for a JSON `null` body that the client rejects.

## Files returned as text

With no shell, every line in a file block is code, comments, or data. Do not narrate checks you could not run.
Measured: 19 of 28 guided outputs ended a `.py` file with a sentence about running checks, which is a syntax error.

## Verify

Run from the project root with the project's config. Pass ruff only the files you changed, so it does not rewrite others.

```bash
ruff check --fix <changed files> && ruff format <changed files>
mypy --strict <package>
python -m pytest -q
python -m pip wheel --no-deps -w /tmp/wheel-check .   # proves the build backend exists
```

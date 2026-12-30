#!/usr/bin/env python3
"""Plant small bugs in the Python lines a change touches. Tests must catch every one, or the change is refused.

    python3 scripts/planted-bugs.py --base origin/main            # the commits and edits since origin/main
    python3 scripts/planted-bugs.py --base origin/main --list     # what would be checked, no test runs

A changed file fails when a planted bug survives, when no test covers it, or when its tests do not pass unchanged.
Bugs go into throwaway copies of the repo. A line whose bug changes nothing a user could see may end with
``# planted-bug: ok - <reason>``, or follow a comment line that holds only that. Such a comment above a ``def`` covers the function. Each such line is printed, so a reviewer sees it.

Exit codes: 0 every planted bug was caught or no code changed, 1 refused, 2 wrong use.
"""

from __future__ import annotations

import argparse
import ast
import json
import queue
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from mutation_check import engine, mutate
from mutation_check.scope import TEST_OVERRIDES

EXEMPT = re.compile(r"#\s*planted-bug:\s*ok\s*-\s*\w")
NUMBER = re.compile(r"`-?\d+` -> `-?\d+`")
FLAG = re.compile(r"`(True|False)` -> `(True|False)`")
_HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")
TEST_DIRS = ("scripts/tests", "hooks/tests", "tests")


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", check=False
    )
    if proc.returncode:
        raise SystemExit(f"planted-bugs: git {args[0]} failed: {proc.stderr.strip()}")
    return proc.stdout


def is_code(path: str) -> bool:
    """Python that ships: not a test, a fixture, or a conftest."""
    parts = Path(path).parts
    name = parts[-1]
    return path.endswith(".py") and "tests" not in parts and not name.startswith("test_") and name != "conftest.py"


def changed_lines(repo: Path, base: str) -> dict[str, set[int]]:
    """Code file to the line numbers that *base* does not have, uncommitted edits and new files included."""
    fork = _git(repo, "merge-base", base, "HEAD").strip()
    out: dict[str, set[int]] = {}
    current = ""
    # The user's own diff settings must not hide a file: fix the prefixes, and print names as they are.
    plain = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/")
    for line in _git(repo, "-c", "core.quotePath=false", "diff", "-U0", *plain, fork).splitlines():
        if line.startswith("+++ "):
            name = line[4:].rstrip("\t")  # git ends a name that has a space with a tab
            if name.startswith('"'):
                raise SystemExit(f"planted-bugs: cannot read the file name {name}: rename it")
            current = name[2:] if name.startswith("b/") else ""
        elif (hunk := _HUNK.match(line)) and current and is_code(current):
            first, count = int(hunk[1]), int(hunk[2] or 1)
            out.setdefault(current, set()).update(range(first, first + count))
    for path in filter(None, _git(repo, "ls-files", "-o", "--exclude-standard", "-z").split("\0")):
        if is_code(path):
            # planted-bug: ok - there is no line 0
            out[path] = set(range(1, len((repo / path).read_text(encoding="utf-8").splitlines()) + 1))
    return {path: lines for path, lines in sorted(out.items()) if lines}


def tests_for(repo: Path, path: str) -> list[str]:
    """Test files named after *path*, or the ones that name it in their text."""
    name = Path(path).name
    if path.startswith("hooks/") and name in TEST_OVERRIDES:
        return [f"hooks/tests/{t}" for t in TEST_OVERRIDES[name] if (repo / "hooks/tests" / t).is_file()]
    stem = Path(path).stem.replace("-", "_")
    files = [p for folder in TEST_DIRS for p in sorted((repo / folder).glob("test_*.py"))]
    named = [p for p in files if re.fullmatch(rf"test_{re.escape(stem)}(_\w+)?", p.stem)]
    if not named:
        word = re.compile(rf"(?<![\w-]){re.escape(Path(path).stem)}(?![\w-])")
        named = [p for p in files if word.search(p.read_text(encoding="utf-8"))]
    return [p.relative_to(repo).as_posix() for p in named]


def tuning(source: str) -> tuple[set[int], set[int]]:
    """Lines whose only numbers, and lines whose only booleans, choose no result a test could be asked for.

    A number is one when it is a slice bound of 10 or more (how much text is shown) or a default or time limit.
    So is one in a constant named ``*_SECONDS`` or a parameter default named ``timeout``.
    A boolean is one when argparse or a cleanup call takes it as an option, or when it only decodes output.
    """
    numbers: dict[int, list[bool]] = {}
    flags: dict[int, list[bool]] = {}
    tree = ast.parse(source)
    nodes = list(ast.walk(tree))
    bounds = {id(n) for s in nodes if isinstance(s, ast.Slice) for n in ast.walk(s)}
    options = {id(k.value): k.arg for k in nodes if isinstance(k, ast.keyword)}
    for node in nodes:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id.endswith("_SECONDS"):
                options[id(node.value)] = "timeout"
        elif isinstance(node, ast.arguments) and node.defaults:
            named = zip(node.args[-len(node.defaults) :], node.defaults, strict=True)
            options |= {id(value): "timeout" for arg, value in named if arg.arg == "timeout"}
    for node in nodes:
        if not isinstance(node, ast.Constant):
            continue
        if type(node.value) is int:
            quiet = id(node) in bounds or options.get(id(node)) in {"default", "timeout"}
            numbers.setdefault(node.lineno, []).append(quiet and node.value >= 4)
        elif type(node.value) is bool:
            flags.setdefault(node.lineno, []).append(
                options.get(id(node)) in {"required", "ignore_errors", "flush", "exist_ok", "parents", "text"}
            )
    return {n for n, quiet in numbers.items() if all(quiet)}, {n for n, quiet in flags.items() if all(quiet)}


def plan(repo: Path, path: str, lines: set[int], cap: int, seed: int) -> tuple[list[mutate.Mutant], list[int]]:
    """The bugs to plant on the changed lines, and the exempt lines."""
    source = (repo / path).read_text(encoding="utf-8")
    text = source.splitlines()
    marked = {n for n, line in enumerate(text, 1) if EXEMPT.search(line)}
    marked |= {n + 1 for n in marked if text[n - 1].lstrip().startswith("#")}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.lineno in marked:
            marked |= set(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    exempt = sorted(marked & lines)
    every = mutate.generate(source, path, cap=sys.maxsize, seed=seed).mutants
    numbers, flags = tuning(source)
    exits = {
        n.lineno
        for f in ast.walk(ast.parse(source))
        if isinstance(f, ast.FunctionDef) and (f.name == "main" or f.name.startswith("cmd_"))
        for n in ast.walk(f)
        if isinstance(n, ast.Return) and text[n.lineno - 1].strip() == "return 0"
    }  # sys.exit treats None as 0.
    mine = [m for m in every if m.line in lines and m.line not in exempt]
    mine = [m for m in mine if not (m.line in numbers and NUMBER.fullmatch(m.description))]
    mine = [m for m in mine if not (m.line in flags and FLAG.fullmatch(m.description))]
    mine = [m for m in mine if not (m.line in exits and "`None`" in m.description)]
    if len(mine) > cap:
        # Spread the sample over the file. Order by a hash so that a new line does not reshuffle the rest.
        mine = sorted(mine, key=lambda m: mutate.seed_for(m.diff, seed))[:cap]
    return sorted(mine, key=lambda m: m.line), exempt


def check(boxes: queue.Queue[engine.Sandbox], path: str, tests: list[str], bugs: list[mutate.Mutant]) -> list[str]:
    """Run the tests against each planted bug and return the problems."""
    size = boxes.qsize()

    def with_box(fn):
        box = boxes.get()
        try:
            return fn(box)
        finally:
            boxes.put(box)

    base = with_box(lambda box: box.pytest(tests, timeout=600))
    if base.returncode or not base.passed:
        return [f"{path}: its tests do not pass without a planted bug (exit {base.returncode}, {base.passed} passed)"]
    limit = min(600.0, max(30.0, base.seconds * 6 + 20))  # planted-bug: ok - a time limit with room to spare

    def one(bug: mutate.Mutant) -> tuple[mutate.Mutant, str]:
        def run(box: engine.Sandbox) -> str:
            return engine.run_mutant(box, path, bug.source, box.read(path), tests, [], limit)[0]

        return bug, with_box(run)

    with ThreadPoolExecutor(size) as pool:
        results = list(pool.map(one, bugs))
    return [
        f"{path}:{bug.line}: tests miss this bug: {bug.description}\n{bug.diff}" for bug, s in results if s != "killed"
    ]


def shard(text: str) -> tuple[int, int]:
    """`2/4` is the second of four machines that share the bugs."""
    match = re.fullmatch(r"(\d+)/(\d+)", text)
    if not match or not 1 <= int(match[1]) <= int(match[2]):
        raise argparse.ArgumentTypeError(f"{text!r} is not K/N with K from 1 to N")
    return int(match[1]), int(match[2])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True, help="compare with this commit or branch")
    parser.add_argument("--repo", type=Path, default=HERE.parent)
    parser.add_argument("--path", action="append", help="check only this file (repeatable)")
    parser.add_argument("--cap", type=int, default=40, help="most bugs planted per file (default 40)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--shard", type=shard, default=(1, 1), metavar="K/N", help="plant only every Nth bug")
    parser.add_argument("--seed", type=int, default=0)  # planted-bug: ok - any number will do
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    changed = changed_lines(repo, args.base)
    if args.path:
        changed = {p: n for p, n in changed.items() if p in args.path}
    problems: list[str] = []
    planted = seen = 0
    part, parts = args.shard
    jobs = []
    for path, lines in changed.items():
        bugs, exempt = plan(repo, path, lines, args.cap, args.seed)
        for number in exempt:
            print(f"exempt {path}:{number}", file=sys.stderr)
        tests = tests_for(repo, path) if bugs else []
        if args.list:
            print(f"{path}: {len(bugs)} bugs, tests: {' '.join(tests) or 'NONE'}")
        if bugs and not tests:
            problems.append(f"{path}: {len(lines)} changed lines and no test covers this file")
        elif bugs:
            # Count over all files, so that many files with one bug each are also shared out.
            mine = [bug for number, bug in enumerate(bugs, seen) if number % parts == part - 1]
            seen += len(bugs)
            planted += len(mine)
            if mine:
                jobs.append((path, tests, mine))
    if jobs and not args.list:
        root = engine.make_root("planted-bugs-")
        try:
            boxes: queue.Queue[engine.Sandbox] = queue.Queue()
            for index in range(max(1, args.workers)):
                boxes.put(engine.Sandbox(repo, root, index))
            for path, tests, bugs in jobs:
                found = check(boxes, path, tests, bugs)
                print(f"{path}: {len(bugs)} bugs planted, {len(found)} problems", file=sys.stderr, flush=True)
                problems += found
        finally:
            shutil.rmtree(root, ignore_errors=True)
    share = f" (part {part} of {parts})" if parts > 1 else ""
    if args.json:
        print(
            json.dumps({"files": len(changed), "planted": planted, "problems": problems}, indent=1)
        )  # planted-bug: ok - layout only
    else:
        print("\n".join(problems))
        print(f"planted-bugs: {len(changed)} files, {planted} bugs planted, {len(problems)} problems{share}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

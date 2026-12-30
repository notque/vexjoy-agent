"""The Model choice policy has one full copy: `skills/meta/do/references/model-selection.md`.

The `/do` router, loaded every turn, carries a compact copy (task table, medium-effort
rule, escalation order) and a pointer. `model-task-fit.md` and
`docs/REFERENCE.md` point at the canonical file instead of restating it.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CANONICAL = "skills/meta/do/references/model-selection.md"
ROUTER = "skills/meta/do/SKILL.md"
POINTER_FILES = ("skills/meta/d/references/model-task-fit.md", "docs/REFERENCE.md")
START = "Set `model` from the task type, not `inherit`."
LADDER = "opus/low → opus/medium → opus/high, then stop and report"
# The medium-effort rule, stated the same way in every policy file.
MEDIUM_RULE = "Opus runs at medium effort by default; use high only as an escalation step."
POLICY_FILES = (CANONICAL, ROUTER, "skills/meta/d/references/model-task-fit.md", "scripts/build-dispatch.py")
MODEL_CELLS = ("| opus / low", "| opus / medium, then high", "| that model, with")


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def _task_rows(text: str) -> list[str]:
    """The four `| task | model / effort |` rows of a Model choice table."""
    return [line for line in text.splitlines() if line.startswith("| ") and any(cell in line for cell in MODEL_CELLS)]


def test_canonical_file_states_the_full_block() -> None:
    text = _read(CANONICAL)
    assert text.count(START) == 1, "canonical Model choice block start missing or repeated"
    for required in (
        "low-risk = opus/low",
        "standard = opus/medium",
        "high-risk = opus/medium",
        MEDIUM_RULE,
        "opus/high is no tier's default",
        "max-power = opus/high",
        LADDER,
        "All Claude work runs on Opus 5.6",
        "manual_model_override=true",
    ):
        assert required in text, f"canonical Model choice block lost {required!r}"
    assert len(_task_rows(text)) == 4


def test_router_keeps_compact_table_rule_and_pointer() -> None:
    router = _read(ROUTER)
    assert router.count(START) == 1
    rows = [
        [line.replace('"manual_model_override":true', "manual_model_override=true") for line in _task_rows(t)]
        for t in (router, _read(CANONICAL))
    ]
    assert rows[0] == rows[1], "router task rows drifted from the canonical file"
    assert MEDIUM_RULE in router
    assert LADDER in router
    assert "`references/model-selection.md`" in router, "the installed layout resolves only the skill-relative path"
    assert "Tiers (`model_policy`)" not in router, "router restates the full tier block; keep it in the canonical file"


def test_other_files_point_at_the_canonical_file() -> None:
    for path in POINTER_FILES:
        text = _read(path)
        assert "model-selection.md" in text, f"{path} does not point at the canonical Model choice file"
        assert START not in text, f"{path} restates the Model choice block"
        assert not _task_rows(text), f"{path} restates the task table"


def test_every_opus_row_starts_at_medium() -> None:
    """No task row starts Opus at high, the high-risk row included."""
    for path in (ROUTER, CANONICAL):
        text = (REPO_ROOT / path).read_text(encoding="utf-8")
        rows = [line for line in text.splitlines() if line.lower().startswith("| high-risk")]
        assert rows, f"{path}: high-risk row missing"
        current = [row.split("|")[2].strip() for row in rows if row.split("|")[2].strip().startswith("opus /")]
        assert current, f"{path}: no current high-risk row"
        for cell in current:
            assert cell.startswith("opus / medium"), f"{path}: high-risk starts at {cell!r}"


def test_every_policy_file_states_the_medium_rule() -> None:
    for path in POLICY_FILES:
        text = " ".join((REPO_ROOT / path).read_text(encoding="utf-8").replace("#", " ").split())
        assert MEDIUM_RULE in text, f"{path} states the policy without the medium-effort rule"


def test_no_policy_file_names_opus_high_as_a_tier() -> None:
    for path in (CANONICAL, ROUTER, *POINTER_FILES):
        text = (REPO_ROOT / path).read_text(encoding="utf-8")
        assert "high-risk = opus/high" not in text, path
        assert "| high-risk | `opus` / `high`" not in text, path
        assert "| high-risk | opus / high |" not in text, path


def test_wave_references_send_no_review_agent_to_sonnet() -> None:
    """The prose path of the comprehensive review follows the same model rule as its script."""
    waves = REPO_ROOT / "skills/process/workflow/references/comprehensive-review/references"
    files = sorted(waves.glob("wave-*.md"))
    assert len(files) >= 4
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "model: sonnet" not in text, path.name
        assert "run on Sonnet" not in text, path.name

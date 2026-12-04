"""The Model choice policy has one full copy: `skills/meta/do/references/model-selection.md`.

The `/do` router, loaded every turn, carries a compact copy (task table, owner
quote, escalation order) and a pointer. `/d`, `model-task-fit.md`, and
`docs/REFERENCE.md` point at the canonical file instead of restating it.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CANONICAL = "skills/meta/do/references/model-selection.md"
ROUTER = "skills/meta/do/SKILL.md"
POINTER_FILES = ("skills/meta/d/SKILL.md", "skills/meta/d/references/model-task-fit.md", "docs/REFERENCE.md")
START = "Set `model` from the task type, not `inherit`."
LADDER = "haiku → opus/medium → opus/high → fable/medium → fable/high"
# Owner, verbatim, 2026-11-09. The canonical file and the router quote it with the date.
OWNER_MEDIUM_ORDER = '2026-11-09: "Also I prefer opus 5.5 medium over high"'
POLICY_FILES = (CANONICAL, ROUTER, "skills/meta/d/references/model-task-fit.md", "scripts/build-dispatch.py")
MODEL_CELLS = ("| haiku", "| opus / medium, then high", "| fable / medium, then high")


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def _task_rows(text: str) -> list[str]:
    """The four `| task | model / effort |` rows of a Model choice table."""
    return [line for line in text.splitlines() if line.startswith("| ") and line.rstrip(" |").endswith(MODEL_CELLS)]


def test_canonical_file_states_the_full_block() -> None:
    text = _read(CANONICAL)
    assert text.count(START) == 1, "canonical Model choice block start missing or repeated"
    for required in (
        "low-risk = haiku/low",
        "standard = opus/medium",
        "high-risk = opus/medium",
        OWNER_MEDIUM_ORDER,
        "opus/high is no tier's default",
        "max-power = fable/high",
        LADDER,
        "Sonnet is no row's default.",
        "manual_model_override=true",
    ):
        assert required in text, f"canonical Model choice block lost {required!r}"
    assert len(_task_rows(text)) == 4


def test_router_keeps_compact_table_quote_and_pointer() -> None:
    router = _read(ROUTER)
    assert router.count(START) == 1
    assert _task_rows(router) == _task_rows(_read(CANONICAL)), "router task rows drifted from the canonical file"
    assert OWNER_MEDIUM_ORDER in router
    assert LADDER in router
    assert CANONICAL in router
    assert "Tiers (`model_policy`)" not in router, "router restates the full tier block; keep it in the canonical file"


def test_other_files_point_at_the_canonical_file() -> None:
    for path in POINTER_FILES:
        text = _read(path)
        assert "model-selection.md" in text, f"{path} does not point at the canonical Model choice file"
        assert START not in text, f"{path} restates the Model choice block"
        assert not _task_rows(text), f"{path} restates the task table"


def test_every_opus_row_starts_at_medium() -> None:
    """Owner 2026-11-09: no task row starts Opus at high, the high-risk row included."""
    for path in (ROUTER, CANONICAL):
        text = (REPO_ROOT / path).read_text(encoding="utf-8")
        rows = [line for line in text.splitlines() if line.lower().startswith("| high-risk")]
        assert rows, f"{path}: high-risk row missing"
        current = [row.split("|")[2].strip() for row in rows if row.split("|")[2].strip().startswith("opus /")]
        assert current, f"{path}: no current high-risk row"
        for cell in current:
            assert cell.startswith("opus / medium"), f"{path}: high-risk starts at {cell!r}"


def test_every_policy_file_quotes_the_owner_order_with_its_date() -> None:
    for path in POLICY_FILES:
        text = " ".join((REPO_ROOT / path).read_text(encoding="utf-8").replace("#", " ").split())
        assert OWNER_MEDIUM_ORDER in text, f"{path} states the policy without the owner's 2026-11-09 words"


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

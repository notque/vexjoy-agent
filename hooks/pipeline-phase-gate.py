#!/usr/bin/env python3
# hook-version: 1.1.0
"""
PreToolUse:Write,Edit Hook: Pipeline Phase Gate

Blocks phase-advancing writes when the current phase's required artifact is
absent. Converts LLM-instruction gates into enforced exit-code gates without
per-pipeline scripting.

Exit codes:
  0 — allow (artifact exists, path not gated, or no active pipeline detected)
  1 — the hook crashed under the Codex or Antigravity adapter (VEXJOY_HOOK_RUNTIME), so
      --failure-policy applies; run directly, a crash exits 0
  2 — block (phase artifact missing; hard gate)

Detection strategy:
  A phase-gate registry maps (pipeline_id, phase_number) -> expected artifact
  filename. The hook resolves the pipeline from the target file path and the
  current phase from the environment or a sentinel file, then checks artifact
  existence before allowing the write.

Registry pattern (extend to new pipelines without modifying core logic):
  PHASE_GATE_REGISTRY = {
      "do-perspectives": {
          # Phase 3 (SYNTHESIZE) requires Phase 2 artifact
          3: "perspectives-analysis.md",
          # Phase 4 (APPLY) requires Phase 3 artifact
          4: "synthesis.md",
      },
  }

Phase detection:
  The hook infers the current phase from a sentinel file
  `.pipeline-phase` written by the skill when it advances. If the sentinel
  is absent, the hook falls back to env var PIPELINE_CURRENT_PHASE.
  If neither exists, the hook allows through (no active phase tracking).

Environment overrides:
  PIPELINE_PHASE_GATE_BYPASS=1   — bypass entirely (for skill own writes; session env or grant)
  PIPELINE_CURRENT_PHASE=N       — override detected phase (integer)
  CLAUDE_HOOKS_DEBUG=1           — verbose stderr output

Triggering file paths (gate applies when write target is in one of these):
  do-perspectives writes happen in the cwd (any .md at repo root/cwd).
  The hook gates based on the file_path matching the artifact name for the
  NEXT phase, not the current phase. That is: if Phase 3 is about to write
  synthesis.md and perspectives-analysis.md doesn't exist yet, Phase 2 was
  never completed.

  Concretely: if the tool is trying to write "synthesis.md" and
  "perspectives-analysis.md" is absent in the same directory, block.

  That check runs only while a pipeline is active, because other work also
  writes files named synthesis.md. Active means: .pipeline-phase in the cwd or
  the target directory, PIPELINE_CURRENT_PHASE set, or content that carries the
  do-perspectives Phase 3 headings (that skill writes no sentinel).
"""

import sys  # vexjoy-pyguard

if sys.version_info < (3, 10):  # vexjoy-pyguard gate
    import os

    if not os.environ.get("VEXJOY_PYGUARD_REEXEC"):
        os.environ["VEXJOY_PYGUARD_REEXEC"] = "1"
        for _d in [*os.environ.get("PATH", "").split(os.pathsep), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]:
            for _v in ("14", "13", "12", "11", "10"):
                _p = os.path.join(_d, "python3." + _v)
                if _d and "/shims" not in _d and os.access(_p, os.X_OK):
                    os.execv(_p, [_p, *sys.argv])
    sys.stderr.write(
        "[vexjoy] hook %s needs Python 3.10+, got %s (%s); run ./install.sh in vexjoy-agent from a terminal"
        " outside Claude Code (gated tool calls stay blocked until then)\n"
        % (__file__.rsplit("/", 1)[-1], sys.version.split()[0], sys.executable)
    )
    sys.exit(2)

import json
import os
import re
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from bypass import bypass_hint, bypass_source
from hook_utils import hook_error, record_governance
from stdin_timeout import read_stdin

_BYPASS_ENV = "PIPELINE_PHASE_GATE_BYPASS"

# Registry: maps pipeline_id -> { artifact_being_written -> prerequisite_artifact }
# "artifact_being_written" is the basename of the file the LLM is about to create.
# "prerequisite_artifact" must already exist in the same directory.
#
# Extend this dict to add gates for new pipelines. Core logic never changes.
PREREQUISITE_REGISTRY: dict[str, dict[str, str]] = {
    "do-perspectives": {
        # Writing synthesis.md (Phase 3 output) requires perspectives-analysis.md (Phase 2 output)
        "synthesis.md": "perspectives-analysis.md",
        # Writing into the target agent/skill (Phase 4) requires synthesis.md (Phase 3 output)
        # Phase 4 writes to the actual target, not a known filename — handled separately via
        # the phase-sentinel approach below. This entry covers the synthesis -> apply gate.
    },
}

# Headings from each pipeline's output template, for pipelines that write no sentinel.
# Keep in sync with Phase 3 of skills/process/workflow/references/do-perspectives.md.
CONTENT_SIGNATURES: dict[str, re.Pattern[str]] = {
    "do-perspectives": re.compile(
        r"^#+\s*(?:Synthesized Recommendations\b|(?:Must|Should|Nice-to)-Have\s*\(Priority \d\))",
        re.IGNORECASE | re.MULTILINE,
    ),
}

# Phase-sentinel-based registry: maps pipeline_id -> { phase_number -> required_artifact }
# Used when a .pipeline-phase sentinel file exists in the cwd.
# Extend this dict to gate new multi-phase skills — core logic never changes.
PHASE_SENTINEL_REGISTRY: dict[str, dict[int, str]] = {
    "do-perspectives": {
        3: "perspectives-analysis.md",  # Phase 3 (SYNTHESIZE) requires Phase 2 artifact
        4: "synthesis.md",  # Phase 4 (APPLY) requires Phase 3 artifact
    },
    # quality-loop (14 phases per quality-loop.md)
    "quality-loop": {
        2: "task_plan.md",  # Phase 2 (IMPLEMENT) requires Phase 1 (PLAN) artifact
        3: "quality-loop-state.md",  # Phase 3 (TEST) requires Phase 2 (IMPLEMENT) state artifact
        4: "quality-loop-state.md",  # Phase 4 (REVIEW) requires IMPLEMENT state (tests run in-memory)
        7: "quality-loop-state.md",  # Phase 7 (FIX) requires implementation state for agent selection
        9: "quality-loop-state.md",  # Phase 9 (PR) requires implementation state for PR body
    },
    # feature-lifecycle (6 phases: DESIGN=1, PLAN=2, IMPLEMENT=3, VALIDATE=4, RELEASE=5, RECORD=6)
    "feature-lifecycle": {
        2: ".feature/",  # Phase 2 (PLAN) requires Phase 1 (DESIGN) — .feature/ dir with design doc
        3: ".feature/",  # Phase 3 (IMPLEMENT) requires Phase 2 (PLAN) — plan artifact in .feature/
        4: ".feature/",  # Phase 4 (VALIDATE) requires Phase 3 (IMPLEMENT) — code committed
        5: ".feature/",  # Phase 5 (RELEASE) requires Phase 4 (VALIDATE) — validation report
    },
    # pr-workflow (commit -> push -> PR)
    "pr-workflow": {
        # Phase 2 (push) requires local commits ahead of remote — checked via git, not file artifact
        # Phase 3 (PR creation) requires committed changes on branch — checked via git, not file artifact
        # These are git-state gates, not file-artifact gates. Handled by _check_git_prerequisite.
    },
    # writing voice pipeline (13 phases: LOAD, GROUND, STATS-CHECKPOINT, GENERATE, HOOK-GATE,
    #   VALIDATE, REFINE, VARIETY-GATE, JOY-CHECK, ANTI-AI, CLOSE-GATE, OUTPUT, CLEANUP)
    "writing": {
        4: ".voice-grounding.md",  # Phase 4 (GENERATE) requires Phase 2 (GROUND) artifact
        6: ".voice-stats-baseline.md",  # Phase 6 (VALIDATE) requires Phase 3 (STATS-CHECKPOINT)
        10: ".voice-validation-report.md",  # Phase 10 (ANTI-AI) requires Phase 6 (VALIDATE) report
    },
}

# Artifact basenames that are themselves phase outputs — used to detect which
# pipeline is active when no sentinel file exists.
ARTIFACT_TO_PIPELINE: dict[str, str] = {
    "perspectives-analysis.md": "do-perspectives",
    "synthesis.md": "do-perspectives",
    "task_plan.md": "quality-loop",
    "quality-loop-state.md": "quality-loop",
}


def _debug(msg: str) -> None:
    if os.environ.get("CLAUDE_HOOKS_DEBUG"):
        print(f"[pipeline-phase-gate] {msg}", file=sys.stderr)


def _exit_blocked() -> None:
    """Name the no-restart override, then exit 2 (block)."""
    print(f"[pipeline-phase-gate] {bypass_hint(_BYPASS_ENV, bash=False)}", file=sys.stderr)
    sys.exit(2)


def _block(reason: str, expected_path: str, event: dict, sub_rule: str) -> None:
    """Print block output to stderr, record governance event, and exit 2."""
    record_governance(
        "policy_violation",
        hook_name="pipeline-phase-gate",
        tool_name="Write",
        hook_phase="pre",
        severity="medium",
        blocked=True,
        event=event,
        sub_rule=sub_rule,
    )
    print(f"[pipeline-phase-gate] BLOCKED: {reason}", file=sys.stderr)
    print(f"[pipeline-phase-gate] Expected artifact: {expected_path}", file=sys.stderr)
    _exit_blocked()


def _read_phase_sentinel(cwd: Path) -> tuple[str | None, int | None]:
    """Read .pipeline-phase sentinel file.

    Supports two formats:
      - Plain integer: "3" (legacy, pipeline inferred from context)
      - JSON: {"pipeline": "quality-loop", "phase": 3}

    Returns:
        (pipeline_id_or_None, phase_int_or_None)
    """
    sentinel = cwd / ".pipeline-phase"
    if not sentinel.is_file():
        return None, None
    try:
        text = sentinel.read_text(encoding="utf-8").strip()
        if not text:
            return None, None
        # Try JSON first
        if text.startswith("{"):
            data = json.loads(text)
            pipeline = data.get("pipeline")
            phase = data.get("phase")
            if isinstance(phase, int):
                return pipeline, phase
            return pipeline, None
        # Fall back to plain integer (legacy)
        return None, int(text)
    except (ValueError, OSError, json.JSONDecodeError):
        return None, None


def _artifact_exists(path: Path) -> bool:
    """Check if a required artifact exists (file or directory)."""
    return path.is_file() or path.is_dir()


def _active_signal(pipeline_id: str, cwd: Path, target_dir: Path, tool_input: dict) -> str | None:
    """Name what shows the pipeline is running, or None when nothing does."""
    if os.environ.get("PIPELINE_CURRENT_PHASE"):
        return "env-phase"
    if any((directory / ".pipeline-phase").is_file() for directory in (cwd, target_dir)):
        return "sentinel"
    signature = CONTENT_SIGNATURES.get(pipeline_id)
    content = tool_input.get("content") or tool_input.get("new_string")
    if signature and isinstance(content, str) and signature.search(content):
        return "content-headings"
    return None


def _detect_pipeline_from_path(file_path: str) -> str | None:
    """Infer pipeline id from the target file basename."""
    basename = Path(file_path).name
    return ARTIFACT_TO_PIPELINE.get(basename)


def main() -> None:
    if os.environ.get(_BYPASS_ENV) == "1":
        _debug("Bypassed via PIPELINE_PHASE_GATE_BYPASS=1")
        sys.exit(0)

    raw = read_stdin(timeout=2)
    if not raw:
        _debug("Empty stdin — allowing through")
        sys.exit(0)

    try:
        event = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        _debug("Could not parse stdin JSON — allowing through")
        sys.exit(0)

    tool_input = event.get("tool_input", {})
    file_path = tool_input.get("file_path", "")
    if not file_path:
        _debug("No file_path in tool_input — allowing through")
        sys.exit(0)

    # Session grant (env exits above; no Bash command to carry an inline prefix).
    via = bypass_source(_BYPASS_ENV, session_id=event.get("session_id"))
    if via:
        _debug(f"Bypassed via PIPELINE_PHASE_GATE_BYPASS=1 ({via})")
        record_governance(
            "hook_bypass",
            hook_name="pipeline-phase-gate",
            tool_name=str(event.get("tool_name") or "Write"),
            hook_phase="pre",
            severity="medium",
            blocked=False,
            event=event,
            sub_rule=via,
        )
        sys.exit(0)

    target_basename = Path(file_path).name
    cwd_str = event.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR", ".")
    cwd = Path(cwd_str).resolve()
    target_dir = Path(file_path).parent
    # If file_path is relative, resolve against cwd
    if not Path(file_path).is_absolute():
        target_dir = (cwd / target_dir).resolve()
    else:
        target_dir = target_dir.resolve()

    _debug(f"target={file_path} basename={target_basename} dir={target_dir}")

    # --- Strategy 1: Prerequisite-by-artifact-name ---
    # If the LLM is writing a known phase-N output artifact, check that the
    # phase-(N-1) artifact already exists in the same directory. Only while that
    # pipeline is active: the artifact names are common in unrelated work.
    for pipeline_id, prereq_map in PREREQUISITE_REGISTRY.items():
        if target_basename in prereq_map:
            if pipeline_id == "do-perspectives" and "adr" in target_dir.parts:
                _debug(f"Skipping do-perspectives prerequisite for adr/ path: {target_dir}")
                continue
            signal = _active_signal(pipeline_id, cwd, target_dir, tool_input)
            if signal is None:
                _debug(f"No active {pipeline_id} pipeline; skipping the {target_basename} prerequisite")
                continue
            required = prereq_map[target_basename]
            required_path = target_dir / required
            _debug(f"Pipeline={pipeline_id}: writing {target_basename} requires {required_path}")
            if not _artifact_exists(required_path):
                _block(
                    f"Phase prerequisite missing for pipeline '{pipeline_id}'. "
                    f"Writing '{target_basename}' requires '{required}' to exist first.",
                    str(required_path),
                    event,
                    f"prerequisite-missing:{signal}",
                )
            else:
                _debug(f"Prerequisite {required_path} exists — allowing")
                sys.exit(0)

    # --- Strategy 2: Phase-sentinel gate ---
    # If .pipeline-phase exists, use it to look up what artifact is required
    # for the current phase, regardless of what file is being written.
    phase_env = os.environ.get("PIPELINE_CURRENT_PHASE")
    current_phase: int | None = None
    if phase_env is not None:
        try:
            current_phase = int(phase_env)
        except ValueError:
            pass

    sentinel_pipeline: str | None = None
    if current_phase is None:
        sentinel_pipeline, current_phase = _read_phase_sentinel(cwd)

    if current_phase is not None:
        _debug(f"Detected phase={current_phase} from sentinel/env")
        # Determine active pipeline: env > sentinel JSON > target basename inference
        active_pipeline = os.environ.get("PIPELINE_ID") or sentinel_pipeline or _detect_pipeline_from_path(file_path)
        if active_pipeline and active_pipeline in PHASE_SENTINEL_REGISTRY:
            phase_map = PHASE_SENTINEL_REGISTRY[active_pipeline]
            if current_phase in phase_map:
                required = phase_map[current_phase]
                required_path = cwd / required
                _debug(f"Phase {current_phase} of {active_pipeline} requires {required_path}")
                if not _artifact_exists(required_path):
                    _block(
                        f"Phase {current_phase} prerequisite missing for pipeline '{active_pipeline}'. "
                        f"Phase {current_phase - 1} artifact '{required}' must exist before advancing.",
                        str(required_path),
                        event,
                        "phase-artifact-missing",
                    )
                else:
                    _debug(f"Phase artifact {required_path} exists — allowing")
                    sys.exit(0)

    # --- Strategy 3: Blog post voice pipeline gate ---
    # Any write to content/posts/*.md requires the writing skill's voice pipeline to
    # have completed. Checked via a .voice-pipeline-complete marker file.
    if "content/posts/" in file_path and file_path.endswith(".md"):
        # Allow the voice pipeline itself to write during pipeline execution
        if os.environ.get("VOICE_WRITER_ACTIVE") == "1":
            _debug("VOICE_WRITER_ACTIVE=1 — allowing blog post write during pipeline")
            sys.exit(0)

        marker_path = cwd / ".voice-pipeline-complete"
        if not marker_path.is_file():
            print(
                "[pipeline-phase-gate] BLOCKED: Blog post writes require the writing skill's voice pipeline. "
                "[fix-with-skill] writing\n"
                "Call the Skill tool with `writing`. The voice pipeline creates .voice-pipeline-complete "
                "when all 13 phases pass.",
                file=sys.stderr,
            )
            _exit_blocked()

        # Validate marker contents
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            print(
                "[pipeline-phase-gate] BLOCKED: .voice-pipeline-complete exists but is unreadable or invalid JSON.",
                file=sys.stderr,
            )
            _exit_blocked()

        # Check target_file basename match
        marker_target = marker.get("target_file", "")
        if Path(marker_target).name != target_basename:
            print(
                f"[pipeline-phase-gate] BLOCKED: .voice-pipeline-complete target_file "
                f"'{marker_target}' does not match write target '{target_basename}'. "
                f"[fix-with-skill] writing\n"
                f"Call the Skill tool with `writing`. Run it for this specific post.",
                file=sys.stderr,
            )
            _exit_blocked()

        # Check pipeline completion: accept either Human Pipeline v3 (5 phases)
        # or legacy 13-phase voice pipeline markers.
        v3_required_phases = {
            "BRIEF",
            "DRAFT",
            "SURGERY",
            "WABI-SABI",
            "OUTPUT",
        }
        legacy_required_phases = {
            "LOAD",
            "GROUND",
            "STATS-CHECKPOINT",
            "GENERATE",
            "HOOK-GATE",
            "VALIDATE",
            "REFINE",
            "VARIETY-GATE",
            "JOY-CHECK",
            "ANTI-AI",
            "CLOSE-GATE",
            "OUTPUT",
            "CLEANUP",
        }
        passed = set(marker.get("phases_passed", []))
        v3_missing = v3_required_phases - passed
        legacy_missing = legacy_required_phases - passed
        if v3_missing and legacy_missing:
            missing = v3_missing if len(v3_missing) <= len(legacy_missing) else legacy_missing
            print(
                f"[pipeline-phase-gate] BLOCKED: .voice-pipeline-complete is missing phases: "
                f"{', '.join(sorted(missing))}. Pipeline incomplete.",
                file=sys.stderr,
            )
            _exit_blocked()

        _debug(f"Voice pipeline complete for {target_basename} — allowing")
        sys.exit(0)

    _debug(f"No gate matched for {file_path} — allowing through")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        hook_error("pipeline-phase-gate", e)
        # Run directly, a crashed hook must not block tools. The adapters read exit 1
        # as a failed hook and apply --failure-policy; exit 0 reads as an allow.
        sys.exit(1 if os.environ.get("VEXJOY_HOOK_RUNTIME") in ("codex", "antigravity") else 0)

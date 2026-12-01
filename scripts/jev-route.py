#!/usr/bin/env python3
"""Pre-route guard, Jev attachment evidence, and route finalization for /d.

The session model picks the primary skill, pipeline, and any fan-out workers
from the full routing manifest, applying the rule text in `skills/meta/do/SKILL.md` Phase 2
(printed by `scripts/print-route-rules.py`). This script does the work around
that pick. See `skills/meta/d/references/jev-classifier-design.md`.

Two modes, both exit 0 and print JSON to stdout:

  prepare (default)   Runs before the pick.
    1. Deterministic force-route guard (`pre-route.py`). A high-confidence
       match for pr-workflow, pr-pipeline, or security is recorded as
       `forced`: its skill and pipeline are final (`/do` Phase 2 Step 1(a)).
       Every other force match is dropped, as `/do` Step 1(b) drops it.
    2. One Jev evaluation of independent Noul questions: the five stack
       signals and the six domain-attachment questions. They read the request
       only, so they do not depend on the pick. A failed or malformed Jev
       answer leaves the evidence empty; routing still proceeds.
    3. Project facts (names only) detected from `--cwd`, for the pick.

  --finalize          Runs after the pick.
    Takes the prepare result and the model's decision JSON, validates every
    name against the live manifest (`/do` section validator), lets a safety
    force route override the skill and pipeline, fills a missing skill with
    `workflow`, and computes `attach` (extra skills that ride with the primary
    skill). The worker is the built-in `general-purpose` agent: the repo's
    specialist agents are retired (plans/009) and the skill carries the domain.
    A private overlay agent named in the decision is kept; any other agent
    name is dropped with a problem. The output is the route JSON that
    `jev-intent-align.py --route-file` and `build-dispatch.py` consume.

Cost: one Jev evaluation per prepare, none per finalize. Every /d invocation
adds one batched intent-alignment evaluation (`jev_intent_align.py`).

Usage:
    python3 scripts/jev-route.py --request-file /tmp/req.txt --json-compact
    python3 scripts/jev-route.py --finalize --result-file prepared.json --decision-file decision.json

Exit codes:
    0 -- always (output is JSON to stdout; tracebacks, if any, go to stderr)
"""

from __future__ import annotations

import argparse
import inspect
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import jev_transport
import prompt_presets
import routing_index_merge

JEV_MODEL = "typesafe-ai/jev-1.14.0"

# Noul signal -> booleans at this threshold (raw scores also reported).
STACK_SIGNAL_THRESHOLD = 0.6

DEFAULT_TIMEOUT = 6.5

# Router entry points: skills whose job is to dispatch a request to another
# skill. Following a pick of `d` or `do` through build-dispatch.py's
# "Call the Skill tool with `d`" action would re-enter the router on the same
# request. They are never valid routing targets.
ROUTER_ENTRY_POINT_SKILLS = {"d", "do"}

STACK_NOUL_SIGNAL_KEYS = (
    "tests_requested",
    "research_needed",
    "comprehensive_review",
    "local_only",
    "objective_loop_worthy",
)

PRESET_NOUL_SIGNAL_KEYS = (
    "deeper_worthy",
    "strict_scope",
    "review_only",
    "spike_requested",
    "ship_requested",
)

NOUL_SIGNAL_KEYS = STACK_NOUL_SIGNAL_KEYS + PRESET_NOUL_SIGNAL_KEYS

VALID_COMPLEXITIES = {"simple", "medium", "complex"}

_SANITIZE_RE = re.compile(r"[^a-zA-Z0-9_]")


def _sanitize_key(name: str) -> str:
    """Turn a manifest name into a safe Jev question key (letters/digits/_)."""
    return _SANITIZE_RE.sub("_", name)


TESTS_REQUESTED_INSTRUCTIONS = (
    "True when the request explicitly asks for tests or says the result must be production-ready "
    '(e.g. "with tests", "production ready", "make sure it is tested").'
)
RESEARCH_NEEDED_INSTRUCTIONS = (
    "True when the request says research or investigation must happen before or as part of the work "
    '(e.g. "research needed", "investigate first", "look into how X works before building").'
)
COMPREHENSIVE_REVIEW_INSTRUCTIONS = (
    "True when the request asks for a comprehensive, thorough, or full review, or names 5 or more files to "
    "review, with no single diff driving the review."
)
LOCAL_ONLY_INSTRUCTIONS = (
    "True when the request says the work must stay local and not be pushed or published "
    '(e.g. "local only", "no push", "keep it local", "stay local").'
)
OBJECTIVE_LOOP_WORTHY_INSTRUCTIONS = (
    "True when the request states an objective with explicit done-criteria and asks the work to continue, "
    'retrying or iterating, until that objective is met (e.g. "loop until done", an explicit definition of done).'
)
DEEPER_WORTHY_INSTRUCTIONS = (
    "True when the request is a substantive design, architecture, analysis, investigation, benchmark, or "
    "strategy task that benefits from expert methods, primary sources, or an independent judge, or explicitly "
    'asks to "go deeper". False for mechanical chores: typos, renames, formatting, version bumps, simple '
    "single-file edits, or quick factual lookups."
)
STRICT_SCOPE_INSTRUCTIONS = (
    "True when the request explicitly restricts edits to exact files, symbols, or the stated fix and forbids "
    'unrelated changes or refactors (e.g. "only touch X", "minimal diff", "no refactoring", "don\'t touch other '
    'files"). False for ordinary tasks with no explicit scope restriction.'
)
REVIEW_ONLY_INSTRUCTIONS = (
    "True when the request asks for read-only inspection, review, or audit with zero file edits or mutations "
    '(e.g. "review only", "read-only audit", "don\'t edit", "just inspect and report findings"). '
    "False when the user wants code fixed, changed, or implemented."
)
SPIKE_REQUESTED_INSTRUCTIONS = (
    "True when the request asks for a time-boxed prototype, throwaway proof-of-concept, or disposable experiment "
    'to answer a feasibility question (e.g. "quick spike", "throwaway prototype", "POC to test whether"). '
    "False for production features or permanent implementations."
)
SHIP_REQUESTED_INSTRUCTIONS = (
    "True when the request explicitly asks to deliver end-to-end through tests, PR creation/update, CI, or merge "
    '(e.g. "ship it", "open a PR and merge when green", "deliver end-to-end"). '
    "False when the request asks for local-only work, review only, or only local code edits."
)

# Domain-attachment Nouls, multi-select. The primary `skill` slot holds ONE
# methodology; these ask, one property each, whether a domain umbrella skill
# must ride along so its references load (Go patterns, UI design, Kubernetes,
# testing, Jev program design). Policy (threshold, cap, ordering) stays in
# `_attachments`. Keys are the manifest skill names.
DOMAIN_NOUL_INSTRUCTIONS = {
    "programming": (
        "True when the work reads, writes, reviews, tests, or fixes Go, Kotlin, PHP, Swift, or TypeScript source "
        "code. False when the only code is Python, when no source code is involved, or when 'go' is an ordinary "
        'verb ("go ahead", "go through").'
    ),
    "frontend": (
        "True when the work creates, changes, or judges a web page's visual design, layout, styling, UI "
        "components, or accessibility. False for type errors, build configuration, or backend work with no "
        "visible interface change."
    ),
    "kubernetes": (
        "True when the work creates, changes, or diagnoses Kubernetes or Helm resources: pods, deployments, "
        "charts, namespaces, RBAC, or resource limits."
    ),
    "testing": (
        "True when writing, fixing, or running automated tests is part of the deliverable (new tests, a flaky "
        "test, a regression test, coverage). False when tests are not mentioned and the request only builds or "
        "explains something."
    ),
    "building-with-jev": (
        "True when the work writes, changes, tunes, or evaluates a program that calls Jev, TypeSafe's judgment "
        "model, including its questions and criteria."
    ),
    "research": (
        "True when the deliverable is findings gathered from external sources (web pages, documentation, papers, "
        "public claims) and checked or cited. False when the investigation only reads this repository's code, "
        "logs, or runtime behavior."
    ),
}
DOMAIN_NOUL_PREFIX = "domain__"

# The dispatch worker. Specialist agents are retired (plans/009); the skill
# carries the domain. Built-ins are always valid; a private overlay agent is
# valid when the agents index lists it and it is not a retired name.
WORKER_AGENT = "general-purpose"
BUILTIN_AGENTS = frozenset({"general-purpose", "claude", "explore", "plan", "statusline-setup"})

# Stack signal -> callable skill (or shared pattern) it attaches.
SIGNAL_SKILLS = {
    "tests_requested": "testing",
    "comprehensive_review": "review",
    "objective_loop_worthy": "workflow",
    "local_only": "local-only",
}
# research_needed is not mapped: it fires on ordinary diagnosis ("find why"),
# and /d answers it with a fan-out of `research` workers, not an attachment.

# Force routes that stay authoritative for their slot. Mirrors /do Phase 2
# Step 1(a): only genuine git/PR work and security work override the semantic
# pick. Every other force match is dropped.
SAFETY_FORCE_NAMES = frozenset({"pr-workflow", "pr-pipeline", "security"})

MAX_ATTACHMENTS = 3  # extra skills beyond the primary; keeps precision high

# Skill filled in when the pick leaves the skill slot empty: /do's
# Skill-greediness gate fallback.
FALLBACK_SKILL = "workflow"

NOUL_INSTRUCTIONS = {
    "tests_requested": TESTS_REQUESTED_INSTRUCTIONS,
    "research_needed": RESEARCH_NEEDED_INSTRUCTIONS,
    "comprehensive_review": COMPREHENSIVE_REVIEW_INSTRUCTIONS,
    "local_only": LOCAL_ONLY_INSTRUCTIONS,
    "objective_loop_worthy": OBJECTIVE_LOOP_WORTHY_INSTRUCTIONS,
    "deeper_worthy": DEEPER_WORTHY_INSTRUCTIONS,
    "strict_scope": STRICT_SCOPE_INSTRUCTIONS,
    "review_only": REVIEW_ONLY_INSTRUCTIONS,
    "spike_requested": SPIKE_REQUESTED_INSTRUCTIONS,
    "ship_requested": SHIP_REQUESTED_INSTRUCTIONS,
}


def _norm(value: object) -> str | None:
    """Normalize a route field: treat null-likes as None, else stripped str."""
    if value is None:
        return None
    text = str(value).strip()
    if text == "" or text.lower() in {"null", "none", "n/a", "na"}:
        return None
    return text


def _run_pre_route(request_text: str) -> dict:
    """Shell out to pre-route.py via a temp file, with an argument list only.

    A temp file holds the request so shell metacharacters in it can never
    break the subprocess call (no shell interpretation is involved at all),
    and the temp file is removed afterward.
    """
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
            tmp.write(request_text)
            tmp_path = tmp.name
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "pre-route.py"), "--request-file", tmp_path, "--json-compact"],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
            timeout=30,
            check=False,
        )
        return json.loads(proc.stdout)
    except Exception as exc:
        # pre-route.py itself never raises (exit 0 always, JSON to stdout); a
        # failure here means the subprocess could not run at all. Fail safe
        # to "no force-route match" so the request still reaches the pick.
        print(f"[jev-route] pre-route subprocess failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return {
            "matched": False,
            "agent": None,
            "skill": None,
            "pipeline": None,
            "confidence": "low",
            "match_type": "fallthrough",
            "reasoning": f"pre-route subprocess failed: {type(exc).__name__}: {exc}",
            "stack": [],
        }
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError:
                pass


def _load_manifest_entries() -> list[dict]:
    """Live SKILLS:/PIPELINES: membership via routing-manifest.py --json.

    Subprocess, not import: routing-manifest.py has a hyphenated filename.
    """
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "routing-manifest.py"), "--json"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
        check=True,
    )
    return json.loads(proc.stdout)


def _load_overlay_agents() -> frozenset[str]:
    """Dispatchable agent names: built-ins plus private overlay agents.

    Reads the resolved agents index (installed first, else agents/INDEX.json
    plus INDEX.local.json) and subtracts the retired repo agents, which a
    stale install still lists. Never raises; a read failure leaves the built-ins.
    """
    rim = routing_index_merge
    try:
        # The same set the manifest's AGENTS: section and build-dispatch use.
        return frozenset(set(rim.overlay_agent_items(rim.detect_target(__file__), REPO_ROOT)) | BUILTIN_AGENTS)
    except Exception as exc:
        print(f"[jev-route] agents index unreadable: {type(exc).__name__}: {exc}", file=sys.stderr)
        return BUILTIN_AGENTS


def _membership_sets(entries: list[dict]) -> tuple[set[str], set[str]]:
    """Live SKILLS:/PIPELINES: name sets. Router entry points are not skills."""
    skill_names = {
        e["name"] for e in entries if e.get("type") == "skill" and e["name"] not in ROUTER_ENTRY_POINT_SKILLS
    }
    pipeline_names = {e["name"] for e in entries if e.get("type") == "pipeline"}
    return skill_names, pipeline_names


def _noul(answers: dict, key: str) -> float:
    """Read one Noul probability; raise unless it is a number in [0, 1].

    A malformed answer must fail the call (the caller drops the evidence), not
    be clamped or coerced into a confident-looking score.
    """
    value = answers[key]["noul"]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= value <= 1.0:
        raise ValueError(f"Jev answer {key!r} is not a probability in [0, 1]: {value!r}")
    return float(value)


_LANGUAGE_MARKERS = (
    ("python", ("pyproject.toml", "requirements.txt", "setup.py", "Pipfile")),
    ("typescript", ("tsconfig.json",)),
    ("javascript", ("package.json",)),
    ("go", ("go.mod",)),
    ("rust", ("Cargo.toml",)),
    ("php", ("composer.json",)),
    ("kotlin", ("build.gradle.kts",)),
    ("swift", ("Package.swift",)),
    ("ruby", ("Gemfile",)),
)
_DEPENDENCY_FILES = ("pyproject.toml", "requirements.txt", "Pipfile", "package.json", "go.mod", "composer.json")
_FRAMEWORK_TOKENS = (
    ("flask", "flask"),
    ("django", "django"),
    ("fastapi", "fastapi"),
    ("react", '"react"'),
    ("next.js", '"next"'),
    ("express", '"express"'),
    ("vue", '"vue"'),
    ("laravel", "laravel/framework"),
)
_DATASTORE_TOKENS = (
    ("sqlite", "sqlite"),
    ("peewee", "peewee"),
    ("postgres", "psycopg"),
    ("postgres", '"pg"'),
    ("mysql", "mysql"),
    ("redis", "redis"),
    ("mongodb", "mongo"),
)
_MAX_DEPENDENCY_BYTES = 200_000


def detect_project_context(cwd: str | Path | None) -> dict | None:
    """Languages, frameworks, and datastores of the repository at `cwd`, from marker files.

    Pure code, no Jev call. Reads only file names and dependency manifests in
    the top directory; returns names, never paths or file contents. Returns
    None when nothing is detected.
    """
    if not cwd:
        return None
    try:
        root = Path(cwd)
        if not root.is_dir():
            return None
        present = {name for _, names in _LANGUAGE_MARKERS for name in names if (root / name).is_file()}
        languages = [lang for lang, names in _LANGUAGE_MARKERS if any(n in present for n in names)]
        text = ""
        for name in _DEPENDENCY_FILES:
            path = root / name
            if path.is_file() and path.stat().st_size <= _MAX_DEPENDENCY_BYTES:
                text += path.read_text(encoding="utf-8", errors="replace").lower() + "\n"
    except OSError:
        return None
    frameworks = list(dict.fromkeys(label for label, token in _FRAMEWORK_TOKENS if token in text))
    datastores = list(dict.fromkeys(label for label, token in _DATASTORE_TOKENS if token in text))
    if not (languages or frameworks or datastores):
        return None
    context: dict[str, list[str]] = {}
    if languages:
        context["languages"] = languages
    if frameworks:
        context["frameworks"] = frameworks
    if datastores:
        context["datastores"] = datastores
    return context


def _state(request_text: str, project: dict | None) -> str | dict:
    """Bare request when no project facts exist; otherwise request plus observed project facts."""
    if not project:
        return request_text
    return {"request": request_text, "project": project}


def _build_attach_payload(request_text: str, project: dict | None = None) -> dict:
    """One Jev payload: the stack signals and the domain-attachment questions."""
    questions: dict[str, dict] = {
        key: {"type": "noul", "instructions": NOUL_INSTRUCTIONS[key]} for key in NOUL_SIGNAL_KEYS
    }
    for name, instructions in DOMAIN_NOUL_INSTRUCTIONS.items():
        questions[f"{DOMAIN_NOUL_PREFIX}{_sanitize_key(name)}"] = {"type": "noul", "instructions": instructions}
    return {"state": _state(request_text, project), "model": JEV_MODEL, "questions": questions}


def _import_jev_model_routing():
    """Lazy-import jev_model_routing from scripts/ or hooks/lib/."""
    hooks_lib = str(REPO_ROOT / "hooks" / "lib")
    if hooks_lib not in sys.path:
        sys.path.append(hooks_lib)
    import jev_model_routing

    return jev_model_routing


def _build_combined_payload(
    request_text: str,
    project: dict | None,
    *,
    jmr,
    previous_request: str | None = None,
    previous_routing: dict | None = None,
) -> dict:
    """Combine attachment Nouls and model-routing questions into one Jev call."""
    payload = _build_attach_payload(request_text, project)
    has_previous = bool(previous_request and previous_request.strip())
    questions = dict(payload["questions"])
    questions.update(jmr.build_questions(has_previous=has_previous))
    state: dict = {"request": request_text, "current_message": request_text}
    if has_previous and previous_request is not None:
        state["previous_message"] = previous_request
    if isinstance(previous_routing, dict) and previous_routing:
        state["previous_routing"] = previous_routing
    if project:
        state["project"] = project
    return {"state": state, "model": JEV_MODEL, "questions": questions}


def _call_recommend_model_routing(
    jmr,
    parsed: dict,
    *,
    provider: str,
    previous_routing: dict | None,
) -> dict:
    """Invoke jmr.recommend_model_routing with supported keyword arguments."""
    fn = jmr.recommend_model_routing
    params = inspect.signature(fn).parameters
    accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict = {}
    if accepts_kwargs or "provider" in params:
        kwargs["provider"] = provider
    if accepts_kwargs or "previous_routing" in params:
        kwargs["previous_routing"] = previous_routing
    assessment = {"status": "ok", **parsed}
    rec = fn(assessment, **kwargs)
    return {
        "status": "ok",
        **parsed,
        "recommendation": rec,
    }


def _call_jev(payload: dict, timeout: float) -> tuple[dict, float]:
    """Evaluate one Jev payload through the selected transport.

    Both transports redact before sending. Transport failures retain safe
    receipts; callers still own fail-open behavior.
    """
    started = time.monotonic()
    # Packed: split at the reliable request size up front (jev-production-lessons fact 2).
    data = jev_transport.evaluate_packed(payload.get("state", {}), payload.get("questions", {}), timeout=timeout)
    return data, (time.monotonic() - started) * 1000.0


def _extract_usage(data: dict) -> dict | None:
    """Passthrough token usage from one Jev response. Never fabricated."""
    usage_raw = data.get("usage")
    if not isinstance(usage_raw, dict):
        return None
    input_tokens = usage_raw.get("input_tokens")
    output_tokens = usage_raw.get("output_tokens")
    if isinstance(input_tokens, int) and isinstance(output_tokens, int):
        return {"input_tokens": input_tokens, "output_tokens": output_tokens}
    return None


def _parse_attach(data: dict) -> dict:
    """Parse the attachment call's answers. Raises on a malformed or missing answer."""
    answers = data["answers"]
    signals: dict[str, bool] = {}
    signal_scores: dict[str, float] = {}
    for key in NOUL_SIGNAL_KEYS:
        score = _noul(answers, key)
        signal_scores[key] = score
        signals[key] = score >= STACK_SIGNAL_THRESHOLD
    domain_scores = {
        name: _noul(answers, f"{DOMAIN_NOUL_PREFIX}{_sanitize_key(name)}") for name in DOMAIN_NOUL_INSTRUCTIONS
    }
    return {"signals": signals, "signal_scores": signal_scores, "domain_scores": domain_scores}


def _is_force(pre_route: dict) -> bool:
    return bool(
        pre_route.get("matched")
        and pre_route.get("confidence") == "high"
        and pre_route.get("match_type") == "force_route"
    )


def _is_safety_force(pre_route: dict) -> bool:
    return _norm(pre_route.get("skill")) in SAFETY_FORCE_NAMES or _norm(pre_route.get("pipeline")) in SAFETY_FORCE_NAMES


def _forced(pre_route: dict) -> dict | None:
    """The safety force route, or None. Non-safety force matches are not carried forward."""
    if not (_is_force(pre_route) and _is_safety_force(pre_route)):
        return None
    return {
        "agent": _norm(pre_route.get("agent")),
        "skill": _norm(pre_route.get("skill")),
        "pipeline": _norm(pre_route.get("pipeline")),
        "stack": list(pre_route.get("stack") or []),
        "match_type": "force_route",
        "reasoning": str(pre_route.get("reasoning", "")),
    }


def prepare(
    request_text: str,
    timeout: float,
    project: dict | None = None,
    *,
    include_model_routing: bool = False,
    previous_request: str | None = None,
    previous_routing: dict | None = None,
    provider: str = "anthropic",
) -> dict:
    """Guard and gather attachment evidence for one request string. Never raises."""
    pre_route = _run_pre_route(request_text)
    forced = _forced(pre_route)
    explicit_presets, _cleaned = prompt_presets.extract_presets(request_text)
    result: dict = {
        "available": False,
        "jev_called": False,
        "source": "pre-route-force" if forced else "session",
        "forced": forced,
        "stack": list(forced["stack"]) if forced else [],
        "explicit_presets": explicit_presets,
        "project": project,
        "signals": None,
        "signal_scores": None,
        "domain_scores": None,
        "error": None,
        "latency_ms": None,
        "usage": None,
    }
    if include_model_routing:
        result["model_routing"] = None
    available, reason = jev_transport.available()
    if not available:
        result["error"] = f"Jev unavailable: {reason}"
        return result
    result["available"] = True
    try:
        jmr = _import_jev_model_routing() if include_model_routing else None
        payload = (
            _build_combined_payload(
                request_text,
                project,
                jmr=jmr,
                previous_request=previous_request,
                previous_routing=previous_routing,
            )
            if jmr is not None
            else _build_attach_payload(request_text, project)
        )
        result["jev_called"] = True
        data, latency = _call_jev(payload, timeout)
        result.update(_parse_attach(data))
        result["latency_ms"] = latency
        result["usage"] = _extract_usage(data)
        if jmr is not None:
            try:
                has_previous = bool(previous_request and previous_request.strip())
                mr_parsed = jmr.parse_answers(data["answers"], has_previous=has_previous)
                result["model_routing"] = _call_recommend_model_routing(
                    jmr,
                    mr_parsed,
                    provider=provider,
                    previous_routing=previous_routing,
                )
            except Exception as mr_exc:
                result["model_routing"] = None
                result["model_routing_error"] = f"{type(mr_exc).__name__}: {str(mr_exc)[:200]}"
    except Exception as exc:
        result["error"] = f"attachment evidence failed: {type(exc).__name__}: {str(exc)[:200]}"
        telemetry = getattr(exc, "telemetry", None)
        if isinstance(telemetry, dict):
            result["transport_retry"] = telemetry
    return result


def _attachments(result: dict, skill_names: set[str]) -> list[str]:
    """Extra skills (and shared patterns) that ride with the primary skill. Pure policy.

    Order: pre-route stack, the session's own stack (the domain floor: the
    domain skill the session named beside a methodology skill, which used to
    ride on the specialist agent pick), domain Nouls by score, then stack
    signals. Unknown names are dropped; at most MAX_ATTACHMENTS skills are kept
    (shared patterns such as local-only do not count).
    """
    primary = result.get("skill")
    candidates: list[str] = list(result.get("stack") or [])
    candidates += [str(name).strip() for name in result.get("session_stack") or [] if str(name).strip()]
    domain_scores = result.get("domain_scores") or {}
    candidates += [
        name for name, score in sorted(domain_scores.items(), key=lambda kv: -kv[1]) if score >= STACK_SIGNAL_THRESHOLD
    ]
    signals = result.get("signals") or {}
    candidates += [skill for key, skill in SIGNAL_SKILLS.items() if signals.get(key)]

    attach: list[str] = []
    n_skills = 0
    for name in candidates:
        if not name or name == primary or name in attach:
            continue
        if name == "local-only":
            attach.append(name)
            continue
        if skill_names and name not in skill_names:
            continue
        if n_skills >= MAX_ATTACHMENTS:
            continue
        attach.append(name)
        n_skills += 1
    return attach


def _derive_complexity(pipeline: str | None, workers: list[dict], signals: dict | None) -> str:
    """Fallback when the decision carries no valid complexity."""
    if pipeline or workers:
        return "complex"
    if any((signals or {}).get(key) for key in STACK_NOUL_SIGNAL_KEYS):
        return "medium"
    return "simple"


def _workers(raw: object, skill_names: set[str], problems: list[str]) -> list[dict]:
    """Validate fan-out workers: ``[{"skill": ..., "scope": ...}]`` (a bare skill name also works).

    Each worker is one more general-purpose dispatch with its own skill and
    scope, beyond the primary. A worker whose skill is not in SKILLS is dropped.
    """
    workers: list[dict] = []
    for item in raw if isinstance(raw, list) else []:
        entry = item if isinstance(item, dict) else {"skill": item}
        skill = _norm(entry.get("skill"))
        scope = str(entry.get("scope") or "").strip()
        if skill in skill_names:
            workers.append({"skill": skill, "scope": scope})
        else:
            problems.append(f"worker skill {skill!r} is not in SKILLS")
    return workers


SIGNAL_KEYS = NOUL_SIGNAL_KEYS


def _signals(prepared: dict, decision: dict) -> tuple[dict | None, str]:
    """Jev's stack signals, or the session's own when Jev gave none (outage or unusable answers).

    The fallback is /do's method: the session model judges the same five
    signals from the request and passes them as `signals` in the decision.
    """
    jev = prepared.get("signals")
    if isinstance(jev, dict) and jev:
        return jev, "jev"
    own = decision.get("signals")
    if isinstance(own, dict):
        picked = {k: own.get(k) is True for k in SIGNAL_KEYS if k in own}
        if picked:
            return picked, "session"
    return None, "none"


def finalize(
    prepared: dict, decision: dict, entries: list[dict], known_agents: frozenset[str] | set[str] | None = None
) -> dict:
    """Validate the session model's pick and build the route. Pure; never calls Jev.

    `known_agents` is the dispatchable agent set (built-ins plus private overlay
    agents); None means the built-ins only. `problems` lists every correction
    the caller should review: a name absent from the live manifest was dropped,
    or an agent name that is not dispatchable fell back to the worker.
    """
    skill_names, pipeline_names = _membership_sets(entries)
    agent_names = (set(known_agents or ()) - routing_index_merge.RETIRED_AGENTS) | BUILTIN_AGENTS
    problems: list[str] = []

    agent = _norm(decision.get("agent"))
    skill = _norm(decision.get("skill"))
    pipeline = _norm(decision.get("pipeline"))

    # /do section validator: an agent slot holding a skill name moves to the
    # skill slot. Retired specialist agents and unknown names are not workers.
    if agent and agent.lower() not in agent_names:
        if agent in skill_names:
            skill = skill or agent
        problems.append(f"agent {agent!r} is not dispatchable (retired or unknown); the worker is {WORKER_AGENT}")
        agent = None
    agent = agent.lower() if agent else WORKER_AGENT
    if skill and skill not in skill_names:
        problems.append(f"skill {skill!r} is not in SKILLS")
        skill = None
    if pipeline and pipeline not in pipeline_names:
        problems.append(f"pipeline {pipeline!r} is not in PIPELINES")
        pipeline = None
    if decision.get("agents"):
        problems.append("'agents' is retired; name fan-out as 'workers': [{skill, scope}]")
    workers = _workers(decision.get("workers"), skill_names, problems)

    forced = prepared.get("forced") or {}
    forced_applied = False
    if forced.get("skill") and forced["skill"] in skill_names:
        skill, forced_applied = forced["skill"], True
    if forced.get("pipeline") and forced["pipeline"] in pipeline_names:
        pipeline, forced_applied = forced["pipeline"], True
    skill_source = "pre-route" if forced.get("skill") and skill == forced["skill"] else "session"
    if skill is None and FALLBACK_SKILL in skill_names:
        skill, skill_source = FALLBACK_SKILL, "fallback"

    session_stack = decision.get("stack") if isinstance(decision.get("stack"), list) else []
    signals, signals_source = _signals(prepared, decision)
    route: dict = {
        "skill": skill,
        "stack": list(prepared.get("stack") or []),
        "session_stack": session_stack,
        "signals": signals,
        "domain_scores": prepared.get("domain_scores"),
    }
    attach = _attachments(route, skill_names)

    complexity = _norm(decision.get("complexity"))
    if complexity not in VALID_COMPLEXITIES:
        complexity = _derive_complexity(pipeline, workers, route["signals"])
    explicit_presets: list[str] = []
    for source_list in (prepared.get("explicit_presets"), decision.get("prompt_presets")):
        if isinstance(source_list, list):
            for item in source_list:
                if not isinstance(item, str) or not item.strip():
                    continue
                norm_name = item.strip().lower().removeprefix("--")
                if norm_name in prompt_presets.PRESETS:
                    explicit_presets.append(norm_name)
                else:
                    problems.append(f"prompt_preset {item!r} is not a known preset")
    request_texts = [
        str(decision.get("request_verbatim") or ""),
        str((decision.get("task_spec") or {}).get("request_verbatim") or "")
        if isinstance(decision.get("task_spec"), dict)
        else "",
    ]
    resolved_presets = prompt_presets.presets_from_signals(
        route["signals"],
        complexity=complexity,
        request_text="\n".join(t for t in request_texts if t),
        explicit_presets=explicit_presets,
        threshold=STACK_SIGNAL_THRESHOLD,
    )
    confidence = _norm(decision.get("confidence"))
    out = {
        "source": "pre-route-force" if forced_applied else "session",
        "agent": agent,
        "skill": skill,
        "skill_source": skill_source,
        "pipeline": pipeline,
        "workers": workers,
        "attach": attach,
        "prompt_presets": resolved_presets,
        "stack": route["stack"],
        "complexity": complexity,
        "confidence": confidence if confidence in {"high", "medium", "low"} else "medium",
        "reasoning": str(decision.get("reasoning") or ""),
        "signals": route["signals"],
        "signal_scores": prepared.get("signal_scores"),
        "signals_source": signals_source,
        "domain_scores": route["domain_scores"],
        "problems": problems,
    }
    if isinstance(prepared.get("model_routing"), dict):
        out["model_routing"] = prepared["model_routing"]
    return out


def _error_route(exc: Exception, reason_prefix: str) -> dict:
    return {
        "available": False,
        "jev_called": False,
        "source": "error",
        "forced": None,
        "stack": [],
        "explicit_presets": [],
        "project": None,
        "signals": None,
        "signal_scores": None,
        "domain_scores": None,
        "error": f"{reason_prefix}: {type(exc).__name__}: {str(exc)[:200]}",
        "latency_ms": None,
        "usage": None,
    }


def _read_json_object(path: str, label: str) -> dict:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{label} must hold one JSON object")
    return value


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(
        description="Pre-route guard, Jev attachment evidence, and route finalization for /d dispatch.",
    )
    parser.add_argument("--json-compact", action="store_true", help="Output compact JSON (no indentation).")
    parser.add_argument(
        "--finalize",
        action="store_true",
        help="Validate a decision and compute attach. Needs --result-file and --decision-file.",
    )
    parser.add_argument("--result-file", help="--finalize: file holding the prepare result.")
    parser.add_argument("--decision-file", help="--finalize: file holding the model's decision JSON.")
    req_group = parser.add_mutually_exclusive_group()
    req_group.add_argument("--request", help="The user request string to route.")
    req_group.add_argument(
        "--request-file", help="Path to a file containing the request string (avoids shell-splicing)."
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"Jev HTTP call timeout in seconds (default {DEFAULT_TIMEOUT}).",
    )
    parser.add_argument(
        "--cwd",
        default=None,
        help="Repository directory the request is about. Its languages and frameworks are detected from marker "
        "files and passed on as project facts. Omit to send none.",
    )
    parser.add_argument(
        "--project-json",
        default=None,
        help='Project facts as JSON, e.g. {"languages":["python"]}. Overrides --cwd detection (eval use).',
    )
    parser.add_argument(
        "--with-model-routing",
        action="store_true",
        help="Include Jev model-routing signals (task_type, open_endedness, task_shift) in the batched call.",
    )
    parser.add_argument(
        "--previous-request-file",
        default=None,
        help="Path to a file containing the previous user request for mid-thread task_shift detection.",
    )
    parser.add_argument(
        "--provider",
        default="anthropic",
        help="Model provider for model-routing recommendations (default: anthropic).",
    )
    args = parser.parse_args()

    try:
        if args.finalize:
            if not (args.result_file and args.decision_file):
                parser.error("--finalize needs --result-file and --decision-file")
            result = finalize(
                _read_json_object(args.result_file, "--result-file"),
                _read_json_object(args.decision_file, "--decision-file"),
                _load_manifest_entries(),
                _load_overlay_agents(),
            )
        else:
            if not (args.request or args.request_file):
                parser.error("one of --request or --request-file is required")
            request_text = Path(args.request_file).read_text(encoding="utf-8") if args.request_file else args.request
            project = None
            if args.project_json:
                parsed = json.loads(args.project_json)
                project = parsed if isinstance(parsed, dict) and parsed else None
            elif args.cwd:
                project = detect_project_context(args.cwd)
            previous_request = (
                Path(args.previous_request_file).read_text(encoding="utf-8") if args.previous_request_file else None
            )
            result = prepare(
                request_text,
                args.timeout,
                project,
                include_model_routing=args.with_model_routing,
                previous_request=previous_request,
                provider=args.provider,
            )
    except SystemExit:
        raise
    except Exception as exc:
        import traceback

        traceback.print_exc(file=sys.stderr)
        result = _error_route(exc, "jev-route error")

    indent = None if args.json_compact else 2
    print(json.dumps(result, indent=indent))
    return 0


if __name__ == "__main__":
    sys.exit(main())

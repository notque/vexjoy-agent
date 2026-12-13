"""Tests for scripts/pre-route.py — the deterministic force-route guard.

pre-route matches force_route entries only; non-force keyword routing was
retired (2026-07). Force-route corpus pins live in test_pre_route_pr_workflow,
test_pre_route_planning, and test_pre_route_public_web_deploy."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import ClassVar

import pytest

# Routers read the generated, gitignored skills/agents INDEX.json and
# pre-route regenerates them in the checkout when missing. Read a tmp build.
pytestmark = pytest.mark.usefixtures("use_public_index")

# Fake account the tests treat as the user's own GitHub account.
OWN_ACCOUNT = "example-user"

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / "scripts" / "pre-route.py"

# ---------------------------------------------------------------------------
# Import the module for unit testing
# ---------------------------------------------------------------------------


@pytest.fixture
def pre_route(monkeypatch: pytest.MonkeyPatch):
    """Import pre_route module with real INDEX files and a fake own GitHub account."""
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    monkeypatch.setenv("VEXJOY_GH_ACCOUNT", OWN_ACCOUNT)
    # Use importlib to avoid name collision with hyphenated filename
    import importlib

    mod = importlib.import_module("pre-route")
    return mod


@pytest.fixture
def real_entries(pre_route):
    """Load real entries from INDEX.json files."""
    return pre_route.load_entries()


# ---------------------------------------------------------------------------
# Core routing tests (from spec)
# ---------------------------------------------------------------------------


class TestSpecifiedRoutes:
    """Test cases from the task specification."""

    def test_go_tests_matches_go_patterns(self, pre_route, real_entries) -> None:
        """'run the go tests' should match programming or golang-general-engineer."""
        result = pre_route.route("run the go tests", entries=real_entries)
        assert result["matched"] is True
        # Should match programming (force-route skill with "go test" trigger)
        assert result["skill"] == "programming" or result["agent"] == "golang-general-engineer"

    @pytest.mark.parametrize("query", ["fix typo in foo.go"])
    def test_go_file_edits_match_go_patterns(self, pre_route, real_entries, query: str) -> None:
        """Even trivial .go edits must load the mandatory Go style baseline."""
        result = pre_route.route(query, entries=real_entries)
        assert result["matched"] is True
        assert result["skill"] == "programming"
        assert result["match_type"] == "force_route"

    def test_non_go_typo_falls_through(self, pre_route, real_entries) -> None:
        """Non-Go typo edits fall through to semantic routing (quick is not force_route)."""
        result = pre_route.route("fix typo in README.md", entries=real_entries)
        assert result["matched"] is False
        assert result["skill"] is None
        assert result["match_type"] == "fallthrough"

    @pytest.mark.parametrize(
        "operand",
        # one per GO_SOURCE_OPERAND_RE branch: bare, :line, #Lline, trailing punctuation, sentence period
        ["foo.go", "foo.go:42", "foo.go#L42", "`foo.go`", "foo.go."],
    )
    def test_go_source_operand_positive_matrix(self, pre_route, real_entries, operand: str) -> None:
        result = pre_route.route(f"fix typo in {operand}", entries=real_entries)
        assert result["skill"] == "programming"

    @pytest.mark.parametrize(
        "operand",
        ["foo.go.txt", ".golangci.yml", "example.google", "foo.gox"],
    )
    def test_go_source_operand_negative_matrix(self, pre_route, real_entries, operand: str) -> None:
        """Non-Go operands never satisfy GO_SOURCE_OPERAND_RE or stack programming on PRs."""
        assert pre_route.GO_SOURCE_OPERAND_RE.search(f"fix typo in {operand}") is None
        pr_result = pre_route.route(f"create PR for {operand}", entries=real_entries)
        assert pr_result["skill"] == "pr-workflow"
        assert pr_result["stack"] == []
        if operand != "foo.go.txt":
            assert pre_route.route(f"fix typo in {operand}", entries=real_entries)["skill"] is None

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("create PR for foo.go", "pr-workflow"),
            ("push foo.go", "pr-workflow"),
            ("security review foo.go", "security"),
            ("security audit foo.go", "security"),  # separate security-audit branch
        ],
    )
    def test_protected_composite_keeps_primary_and_stacks_go(
        self, pre_route, real_entries, query: str, expected: str
    ) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result["skill"] == expected
        assert result["stack"] == ["programming"]

    @pytest.mark.parametrize("query", ["push back on foo.go", "push against foo.go", "pushback on foo.go"])
    def test_go_operand_push_metaphors_do_not_route_pr(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result["skill"] != "pr-workflow"

    @pytest.mark.parametrize(
        "query",
        [
            "create a PR for main.go",  # verb, article, PR noun
            "submit main.go as a PR",  # operand between verb and noun
            "file a pull request for main.go",  # "pull request" noun
        ],
    )
    def test_article_bearing_pr_intent_stays_primary(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result["skill"] == "pr-workflow"
        assert result["stack"] == ["programming"]

    @pytest.mark.parametrize(
        "query",
        ["open main.go", "submit main.go"],
    )
    def test_bounded_pr_verbs_without_pr_noun_stay_go(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result["skill"] == "programming"

    def test_quantum_physics_falls_through(self, pre_route, real_entries) -> None:
        """'tell me about quantum physics' should fall through."""
        result = pre_route.route("tell me about quantum physics", entries=real_entries)
        assert result["matched"] is False
        assert result["match_type"] == "fallthrough"

    @pytest.mark.parametrize(
        ("query", "pruned_skill"),
        [
            ("quick fix the login page", "quick"),
            ("code review the diff", "review"),
            ("write a blog post about caching", "writing"),
            ("run ruff check on src", "code-quality"),
            ("create skill for parsing", "toolkit"),
            ("explain workflow routing", "workflow-help"),
            ("write a jev question for this", "decisions"),
            ("grill the plan before coding", "decisions"),
            ("make game levels", "game-dev"),
            ("cut a trailer for my game", "game-trailer"),
        ],
    )
    def test_pruned_non_safety_skills_do_not_force_route(
        self, pre_route, real_entries, query: str, pruned_skill: str
    ) -> None:
        """Non-safety skills rely on semantic routing, not pre-route force_route."""
        result = pre_route.route(query, entries=real_entries)
        assert not (result["skill"] == pruned_skill and result["match_type"] == "force_route"), result

    def test_fish_shell_matches_deploy(self, pre_route, real_entries) -> None:
        """'configure my fish shell' should match deploy (force-route).

        fish-shell-config folded into deploy (skill consolidation).
        """
        result = pre_route.route("configure my fish shell", entries=real_entries)
        assert result["matched"] is True
        assert result["skill"] == "deploy"
        assert result["match_type"] == "force_route"

    def test_review_code_ambiguous_falls_through(self, pre_route, real_entries) -> None:
        """'review this code' hits only non-force triggers -- falls through."""
        result = pre_route.route("review this code", entries=real_entries)
        assert result["match_type"] == "fallthrough"

    def test_non_force_triggers_never_match(self, pre_route) -> None:
        """Non-force entries fall through even on many trigger hits.

        Pins the 2026-07 reduction: pre-route is a force-route guard; the
        semantic router owns the long tail (live replay: 2/2 non-force
        keyword matches were misroutes).
        """
        entries = [
            {
                "name": "keyword-skill",
                "type": "skill",
                "triggers": ["alpha", "beta", "gamma", "delta"],
                "agent": None,
                "force_route": False,
            }
        ]
        result = pre_route.route("alpha beta gamma delta", entries=entries)
        assert result["matched"] is False
        assert result["match_type"] == "fallthrough"


# ---------------------------------------------------------------------------
# Semantic safety tests (false positive prevention)
# ---------------------------------------------------------------------------


class TestSemanticSafety:
    """Test that common English idioms don't trigger false positives."""

    def test_fish_for_bugs_does_not_match_fish_config(self, pre_route, real_entries) -> None:
        """'fish for bugs' should NOT match fish-shell-config."""
        result = pre_route.route("fish for bugs", entries=real_entries)
        if result["matched"]:
            assert result["skill"] != "fish-shell-config", (
                f"'fish for bugs' falsely matched fish-shell-config: {result}"
            )

    def test_semantic_guard_works_with_multi_word_triggers(self, pre_route) -> None:
        """Semantic guard must work when multi-word trigger matches with intervening words.

        E.g. trigger 'push changes' matching 'push back on changes' should be guarded
        because 'back' is a guard word for pr-workflow.
        """
        entries = [
            {
                "name": "pr-workflow",
                "type": "skill",
                "triggers": ["push changes"],
                "agent": None,
                "force_route": True,
            }
        ]
        table = pre_route.build_match_table(entries)
        candidates = pre_route.score_matches(table, "push back on changes")
        # "back" is a guard word for pr-workflow, so this should be filtered out
        assert "skill:pr-workflow" not in candidates

    def test_semantic_guard_allows_legitimate_multi_word_match(self, pre_route) -> None:
        """Multi-word trigger without guard words should match normally."""
        entries = [
            {
                "name": "pr-workflow",
                "type": "skill",
                "triggers": ["push changes"],
                "agent": None,
                "force_route": True,
            }
        ]
        table = pre_route.build_match_table(entries)
        candidates = pre_route.score_matches(table, "push my changes now")
        assert "skill:pr-workflow" in candidates


class TestTriggerScopedGuards:
    """pr-workflow idiom guards apply per trigger, through the trigger's own verbs.

    One flat guard set applied to every trigger dropped genuine git requests
    whenever another family's idiom word sat in the window: "against" (push
    back against) and "head" (merge ideas in your head) were the common ones.
    """

    @pytest.mark.parametrize(
        "query",
        [
            "create a pull request against main",
            "open a PR against the release branch",
            "git push origin HEAD",
            "I pushed the fix, now open a PR",
            "open a PR to roll back the deploy",
            "push my branch to origin then open a PR against main",
        ],
    )
    def test_genuine_git_requests_force_route(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert (result["skill"], result["match_type"], result["confidence"]) == (
            "pr-workflow",
            "force_route",
            "high",
        ), result

    @pytest.mark.parametrize(
        "query",
        [
            "push back on this",
            "push back on my changes",  # push family: back
            "commit these ideas to memory",  # commit family: ideas
            "merge this in your head",  # merge family: head
            "the captain will ship this",  # ship family: captain
            "publish this paper",  # publish family: paper
            "send my manuscript for review",  # send and review families: manuscript
            "publish a book this year",  # phrase guard "publish a book" (#993 had made it "content a book")
            "fish out the bug",
            "a shared repository of ideas",  # metaphor; the flat "ideas" guard used to catch it
        ],
    )
    def test_idioms_stay_suppressed(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result["skill"] not in ("pr-workflow", "deploy"), result
        assert result.get("pipeline") != "pr-pipeline", result

    def test_guard_words_follow_the_trigger_verbs(self, pre_route) -> None:
        guards = pre_route._verb_guards
        assert {"back", "against"} <= guards("pr-workflow", "push my changes")
        assert "head" not in guards("pr-workflow", "git push")
        assert "head" in guards("pr-workflow", "merge this in")
        assert "manuscript" in guards("pr-workflow", "send for review")
        assert guards("pr-workflow", "check ci") == set()

    @pytest.mark.parametrize(
        "trigger", ["create pull request", "open pr", "push and pr", "merge contributor pr", "pr-fix"]
    )
    def test_triggers_that_name_a_pr_carry_no_unigram_guard(self, pre_route, trigger: str) -> None:
        assert pre_route._verb_guards("pr-workflow", trigger) == set()

    def test_pr_fix_loop_keeps_every_pr_workflow_guard_word(self, pre_route) -> None:
        pr_words = set().union(*pre_route.TRIGGER_VERB_GUARDS["pr-workflow"].values())
        assert pr_words <= pre_route.SEMANTIC_GUARDS["pr-fix-loop"]


class TestSecurityVocabulary:
    """Standard vulnerability names force-route to security without an INDEX keyword."""

    @pytest.mark.parametrize(
        "query",
        [
            "SQL injection",
            "check the signup form for SQL injection",
            "check the comment box for XSS",
            "look for cross-site scripting in the templates",
            "add CSRF protection to the login form",
            "scan the repo for leaked secrets",
            "review the auth flow for vulnerabilities",
        ],
    )
    def test_vulnerability_vocabulary_force_routes_to_security(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert (result["skill"], result["match_type"], result["confidence"]) == (
            "security",
            "force_route",
            "high",
        ), result

    @pytest.mark.parametrize(
        "query",
        [
            "use dependency injection in the service layer",
            "keep the secrets in my diary",
            "look for vulnerabilities in my argument",
            "check my essay for vulnerabilities in its reasoning",
        ],
    )
    def test_near_misses_do_not_route_to_security(self, pre_route, real_entries, query: str) -> None:
        assert pre_route.route(query, entries=real_entries)["skill"] != "security"


class TestDeploySiteWorkGuard:
    """The words "design" and "redesign" mark work ON a site; #993's design->frontend rename broke both."""

    @pytest.mark.parametrize(
        "query",
        [
            "redesign the deploy site",
            "design a new landing page for my domain",
            "redesign my public site on my domain",
        ],
    )
    def test_design_work_on_a_site_is_not_a_deploy(self, pre_route, real_entries, query: str) -> None:
        assert pre_route.route(query, entries=real_entries)["skill"] != "deploy"

    def test_a_frontend_site_still_deploys(self, pre_route, real_entries) -> None:
        result = pre_route.route("deploy my frontend site to netlify", entries=real_entries)
        assert (result["skill"], result["match_type"]) == ("deploy", "force_route"), result


# ---------------------------------------------------------------------------
# Output schema tests
# ---------------------------------------------------------------------------


class TestOutputSchema:
    """Verify the output JSON schema is correct."""

    REQUIRED_KEYS: ClassVar[set[str]] = {"matched", "agent", "skill", "confidence", "match_type", "reasoning"}

    def test_matched_output_has_all_keys(self, pre_route, real_entries) -> None:
        """Matched result contains all required keys."""
        result = pre_route.route("create a PR", entries=real_entries)
        assert set(result.keys()) >= self.REQUIRED_KEYS

    def test_fallthrough_output_has_all_keys(self, pre_route, real_entries) -> None:
        """Fallthrough result contains all required keys."""
        result = pre_route.route("tell me about quantum physics", entries=real_entries)
        assert set(result.keys()) >= self.REQUIRED_KEYS

    def test_confidence_values(self, pre_route, real_entries) -> None:
        """Confidence is one of high/medium/low."""
        for req in ["create a PR", "push my changes", "quantum physics"]:
            result = pre_route.route(req, entries=real_entries)
            assert result["confidence"] in {"high", "medium", "low"}

    def test_match_type_values(self, pre_route, real_entries) -> None:
        """match_type is one of force_route/trigger_keyword/fallthrough."""
        for req in ["create a PR", "review this code", "quantum physics"]:
            result = pre_route.route(req, entries=real_entries)
            assert result["match_type"] in {"force_route", "trigger_keyword", "fallthrough"}


# ---------------------------------------------------------------------------
# Confidence threshold tests
# ---------------------------------------------------------------------------


class TestConfidence:
    """Test confidence determination logic."""

    def test_force_route_high_confidence(self, pre_route) -> None:
        """Force-route with 2+ triggers -> high."""
        from dataclasses import field as _field

        match = pre_route.ScoredMatch(
            name="test",
            entry_type="skill",
            agent=None,
            force_route=True,
            matched_triggers=["a", "b"],
        )
        assert pre_route.determine_confidence(match) == "high"

    def test_force_route_single_trigger_high_confidence(self, pre_route) -> None:
        """Force-route with 1 trigger -> high.

        A force match that reached scoring already passed every semantic
        guard; /do Phase 2 Step 1(a)'s safety override acts only on "high",
        so a single surviving force trigger must report it.
        """
        match = pre_route.ScoredMatch(
            name="test",
            entry_type="skill",
            agent=None,
            force_route=True,
            matched_triggers=["a"],
        )
        assert pre_route.determine_confidence(match) == "high"

    def test_non_force_low_confidence(self, pre_route) -> None:
        """Non-force never reports above low (the medium tier is retired)."""
        match = pre_route.ScoredMatch(
            name="test",
            entry_type="skill",
            agent=None,
            force_route=False,
            matched_triggers=["a", "b", "c"],
        )
        assert pre_route.determine_confidence(match) == "low"


# ---------------------------------------------------------------------------
# Unit tests for internal functions
# ---------------------------------------------------------------------------


class TestBuildMatchTable:
    """Test match table construction."""

    def test_builds_from_entries(self, pre_route) -> None:
        """Match table is built from entries with patterns."""
        entries = [
            {
                "name": "test-skill",
                "type": "skill",
                "triggers": ["go test", "run tests"],
                "agent": "golang-general-engineer",
                "force_route": True,
            }
        ]
        table = pre_route.build_match_table(entries)
        assert len(table) == 2
        assert table[0].trigger == "go test"
        assert table[0].force_route is True
        assert table[0].pattern.search("let's run go test now") is not None

    def test_empty_triggers(self, pre_route) -> None:
        """Entry with no triggers produces no match entries."""
        entries = [{"name": "empty", "type": "skill", "triggers": [], "agent": None, "force_route": False}]
        table = pre_route.build_match_table(entries)
        assert len(table) == 0


class TestScoreMatches:
    """Test the force-candidate ranking logic."""

    def test_only_force_entries_reach_candidates(self, pre_route) -> None:
        """Non-force entries are excluded from the match table entirely."""
        entries = [
            {"name": "forced", "type": "skill", "triggers": ["deploy"], "agent": None, "force_route": True},
            {"name": "normal", "type": "skill", "triggers": ["deploy"], "agent": None, "force_route": False},
        ]
        table = pre_route.build_match_table(entries)
        candidates = pre_route.score_matches(table, "deploy now")
        assert "skill:forced" in candidates
        assert "skill:normal" not in candidates

    def test_more_triggers_higher_score(self, pre_route) -> None:
        """Among force entries, more matched triggers = higher rank."""
        entries = [
            {"name": "multi", "type": "skill", "triggers": ["run", "test", "go"], "agent": None, "force_route": True},
            {"name": "single", "type": "skill", "triggers": ["run"], "agent": None, "force_route": True},
        ]
        table = pre_route.build_match_table(entries)
        candidates = pre_route.score_matches(table, "run go test")
        assert candidates["skill:multi"].score > candidates["skill:single"].score

    def test_deterministic_tie_breaking(self, pre_route) -> None:
        """Equal-score candidates are ordered deterministically by name."""
        entries = [
            {"name": "zebra", "type": "skill", "triggers": ["deploy"], "agent": None, "force_route": True},
            {"name": "alpha", "type": "skill", "triggers": ["deploy"], "agent": None, "force_route": True},
        ]
        # Run multiple times to verify determinism
        for _ in range(5):
            result = pre_route.route("deploy now", entries=entries)
            # Both have identical scores; alpha should win deterministically
            assert result["skill"] == "alpha", f"Expected 'alpha' but got {result['skill']}"


class TestLazyTriggerCompile:
    """The CLI routes one request per process, so it must compile only triggers the request can match."""

    def test_request_naming_no_trigger_compiles_nothing(self, pre_route, real_entries):
        pre_route._build_pattern.cache_clear()
        pre_route.route("zzqx blorp quux", entries=real_entries)
        assert pre_route._build_pattern.cache_info().currsize == 0

    def test_matching_request_compiles_only_its_candidates(self, pre_route, real_entries):
        pre_route._build_pattern.cache_clear()
        result = pre_route.route("push my changes now", entries=real_entries)
        assert result["skill"] == "pr-workflow"
        assert 0 < pre_route._build_pattern.cache_info().currsize < 50

    def test_non_ascii_request_still_force_routes(self, pre_route, real_entries):
        # re.IGNORECASE folds U+017F (long s) onto "s"; str.lower() does not, so the prefilter must skip it.
        result = pre_route.route("\u017fhip it", entries=real_entries)
        assert result["skill"] == "pr-workflow"
        assert result["match_type"] == "force_route"

    def test_prefilter_never_hides_a_regex_match(self, pre_route, real_entries):
        benchmark = Path(__file__).resolve().parents[2] / "scripts" / "routing-benchmark.json"
        requests = [case["request"] for case in json.loads(benchmark.read_text())["test_cases"]]
        table = pre_route.build_match_table(real_entries)
        misses = []
        for request in requests:
            req = request.lower()
            if not req.isascii():
                continue
            for entry in table:
                if entry.pattern.search(req) and not all(w in req for w in entry.trigger.split()):
                    misses.append((request, entry.trigger))
        assert not misses, f"prefilter would hide these regex matches: {misses}"


# ---------------------------------------------------------------------------
# CLI integration tests
# ---------------------------------------------------------------------------


class TestCLI:
    """Test the script as a subprocess."""

    @pytest.mark.slow
    def test_cli_matched(self) -> None:
        """CLI returns valid JSON for a matched request."""
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--request", "create a PR"],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
        )
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert data["matched"] is True
        assert data["skill"] == "pr-workflow"

    @pytest.mark.slow
    def test_cli_fallthrough(self) -> None:
        """CLI returns valid JSON for a fallthrough request."""
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--request", "what is the meaning of life"],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
        )
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert data["matched"] is False

    @pytest.mark.slow
    def test_cli_compact_json(self) -> None:
        """--json-compact outputs single-line JSON."""
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--request", "create a PR", "--json-compact"],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
        )
        assert result.returncode == 0
        lines = result.stdout.strip().split("\n")
        assert len(lines) == 1

    @pytest.mark.slow
    def test_cli_missing_request_fails(self) -> None:
        """Missing --request arg fails."""
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
        )
        assert result.returncode != 0


# Local index merge semantics live in test_routing_index_merge.py: all three
# scripts import the same routing_index_merge.load_index_items, and that file
# asserts the identity plus the merge rules once.


# ---------------------------------------------------------------------------
# Pipeline FORCE-route tests (regression: pre-route reads pipelines too)
# ---------------------------------------------------------------------------


class TestPipelineForceRoute:
    """FORCE pipelines get the same deterministic guard as FORCE skills.

    Regression test for the asymmetry where pre-route.py read skills only,
    leaving 4 FORCE pipelines (de-ai-pipeline, pr-pipeline,
    skill-creation-pipeline, and the legacy voice pipeline) with no deterministic idiom guard.
    """

    def test_voice_article_does_not_match_removed_pipeline(self, pre_route, real_entries) -> None:
        """The legacy voice pipeline was consolidated into writing; 'write an article' falls through or matches writing."""
        result = pre_route.route("write an article about kubernetes in my voice", entries=real_entries)
        # The legacy voice pipeline no longer exists after skill consolidation
        assert "voice" not in (result.get("pipeline") or "")

    def test_de_ai_matches_pipeline(self, pre_route, real_entries) -> None:
        """'de-ai these docs' matches de-ai-pipeline."""
        result = pre_route.route("de-ai these docs", entries=real_entries)
        assert result["matched"] is True
        assert result.get("pipeline") == "de-ai-pipeline"

    def test_skill_creation_pipeline_matches(self, pre_route, real_entries) -> None:
        """'create a new skill formally with gates' matches skill-creation-pipeline."""
        result = pre_route.route("create a new skill formally with gates", entries=real_entries)
        assert result["matched"] is True
        assert result.get("pipeline") == "skill-creation-pipeline"

    @pytest.mark.parametrize(
        "query",
        [
            "send my manuscript for review",
            "submit my research paper",
        ],
    )
    def test_pr_pipeline_inherits_pr_workflow_guards(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result.get("pipeline") != "pr-pipeline", result

    @pytest.mark.parametrize("query", ["send my commits for review", "open PR"])
    def test_pr_pipeline_guard_keeps_real_git_intent(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result.get("pipeline") == "pr-pipeline", result

    @pytest.mark.parametrize(
        "query",
        [
            "address review comments on an upstream PR in a repo I don't own",
            "implement the fixes on these open PRs in someone else's repo",
            "fix the Copilot comments on my upstream PR",
            "run the pr fix loop on these PRs",
            "fix review feedback on my upstream pull request",
            # The PR lives on the upstream repo, opened from the user's fork:
            # still a PR in a repo the user does not own.
            "fix the lint failure on the upstream PR i opened from my fork",
        ],
    )
    def test_pr_fix_loop_matches_fix_work_on_foreign_prs(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result["matched"] is True, result
        assert result.get("pipeline") == "pr-fix-loop", result

    @pytest.mark.parametrize(
        "query",
        [
            "summarize the upstream PR",
            "review this upstream PR for me",
            "push back against the upstream PR fix",
            # Read-only or meta requests about the pipeline itself.
            "explain how the pr fix loop works",
            "what does the pr fix loop pipeline do",
            "update the docs for the pr fix loop pipeline",
            # Porting upstream changes into the user's own repo.
            "apply upstream PR changes to my fork",
            "implement what upstream PR 42 does in our repo",
            # A repo under the user's own GitHub account is never foreign.
            "fix the failing test in the upstream PR in example-user/tools",
            # No foreign-repo signal at all.
            "fix the failing test in my PR",
            "fix the failing test in my PR in example-user/tools",
            "update my branch from upstream and resolve the conflicts",
        ],
    )
    def test_pr_fix_loop_needs_a_change_verb(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result.get("pipeline") != "pr-fix-loop", result

    def test_pr_fix_loop_without_own_account_treats_the_repo_as_foreign(
        self, pre_route, real_entries, monkeypatch
    ) -> None:
        """With no configured account, a repo name is no own-repo signal."""
        query = "fix the failing test in the upstream PR in example-user/tools"
        monkeypatch.setenv("VEXJOY_GH_ACCOUNT", "someone-else")
        assert pre_route.route(query, entries=real_entries).get("pipeline") == "pr-fix-loop"
        monkeypatch.setattr(pre_route, "_own_account_phrases", list)
        assert pre_route.route(query, entries=real_entries).get("pipeline") == "pr-fix-loop"

    def test_fallthrough_has_pipeline_none(self, pre_route, real_entries) -> None:
        """Fallthrough results include pipeline: None."""
        result = pre_route.route("tell me about quantum physics", entries=real_entries)
        assert result.get("pipeline") is None

    def test_skill_only_match_has_pipeline_none(self, pre_route, real_entries) -> None:
        """A match on a skill-only force-route (no pipeline counterpart) has pipeline: None."""
        result = pre_route.route("configure my fish shell", entries=real_entries)
        assert result["matched"] is True
        assert result["skill"] == "deploy"
        assert result.get("pipeline") is None


class TestSeparatorEquivalence:
    """A hyphen or underscore between trigger words counts as a space."""

    @pytest.mark.parametrize(
        ("query", "expected_skill"),
        [
            ("create-pr for auth fix", "pr-workflow"),
            ("create_pr for auth fix", "pr-workflow"),
            ("git-push my branch", "pr-workflow"),
            ("git_push my branch", "pr-workflow"),
            ("codex-exec this check", "codex"),
            ("codex_exec this check", "codex"),
        ],
    )
    def test_hyphen_underscore_matches_force_route(
        self, pre_route, real_entries, query: str, expected_skill: str
    ) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result["matched"] is True, result
        assert result["skill"] == expected_skill
        assert result["match_type"] == "force_route"

    def test_spaced_form_still_matches(self, pre_route, real_entries) -> None:
        result = pre_route.route("create pr for auth fix", entries=real_entries)
        assert result["skill"] == "pr-workflow"
        assert result["match_type"] == "force_route"

    @pytest.mark.parametrize(
        ("query", "skill"),
        [("push back on this design", "pr-workflow"), ("fish for bugs", "deploy")],
    )
    def test_idioms_do_not_match(self, pre_route, real_entries, query: str, skill: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result.get("skill") != skill, result


class TestGameTrailerRoute:
    """game-dev and game-trailer rely on semantic routing; the make-game guard stays intact."""

    @pytest.mark.parametrize(
        "query",
        [
            "make a game trailer",
            "cut a trailer for my game",
            "edit the trailer for road to aew",
            "I need a trailer cut of the new build",
            "make me a trailer for my game",
            "make a game",
            "make game levels",
        ],
    )
    def test_game_requests_fall_through_to_semantic_routing(self, pre_route, real_entries, query: str) -> None:
        result = pre_route.route(query, entries=real_entries)
        assert result["matched"] is False, result
        assert result["match_type"] == "fallthrough"

    def test_make_game_guard_blocks_only_trailer_requests(self, pre_route) -> None:
        synthetic = [
            {
                "name": "game-dev",
                "type": "skill",
                "triggers": ["make game"],
                "agent": None,
                "force_route": True,
            }
        ]
        table = pre_route.build_match_table(synthetic)
        make_game = next(e for e in table if e.name == "game-dev" and e.trigger == "make game")
        launch = "make a game launch video"
        trailer = "make a game trailer"
        assert pre_route._is_semantically_guarded("game-dev", launch, "make game", make_game.pattern) is False
        assert pre_route._is_semantically_guarded("game-dev", trailer, "make game", make_game.pattern) is True


class TestForcePipelineOverSuggestSkill:
    def test_prefers_high_confidence_pipeline_over_suggest_only_skill(self, pre_route) -> None:
        synthetic = [
            {
                "name": "weak-skill",
                "type": "skill",
                "triggers": ["audit notes"],
                "agent": None,
                "force_route": False,
            },
            {
                "name": "release-pipe",
                "type": "pipeline",
                "triggers": ["run release pipeline"],
                "agent": "general-purpose",
                "force_route": True,
            },
        ]
        result = pre_route.route("please audit notes and run release pipeline", entries=synthetic)
        assert result["matched"] is True
        assert result["pipeline"] == "release-pipe"
        assert result["confidence"] == "high"
        assert result["match_type"] == "force_route"

    def test_high_confidence_skill_still_takes_top_alongside_pipeline(self, pre_route) -> None:
        synthetic = [
            {
                "name": "strong-skill",
                "type": "skill",
                "triggers": ["audit notes"],
                "agent": None,
                "force_route": True,
            },
            {
                "name": "release-pipe",
                "type": "pipeline",
                "triggers": ["run release pipeline"],
                "agent": "general-purpose",
                "force_route": True,
            },
        ]
        result = pre_route.route("please audit notes and run release pipeline", entries=synthetic)
        assert result["matched"] is True
        assert result["skill"] == "strong-skill"
        assert result["pipeline"] == "release-pipe"
        assert result["confidence"] == "high"

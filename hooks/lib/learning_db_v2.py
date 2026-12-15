#!/usr/bin/env python3
"""
Learning Database v2 — Unified cross-session knowledge store.

Replaces both patterns.db (error-learner) and retro L2 markdown files
with a single SQLite database at ~/.claude/learning/learning.db.

All hooks and scripts use this interface to record and query learnings.
Designed for <50ms query performance with indexed columns.

Design Principles:
- Single source of truth for all learned knowledge
- Record liberally, inject conservatively (confidence thresholds)
- Automatic table creation and migration
- WAL mode for concurrent session reads
- Graceful degradation on errors
"""

import hashlib
import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hook_utils import append_hook_debug_log, ensure_owner_only_file

# ─── Configuration ─────────────────────────────────────────────

_DEFAULT_DB_DIR = Path.home() / ".claude" / "learning"

_CURRENT_SCHEMA_VERSION = 19

CATEGORY_DEFAULTS = {
    "error": 0.55,
    "pivot": 0.60,
    "review": 0.70,
    "design": 0.65,
    "debug": 0.60,
    "gotcha": 0.70,
    "effectiveness": 0.50,
    "misroute": 0.80,
}

VALID_CATEGORIES = set(CATEGORY_DEFAULTS.keys())

# Confidence floor for injecting a learning into context. Nothing in this repo
# reads it now: the learning injectors, the confidence-decay.py Stop hook, and
# hooks/tests/test_injection_floor.py were retired with the learning-capture
# loop (97a8fc91). decay_confidence() below still lowers confidence, for
# routing rows only.
#
# INVARIANT if an injector returns: the floor must sit strictly below the
# lowest birth confidence in CATEGORY_DEFAULTS for any injectable category
# (error, at 0.55, is the lowest today). Confidence rose only for learnings
# that got injected, so a floor at or above birth confidence is a one-way
# ratchet -- a new learning never injects, never gets boosted, never crosses
# the floor -- while decay keeps pulling it down. A 0.70 floor against a 0.55
# birth confidence starved the injectable pool to 3 rows.
#
# 0.5 also absorbs float drift: decay stores 0.55 - 0.05 as 0.5499999999999999,
# strictly below a naive 0.55 floor.
INJECTION_MIN_CONFIDENCE = 0.5


# ─── Database Connection ───────────────────────────────────────


def get_db_dir() -> Path:
    """Return the learning database directory, honoring CLAUDE_LEARNING_DIR.

    Public API for callers that need the directory path (e.g. to locate
    sibling files like route-events.jsonl). Keeps ADR-122 chmod hardening
    in get_db_path() which calls this.
    """
    env_dir = os.environ.get("CLAUDE_LEARNING_DIR")
    if env_dir:
        return Path(env_dir)
    return _DEFAULT_DB_DIR


def get_db_path() -> Path:
    db_dir = get_db_dir()
    db_dir.mkdir(parents=True, exist_ok=True)
    # Harden directory permissions (ADR-122)
    try:
        os.chmod(db_dir, 0o700)
    except OSError:
        pass
    return db_dir / "learning.db"


@contextmanager
def get_connection():
    db_path = get_db_path()
    # Create the file 0600 before SQLite opens it (SQLite gives -wal/-shm the
    # database's mode), so it is never briefly group- or world-readable.
    ensure_owner_only_file(db_path)
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _immediate_transaction(conn: sqlite3.Connection):
    """Run a read-modify-write block inside an explicit BEGIN IMMEDIATE transaction.

    Temporarily disables Python sqlite3's implicit transaction handling so
    ``BEGIN IMMEDIATE`` never collides with an auto-started transaction across
    Python versions, and commits/rolls back deterministically.
    """
    prev_isolation = conn.isolation_level
    conn.isolation_level = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        if conn.in_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.isolation_level = prev_isolation


_initialized = False


def _run_migrations(conn: sqlite3.Connection) -> None:
    """Run pending schema migrations based on PRAGMA user_version."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]

    if current < 1:
        # v0 -> v1: Initial version tracking
        conn.execute("PRAGMA user_version = 1")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) VALUES (1, 'initial version tracking')"
        )

    if current < 2:
        # v1 -> v2: Add graduation_proposed_at column (moved from knowledge-graduation-proposer.py)
        try:
            conn.execute("ALTER TABLE learnings ADD COLUMN graduation_proposed_at TEXT")
        except sqlite3.OperationalError:
            pass  # Column already exists from old ad-hoc migration
        conn.execute("PRAGMA user_version = 2")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (2, 'add graduation_proposed_at column to learnings')"
        )

    if current < 3:
        # v2 -> v3: Add performance indexes for timestamp range queries and ROI cohort scans
        for ddl in (
            "CREATE INDEX IF NOT EXISTS idx_learnings_last_seen ON learnings(last_seen)",
            "CREATE INDEX IF NOT EXISTS idx_learnings_first_seen ON learnings(first_seen)",
            "CREATE INDEX IF NOT EXISTS idx_sessions_start_time ON sessions(start_time)",
            "CREATE INDEX IF NOT EXISTS idx_activations_timestamp ON activations(timestamp)",
            "CREATE INDEX IF NOT EXISTS idx_session_stats_had_retro ON session_stats(had_retro_knowledge)",
            "CREATE INDEX IF NOT EXISTS idx_session_stats_created_at ON session_stats(created_at)",
        ):
            try:
                conn.execute(ddl)
            except sqlite3.OperationalError:
                pass  # Index already exists
        conn.execute("PRAGMA user_version = 3")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (3, 'add timestamp and cohort indexes for query performance')"
        )

    if current < 4:
        # v3 -> v4: Add instruction_compliance table for per-observation tracking
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS instruction_compliance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                instruction_id TEXT NOT NULL,
                compliant BOOLEAN NOT NULL,
                session_id TEXT,
                timestamp TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ic_instruction_id ON instruction_compliance(instruction_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ic_timestamp ON instruction_compliance(timestamp)")
        conn.execute("PRAGMA user_version = 4")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (4, 'add instruction_compliance table for per-observation tracking')"
        )

    if current < 5:
        # v4 -> v5: append-only per-run telemetry envelope (ADR: learning-telemetry-envelope).
        # Same DDL a fresh DB gets from _SCHEMA; idempotent IF NOT EXISTS. Old rows untouched.
        conn.executescript(_TELEMETRY_DDL)
        conn.execute("PRAGMA user_version = 5")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (5, 'add telemetry_runs table for per-run envelope')"
        )

    if current < 6:
        # v5 -> v6: per-route outcome-basis counters (ADR: silent-failure-outcome-quality).
        # Same DDL a fresh DB gets from _SCHEMA; idempotent IF NOT EXISTS. Old rows untouched.
        conn.executescript(_BASIS_DDL)
        conn.execute("PRAGMA user_version = 6")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (6, 'add routing_outcome_basis table for outcome-basis counters')"
        )

    if current < 7:
        # v6 -> v7: local agent evidence read model for queryable sessions,
        # hook events, and route decisions. Additive and idempotent.
        conn.executescript(_EVIDENCE_DDL)
        conn.execute("PRAGMA user_version = 7")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (7, 'add agent evidence event and route decision tables')"
        )

    if current < 8:
        # v7 -> v8: carry the router's ` pipeline=<name>` marker token. The
        # column may already exist from an ad-hoc ALTER on a live DB; the
        # duplicate-column error is the expected no-op there.
        try:
            conn.execute("ALTER TABLE evidence_route_decisions ADD COLUMN pipeline TEXT")
        except sqlite3.OperationalError:
            pass  # column already present
        conn.execute("PRAGMA user_version = 8")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (8, 'add pipeline column to evidence_route_decisions')"
        )

    if current < 9:
        # v8 -> v9: record whether the observed dispatch was expected to carry
        # the directive at all. Historical rows stay NULL — an unknown
        # population, never folded into either bucket. The column may already
        # exist from an ad-hoc ALTER on a live DB; the duplicate-column error is
        # the expected no-op there.
        try:
            conn.execute("ALTER TABLE instruction_compliance ADD COLUMN directive_expected BOOLEAN")
        except sqlite3.OperationalError:
            pass  # column already present
        conn.execute("PRAGMA user_version = 9")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (9, 'add directive_expected column to instruction_compliance')"
        )

    if current < 10:
        # v9 -> v10: handoff-completeness telemetry. spec_score counts the
        # task-spec labels a [do-route] prompt carries (0-7), spec_missing
        # names the absent ones, prompt_chars is the prompt length. Rows from
        # non-/do dispatches and rows older than this migration stay NULL
        # ("before measurement"). Each column may already exist from an ad-hoc
        # ALTER on a live DB; the duplicate-column error is the expected no-op.
        for ddl in (
            "ALTER TABLE evidence_route_decisions ADD COLUMN spec_score INTEGER",
            "ALTER TABLE evidence_route_decisions ADD COLUMN spec_missing TEXT",
            "ALTER TABLE evidence_route_decisions ADD COLUMN prompt_chars INTEGER",
        ):
            try:
                conn.execute(ddl)
            except sqlite3.OperationalError:
                pass  # column already present
        conn.execute("PRAGMA user_version = 10")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (10, 'add spec_score, spec_missing, prompt_chars columns to evidence_route_decisions')"
        )

    if current < 11:
        # v10 -> v11: compaction evidence. compaction_events holds one row per
        # compaction claim or record (plugin, PreCompact hook, or the engine's
        # own compact_boundary transcript row); session_usage samples the
        # context window each turn. Same DDL a fresh DB gets from _SCHEMA.
        conn.executescript(_COMPACTION_DDL)
        conn.execute("PRAGMA user_version = 11")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (11, 'add compaction_events and session_usage tables')"
        )

    if current < 12:
        # v11 -> v12: jev_calls, one row per Jev API call from jev_router_common.call_jev.
        conn.executescript(_JEV_CALLS_DDL)
        conn.execute("PRAGMA user_version = 12")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (12, 'add jev_calls per-script call telemetry')"
        )

    if current < 13:
        # v12 -> v13: harness_runs, one row per Jev harness variant trial.
        conn.executescript(_HARNESS_RUNS_DDL)
        conn.execute("PRAGMA user_version = 13")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (13, 'add harness_runs table for jev improvement loop telemetry')"
        )

    if current < 14:
        # v13 -> v14: add payload_hash, answers_json, cached to jev_calls.
        for ddl in (
            "ALTER TABLE jev_calls ADD COLUMN payload_hash TEXT",
            "ALTER TABLE jev_calls ADD COLUMN answers_json TEXT",
            "ALTER TABLE jev_calls ADD COLUMN cached INTEGER",
        ):
            try:
                conn.execute(ddl)
            except sqlite3.OperationalError:
                pass  # column already present
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jev_calls_payload_hash ON jev_calls(payload_hash)")
        conn.execute("PRAGMA user_version = 14")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (14, 'add payload_hash, answers_json, cached columns to jev_calls')"
        )

    if current < 15:
        # v14 -> v15: one privacy-bounded receipt per /d intent-alignment
        # judgment. Request and proposed-intent text are represented by hashes.
        conn.executescript(_JEV_INTENT_ALIGNMENTS_DDL)
        conn.execute("PRAGMA user_version = 15")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (15, 'add Jev intent-alignment telemetry')"
        )

    if current < 16:
        conn.execute("PRAGMA user_version = 16")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (16, 'add executing agent model and effort to intent alignment telemetry')"
        )

    if current < 17:
        # v16 -> v17: Reconcile development-era v15 databases whose table predates
        # the final receipt shape, then bump to v17 so fresh hook processes can
        # fast-path init_db() without re-running _SCHEMA DDL or PRAGMA table_info.
        intent_columns = {row[1] for row in conn.execute("PRAGMA table_info(jev_intent_alignments)").fetchall()}
        for column, sql_type in (
            ("questions_version", "TEXT"),
            ("agent_model", "TEXT"),
            ("agent_effort", "TEXT"),
            ("agent_runtime", "TEXT"),
        ):
            if column not in intent_columns:
                conn.execute(f"ALTER TABLE jev_intent_alignments ADD COLUMN {column} {sql_type}")
        conn.execute("PRAGMA user_version = 17")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (17, 'reconcile intent alignment columns and enable init_db fast path')"
        )

    if current < 18:
        # v17 -> v18: Jev model-routing signals and eval outcomes telemetry.
        conn.executescript(_JEV_MODEL_ROUTING_SIGNALS_DDL)
        conn.executescript(_JEV_EVAL_OUTCOMES_DDL)
        conn.execute("PRAGMA user_version = 18")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (18, 'add jev_model_routing_signals and jev_eval_outcomes tables')"
        )

    if current < 19:
        # v18 -> v19: efficiency columns on telemetry_runs (scripts/lib/efficiency.py).
        # Nullable and additive: rows written before v19 read back with NULLs.
        telemetry_columns = {row[1] for row in conn.execute("PRAGMA table_info(telemetry_runs)").fetchall()}
        for column, sql_type in _TELEMETRY_EFFICIENCY_COLUMNS:
            if column not in telemetry_columns:
                conn.execute(f"ALTER TABLE telemetry_runs ADD COLUMN {column} {sql_type}")
        conn.execute("PRAGMA user_version = 19")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, description) "
            "VALUES (19, 'add efficiency columns to telemetry_runs')"
        )

    conn.commit()


def init_db():
    global _initialized
    if _initialized:
        return
    db_path = get_db_path()
    db_existed = db_path.exists() and db_path.stat().st_size > 0
    with get_connection() as conn:
        # Read version before migrations so _migrate_fts knows if triggers were active
        pre_migration_version = conn.execute("PRAGMA user_version").fetchone()[0]
        if db_existed and pre_migration_version == _CURRENT_SCHEMA_VERSION:
            _initialized = True
            return
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(_SCHEMA)
        _run_migrations(conn)
    _migrate_fts(pre_migration_version)
    # Harden DB file permissions after creation (ADR-122)
    try:
        os.chmod(db_path, 0o600)
    except OSError:
        pass
    _initialized = True


def _migrate_fts(pre_migration_version: int = 0) -> None:
    """Rebuild the FTS5 inverted index from the learnings table.

    Called once from init_db() on each process start. The 'rebuild'
    command re-reads all content from the learnings table and
    reconstructs the inverted index. This is necessary for databases
    that predate the FTS5 schema -- the content-sync FTS5 table
    reports COUNT(*) from the content table even when the inverted
    index is empty, so we always rebuild on first init.

    Rebuild is idempotent and fast (<100ms for hundreds of rows).

    Args:
        pre_migration_version: The user_version before migrations ran. If >= 1,
            FTS triggers were active from table creation so the inverted index
            is already current and the expensive rebuild can be skipped.
    """
    if pre_migration_version >= 1:
        # Triggers have maintained the FTS index since the DB was first created
        return

    with get_connection() as conn:
        try:
            main_count = conn.execute("SELECT COUNT(*) FROM learnings").fetchone()[0]
        except sqlite3.OperationalError:
            return  # Table doesn't exist yet

        if main_count > 0:
            try:
                conn.execute("INSERT INTO learnings_fts(learnings_fts) VALUES('rebuild')")
                conn.commit()
            except sqlite3.OperationalError:
                pass  # FTS table doesn't exist yet


# Append-only per-run telemetry envelope (schema v5). Defined standalone so the
# v4->v5 migration block can run the identical DDL an existing DB never got from
# _SCHEMA. A fresh DB gets the same table from _SCHEMA below; both are idempotent
# (IF NOT EXISTS). See ADR: learning-telemetry-envelope.
_TELEMETRY_DDL = """
CREATE TABLE IF NOT EXISTS telemetry_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL,
    batch_id      TEXT,
    topic         TEXT NOT NULL,
    key           TEXT NOT NULL,
    session_id    TEXT,
    git_sha       TEXT,
    model_id      TEXT,
    skill_version TEXT,
    token_count   INTEGER,
    wall_clock_ms INTEGER,
    tool_errors   INTEGER DEFAULT 0,
    recorded_at   TEXT NOT NULL DEFAULT (datetime('now')),
    source        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_telemetry_recorded_at ON telemetry_runs(recorded_at);
CREATE INDEX IF NOT EXISTS idx_telemetry_git_sha ON telemetry_runs(git_sha);
CREATE INDEX IF NOT EXISTS idx_telemetry_topic_key ON telemetry_runs(topic, key);
CREATE INDEX IF NOT EXISTS idx_telemetry_batch ON telemetry_runs(batch_id);
"""


# Efficiency columns added to telemetry_runs in schema v19. Written by
# scripts/efficiency-report.py --record; NULL means the runtime did not report it.
_TELEMETRY_EFFICIENCY_COLUMNS = (
    ("turn_count", "INTEGER"),
    ("tool_call_count", "INTEGER"),
    ("input_tokens", "INTEGER"),
    ("output_tokens", "INTEGER"),
    ("cache_read_tokens", "INTEGER"),
    ("cache_read_ratio", "REAL"),
    ("changed_files", "INTEGER"),
    ("cost_usd", "REAL"),
    ("runtime", "TEXT"),
)


# Per-route outcome-basis counters (schema v6). Labels each finalized routing
# outcome by its evidence basis so route-health can report the silent-success
# share. Additive and idempotent; same DDL a fresh DB gets from _SCHEMA and the
# v5->v6 migration runs on an existing DB. See ADR: silent-failure-outcome-quality.
_BASIS_DDL = """
CREATE TABLE IF NOT EXISTS routing_outcome_basis (
    key   TEXT NOT NULL,
    basis TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (key, basis)
);
"""


_EVIDENCE_DDL = """
CREATE TABLE IF NOT EXISTS evidence_sessions (
    session_id    TEXT PRIMARY KEY,
    project_path  TEXT,
    started_at    TEXT NOT NULL DEFAULT (datetime('now')),
    last_seen_at  TEXT NOT NULL DEFAULT (datetime('now')),
    summary       TEXT
);

CREATE TABLE IF NOT EXISTS evidence_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      TEXT NOT NULL UNIQUE,
    session_id    TEXT,
    ts            TEXT NOT NULL DEFAULT (datetime('now')),
    event_type    TEXT NOT NULL,
    source        TEXT NOT NULL,
    agent         TEXT,
    skill         TEXT,
    tool_name     TEXT,
    route_key     TEXT,
    action        TEXT,
    target        TEXT,
    target_hash   TEXT,
    success       INTEGER,
    error         TEXT,
    model         TEXT,
    tokens        INTEGER,
    metadata      TEXT
);

CREATE INDEX IF NOT EXISTS idx_evidence_events_ts ON evidence_events(ts);
CREATE INDEX IF NOT EXISTS idx_evidence_events_session ON evidence_events(session_id);
CREATE INDEX IF NOT EXISTS idx_evidence_events_type ON evidence_events(event_type);
CREATE INDEX IF NOT EXISTS idx_evidence_events_route ON evidence_events(route_key);
CREATE INDEX IF NOT EXISTS idx_evidence_events_agent_skill ON evidence_events(agent, skill);
CREATE INDEX IF NOT EXISTS idx_evidence_events_target_hash ON evidence_events(target_hash);
CREATE INDEX IF NOT EXISTS idx_evidence_events_success ON evidence_events(success);

CREATE VIRTUAL TABLE IF NOT EXISTS evidence_events_fts USING fts5(
    event_type,
    source,
    agent,
    skill,
    tool_name,
    route_key,
    action,
    target,
    error,
    metadata,
    content='evidence_events',
    content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS evidence_events_ai AFTER INSERT ON evidence_events BEGIN
    INSERT INTO evidence_events_fts(
        rowid, event_type, source, agent, skill, tool_name, route_key, action, target, error, metadata
    )
    VALUES (
        new.id, new.event_type, new.source, new.agent, new.skill, new.tool_name, new.route_key,
        new.action, new.target, new.error, new.metadata
    );
END;

CREATE TRIGGER IF NOT EXISTS evidence_events_ad AFTER DELETE ON evidence_events BEGIN
    INSERT INTO evidence_events_fts(
        evidence_events_fts, rowid, event_type, source, agent, skill, tool_name, route_key,
        action, target, error, metadata
    )
    VALUES (
        'delete', old.id, old.event_type, old.source, old.agent, old.skill, old.tool_name, old.route_key,
        old.action, old.target, old.error, old.metadata
    );
END;

CREATE TRIGGER IF NOT EXISTS evidence_events_au AFTER UPDATE ON evidence_events BEGIN
    INSERT INTO evidence_events_fts(
        evidence_events_fts, rowid, event_type, source, agent, skill, tool_name, route_key,
        action, target, error, metadata
    )
    VALUES (
        'delete', old.id, old.event_type, old.source, old.agent, old.skill, old.tool_name, old.route_key,
        old.action, old.target, old.error, old.metadata
    );
    INSERT INTO evidence_events_fts(
        rowid, event_type, source, agent, skill, tool_name, route_key, action, target, error, metadata
    )
    VALUES (
        new.id, new.event_type, new.source, new.agent, new.skill, new.tool_name, new.route_key,
        new.action, new.target, new.error, new.metadata
    );
END;

CREATE TABLE IF NOT EXISTS evidence_route_decisions (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id          TEXT NOT NULL UNIQUE,
    session_id           TEXT,
    route_key            TEXT NOT NULL,
    agent                TEXT NOT NULL,
    skill                TEXT,
    complexity           TEXT,
    model                TEXT,
    action               TEXT,
    health               REAL,
    n                    INTEGER,
    failure              INTEGER DEFAULT 0,
    gate_inputs_present  INTEGER DEFAULT 0,
    outcome              TEXT,
    outcome_basis        TEXT,
    request_snippet      TEXT,
    stack                TEXT,
    pipeline             TEXT,
    alternates           TEXT,
    spec_score           INTEGER,
    spec_missing         TEXT,
    prompt_chars         INTEGER,
    created_at           TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at           TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_evidence_route_key ON evidence_route_decisions(route_key);
CREATE INDEX IF NOT EXISTS idx_evidence_route_session ON evidence_route_decisions(session_id);
CREATE INDEX IF NOT EXISTS idx_evidence_route_created ON evidence_route_decisions(created_at);
CREATE INDEX IF NOT EXISTS idx_evidence_route_outcome ON evidence_route_decisions(outcome);
"""


_JEV_CALLS_DDL = """
CREATE TABLE IF NOT EXISTS jev_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    script TEXT NOT NULL,
    session_id TEXT,
    ok INTEGER NOT NULL,
    latency_ms REAL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    n_questions INTEGER,
    n_redacted INTEGER,
    error TEXT,
    payload_hash TEXT,
    answers_json TEXT,
    cached INTEGER
);
CREATE INDEX IF NOT EXISTS idx_jev_calls_script_ts ON jev_calls(script, ts);
CREATE INDEX IF NOT EXISTS idx_jev_calls_payload_hash ON jev_calls(payload_hash);
"""

_JEV_INTENT_ALIGNMENTS_DDL = """
CREATE TABLE IF NOT EXISTS jev_intent_alignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    session_id TEXT,
    phase TEXT NOT NULL,
    transport TEXT NOT NULL,
    model TEXT,
    agent_model TEXT,
    agent_effort TEXT,
    agent_runtime TEXT,
    alignment TEXT NOT NULL,
    materially_differs INTEGER,
    route_mismatch INTEGER,
    clarification_needed INTEGER,
    questions_version TEXT,
    issues_json TEXT,
    scores_json TEXT,
    request_hash TEXT,
    proposed_intent_hash TEXT,
    latency_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_jev_intent_alignment_ts ON jev_intent_alignments(ts);
CREATE INDEX IF NOT EXISTS idx_jev_intent_alignment_model ON jev_intent_alignments(model, transport);
"""

_JEV_MODEL_ROUTING_SIGNALS_DDL = """
CREATE TABLE IF NOT EXISTS jev_model_routing_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    session_id TEXT,
    turn_index INTEGER,
    transport TEXT NOT NULL,
    model TEXT,
    questions_version TEXT,
    task_type TEXT,
    task_type_confidence REAL,
    task_type_margin REAL,
    open_endedness_score REAL,
    open_endedness_level INTEGER,
    open_endedness_label TEXT,
    task_shift_score REAL,
    task_shift_level INTEGER,
    task_shift_label TEXT,
    recommended_policy TEXT,
    recommended_model TEXT,
    recommended_effort TEXT,
    suggest_reroute INTEGER,
    status TEXT NOT NULL,
    scores_json TEXT,
    request_hash TEXT,
    prev_request_hash TEXT,
    latency_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_jev_mr_ts ON jev_model_routing_signals(ts);
CREATE INDEX IF NOT EXISTS idx_jev_mr_session ON jev_model_routing_signals(session_id, turn_index);
"""

_JEV_EVAL_OUTCOMES_DDL = """
CREATE TABLE IF NOT EXISTS jev_eval_outcomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    session_id TEXT,
    eval_source TEXT NOT NULL,
    case_id TEXT,
    router TEXT,
    agent_model TEXT,
    transport TEXT NOT NULL,
    model TEXT,
    questions_version TEXT,
    task_completion TEXT,
    task_completion_confidence REAL,
    task_completion_margin REAL,
    objective_veto INTEGER,
    user_sentiment TEXT,
    user_sentiment_confidence REAL,
    user_sentiment_margin REAL,
    status TEXT NOT NULL,
    scores_json TEXT,
    request_hash TEXT,
    followup_hash TEXT,
    latency_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_jev_eval_ts ON jev_eval_outcomes(ts);
CREATE INDEX IF NOT EXISTS idx_jev_eval_session ON jev_eval_outcomes(session_id);
CREATE INDEX IF NOT EXISTS idx_jev_eval_source ON jev_eval_outcomes(eval_source, router);
"""

_HARNESS_RUNS_DDL = """
CREATE TABLE IF NOT EXISTS harness_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    program TEXT NOT NULL,
    round INTEGER NOT NULL,
    lever TEXT NOT NULL,
    variant TEXT NOT NULL,
    metric_accuracy REAL,
    metric_brier REAL,
    metric_f1 REAL,
    kept INTEGER NOT NULL,
    reason TEXT,
    answer_distribution TEXT,
    dev_size INTEGER,
    test_size INTEGER,
    baseline_accuracy REAL,
    baseline_brier REAL,
    ts TEXT NOT NULL DEFAULT (datetime('now')),
    session_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_harness_runs_run_id ON harness_runs(run_id);
CREATE INDEX IF NOT EXISTS idx_harness_runs_program ON harness_runs(program);
CREATE INDEX IF NOT EXISTS idx_harness_runs_ts ON harness_runs(ts);
"""

_COMPACTION_DDL = """
CREATE TABLE IF NOT EXISTS compaction_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    source TEXT NOT NULL,
    trigger TEXT,
    engine TEXT,
    agent_id TEXT,
    messages_before INTEGER,
    messages_after INTEGER,
    tokens_before INTEGER,
    tokens_after INTEGER,
    reduction_ratio REAL,
    dropped_calls INTEGER,
    truncated_results INTEGER,
    pinned INTEGER,
    prefiltered INTEGER,
    jev_judged INTEGER,
    jev_api_calls INTEGER,
    latency_ms INTEGER,
    duration_ms INTEGER,
    note TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    UNIQUE(session_id, ts, source)
);

CREATE INDEX IF NOT EXISTS idx_compaction_session ON compaction_events(session_id);
CREATE INDEX IF NOT EXISTS idx_compaction_ts ON compaction_events(ts);
CREATE INDEX IF NOT EXISTS idx_compaction_source ON compaction_events(source);

CREATE TABLE IF NOT EXISTS session_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    phase TEXT NOT NULL,
    turn INTEGER,
    context_tokens INTEGER,
    context_window INTEGER,
    context_percent REAL,
    cost_usd REAL,
    created_at TEXT DEFAULT (datetime('now')),
    UNIQUE(session_id, ts, phase)
);

CREATE INDEX IF NOT EXISTS idx_session_usage_session ON session_usage(session_id);
CREATE INDEX IF NOT EXISTS idx_session_usage_ts ON session_usage(ts);
"""

_SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS learnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    category TEXT NOT NULL,
    confidence REAL DEFAULT 0.5,
    tags TEXT,
    source TEXT NOT NULL,
    source_detail TEXT,
    project_path TEXT,
    session_id TEXT,
    observation_count INTEGER DEFAULT 1,
    success_count INTEGER DEFAULT 0,
    failure_count INTEGER DEFAULT 0,
    first_seen TEXT DEFAULT (datetime('now')),
    last_seen TEXT DEFAULT (datetime('now')),
    graduated_to TEXT,
    error_signature TEXT,
    error_type TEXT,
    fix_type TEXT,
    fix_action TEXT,
    UNIQUE(topic, key)
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT UNIQUE NOT NULL,
    start_time TEXT,
    end_time TEXT,
    project_path TEXT,
    files_modified INTEGER DEFAULT 0,
    tools_used INTEGER DEFAULT 0,
    errors_encountered INTEGER DEFAULT 0,
    errors_resolved INTEGER DEFAULT 0,
    learnings_captured INTEGER DEFAULT 0,
    summary TEXT
);

CREATE INDEX IF NOT EXISTS idx_learnings_topic ON learnings(topic);
CREATE INDEX IF NOT EXISTS idx_learnings_category ON learnings(category);
CREATE INDEX IF NOT EXISTS idx_learnings_confidence ON learnings(confidence);
CREATE INDEX IF NOT EXISTS idx_learnings_tags ON learnings(tags);
CREATE INDEX IF NOT EXISTS idx_learnings_project ON learnings(project_path);
CREATE INDEX IF NOT EXISTS idx_learnings_graduated ON learnings(graduated_to);
CREATE INDEX IF NOT EXISTS idx_learnings_error_sig ON learnings(error_signature);
CREATE INDEX IF NOT EXISTS idx_learnings_last_seen ON learnings(last_seen);
CREATE INDEX IF NOT EXISTS idx_learnings_first_seen ON learnings(first_seen);
CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project_path);
CREATE INDEX IF NOT EXISTS idx_sessions_start_time ON sessions(start_time);

CREATE VIRTUAL TABLE IF NOT EXISTS learnings_fts USING fts5(
    topic,
    key,
    value,
    tags,
    content='learnings',
    content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TABLE IF NOT EXISTS activations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    key TEXT NOT NULL,
    session_id TEXT,
    timestamp TEXT DEFAULT (datetime('now')),
    outcome TEXT DEFAULT 'success'
);

CREATE TABLE IF NOT EXISTS session_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT UNIQUE NOT NULL,
    had_retro_knowledge INTEGER DEFAULT 0,
    failure_count INTEGER DEFAULT 0,
    waste_tokens INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_activations_topic_key ON activations(topic, key);
CREATE INDEX IF NOT EXISTS idx_activations_session ON activations(session_id);
CREATE INDEX IF NOT EXISTS idx_activations_timestamp ON activations(timestamp);
CREATE INDEX IF NOT EXISTS idx_session_stats_session ON session_stats(session_id);
CREATE INDEX IF NOT EXISTS idx_session_stats_had_retro ON session_stats(had_retro_knowledge);
CREATE INDEX IF NOT EXISTS idx_session_stats_created_at ON session_stats(created_at);

CREATE TRIGGER IF NOT EXISTS learnings_ai AFTER INSERT ON learnings BEGIN
    INSERT INTO learnings_fts(rowid, topic, key, value, tags)
    VALUES (new.id, new.topic, new.key, new.value, new.tags);
END;

CREATE TRIGGER IF NOT EXISTS learnings_ad AFTER DELETE ON learnings BEGIN
    INSERT INTO learnings_fts(learnings_fts, rowid, topic, key, value, tags)
    VALUES ('delete', old.id, old.topic, old.key, old.value, old.tags);
END;

CREATE TRIGGER IF NOT EXISTS learnings_au AFTER UPDATE ON learnings BEGIN
    INSERT INTO learnings_fts(learnings_fts, rowid, topic, key, value, tags)
    VALUES ('delete', old.id, old.topic, old.key, old.value, old.tags);
    INSERT INTO learnings_fts(rowid, topic, key, value, tags)
    VALUES (new.id, new.topic, new.key, new.value, new.tags);
END;

CREATE TABLE IF NOT EXISTS governance_events (
    id          TEXT PRIMARY KEY,
    session_id  TEXT,
    event_type  TEXT NOT NULL,
    tool_name   TEXT,
    hook_phase  TEXT,
    severity    TEXT,
    payload     TEXT,
    blocked     INTEGER DEFAULT 0,
    resolved_at TEXT,
    resolution  TEXT,
    created_at  TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_gov_session   ON governance_events(session_id);
CREATE INDEX IF NOT EXISTS idx_gov_type      ON governance_events(event_type);
CREATE INDEX IF NOT EXISTS idx_gov_severity  ON governance_events(severity);
CREATE INDEX IF NOT EXISTS idx_gov_created   ON governance_events(created_at);

CREATE TABLE IF NOT EXISTS instruction_compliance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instruction_id TEXT NOT NULL,
    compliant BOOLEAN NOT NULL,
    session_id TEXT,
    directive_expected BOOLEAN,
    timestamp TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_ic_instruction_id ON instruction_compliance(instruction_id);
CREATE INDEX IF NOT EXISTS idx_ic_timestamp ON instruction_compliance(timestamp);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT DEFAULT (datetime('now')),
    description TEXT
);
"""
    + _TELEMETRY_DDL
    + _BASIS_DDL
    + _EVIDENCE_DDL
    + _COMPACTION_DDL
    + _JEV_CALLS_DDL
    + _JEV_INTENT_ALIGNMENTS_DDL
    + _JEV_MODEL_ROUTING_SIGNALS_DDL
    + _JEV_EVAL_OUTCOMES_DDL
    + _HARNESS_RUNS_DDL
)


# ─── Injection Defense ────────────────────────────────────────


def sanitize_for_context(text: str) -> str:
    """Neutralize known injection patterns in text before agent context injection.

    Replaces role boundary tags and strips zero-width Unicode characters to prevent
    second-order prompt injection via stored learning database values.
    """
    if not text:
        return text
    # Neutralize role boundary tags (case-insensitive)
    for tag in ("system", "user", "assistant", "human"):
        text = re.sub(rf"<{tag}>", f"[{tag}]", text, flags=re.IGNORECASE)
        text = re.sub(rf"</{tag}>", f"[/{tag}]", text, flags=re.IGNORECASE)
    # Strip zero-width Unicode characters
    zero_width = "\u200b\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\ufeff"
    for ch in zero_width:
        text = text.replace(ch, "")
    return text


# ─── Core API ──────────────────────────────────────────────────


def record_learning(
    topic: str,
    key: str,
    value: str,
    category: str,
    *,
    confidence: float | None = None,
    tags: list[str] | None = None,
    source: str = "manual",
    source_detail: str | None = None,
    project_path: str | None = None,
    session_id: str | None = None,
    error_signature: str | None = None,
    error_type: str | None = None,
    fix_type: str | None = None,
    fix_action: str | None = None,
) -> dict:
    """Record or update a learning entry.

    If topic+key exists: increment observation_count, update last_seen,
    keep higher confidence, update value only if new is longer.
    """
    init_db()
    now = datetime.now(timezone.utc).isoformat()

    if confidence is None:
        confidence = CATEGORY_DEFAULTS.get(category, 0.5)

    tags_str = ",".join(tags) if tags else None

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO learnings
                (topic, key, value, category, confidence, tags,
                 source, source_detail, project_path, session_id,
                 first_seen, last_seen,
                 error_signature, error_type, fix_type, fix_action)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(topic, key) DO UPDATE SET
                value = CASE WHEN length(excluded.value) > length(value) THEN excluded.value ELSE value END,
                confidence = max(confidence, excluded.confidence),
                observation_count = observation_count + 1,
                last_seen = excluded.last_seen,
                source = excluded.source,
                source_detail = excluded.source_detail,
                tags = COALESCE(excluded.tags, tags),
                error_signature = COALESCE(excluded.error_signature, error_signature),
                error_type = COALESCE(excluded.error_type, error_type),
                fix_type = COALESCE(excluded.fix_type, fix_type),
                fix_action = COALESCE(excluded.fix_action, fix_action)
            """,
            (
                topic,
                key,
                value,
                category,
                confidence,
                tags_str,
                source,
                source_detail,
                project_path,
                session_id,
                now,
                now,
                error_signature,
                error_type,
                fix_type,
                fix_action,
            ),
        )
        conn.commit()

        row = conn.execute(
            "SELECT value, confidence, observation_count FROM learnings WHERE topic = ? AND key = ?",
            (topic, key),
        ).fetchone()
        is_new = row["observation_count"] == 1
        return {
            "topic": topic,
            "key": key,
            "value": row["value"],
            "category": category,
            "confidence": row["confidence"],
            "observation_count": row["observation_count"],
            "is_new": is_new,
        }


# ─── Rightsizing ROI accumulation (ADR: review-tier-roi) ──────
#
# The rightsizing:tier{N} row must yield a TRUE per-tier mean, not the last
# review's sample. record_learning's upsert keeps only the longest `value` and
# discards per-review numbers, so it cannot store a running mean. This function
# read-modify-writes running sums in the value envelope under one connection, so
# review-roi divides true sums by true counts. Findings-bearing and cost counts
# are tracked separately: a legacy (no-findings) review bumps `reviews` only,
# never the findings sums or denominator; a review with tokens "-" never enters
# the token sum. Atomic: SELECT + UPSERT share one connection and commit.

# Order is the stored value's field order; review-roi parses by name, not order.
_RIGHTSIZING_SUM_FIELDS = (
    "reviews",  # all banners at this tier (= observation_count)
    "sum_critical",
    "sum_high",
    "sum_medium",
    "n_findings",  # banners that carried findings= (findings denominator)
    "sum_tokens",
    "n_tokens",  # banners with a numeric tokens= (token denominator)
    "sum_wall_clock_s",
    "n_wall",  # banners with a numeric wall_clock_s=
)


def _parse_rightsizing_sums(value: str) -> dict[str, int]:
    """Read the running-sum envelope into ints; missing/non-numeric fields = 0."""
    sums = dict.fromkeys(_RIGHTSIZING_SUM_FIELDS, 0)
    for pair in (value or "").split(" | "):
        if ": " not in pair:
            continue
        k, v = pair.split(": ", 1)
        k = k.strip()
        if k in sums:
            try:
                sums[k] = int(float(v.strip()))
            except (ValueError, TypeError):
                pass
    return sums


def accumulate_rightsizing(
    tier: int,
    *,
    critical: int | None = None,
    high: int | None = None,
    medium: int | None = None,
    tokens: int | None = None,
    wall_clock_s: int | None = None,
    source: str = "hook:routing-decision-recorder",
    session_id: str | None = None,
    confidence: float | None = None,
) -> dict:
    """Add one rightsizing review to the tier's running sums. Atomic upsert.

    Pass None for an absent banner field. `critical/high/medium` are all-or-none:
    when all three are given it counts as a findings-bearing review (bumps
    n_findings and the severity sums); when all three are None it is a legacy
    composition-only review (bumps `reviews` alone). `tokens` / `wall_clock_s`
    each enter their own sum and denominator only when numeric.

    The stored `value` always reflects the new sums (written directly, not via
    record_learning's longest-value merge). observation_count = reviews at tier.
    """
    init_db()
    now = datetime.now(timezone.utc).isoformat()
    if confidence is None:
        confidence = CATEGORY_DEFAULTS.get("effectiveness", 0.5)

    key = f"rightsizing:tier{int(tier)}"

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT value FROM learnings WHERE topic = 'routing' AND key = ?",
            (key,),
        ).fetchone()
        sums = _parse_rightsizing_sums(row["value"]) if row else dict.fromkeys(_RIGHTSIZING_SUM_FIELDS, 0)

        sums["reviews"] += 1
        if critical is not None and high is not None and medium is not None:
            sums["sum_critical"] += int(critical)
            sums["sum_high"] += int(high)
            sums["sum_medium"] += int(medium)
            sums["n_findings"] += 1
        if tokens is not None:
            sums["sum_tokens"] += int(tokens)
            sums["n_tokens"] += 1
        if wall_clock_s is not None:
            sums["sum_wall_clock_s"] += int(wall_clock_s)
            sums["n_wall"] += 1

        value = f"tier: {int(tier)} | " + " | ".join(f"{f}: {sums[f]}" for f in _RIGHTSIZING_SUM_FIELDS)
        tags_str = ",".join(["routing", "rightsizing", f"tier{int(tier)}"])

        conn.execute(
            """
            INSERT INTO learnings
                (topic, key, value, category, confidence, tags,
                 source, session_id, first_seen, last_seen)
            VALUES ('routing', ?, ?, 'effectiveness', ?, ?, ?, ?, ?, ?)
            ON CONFLICT(topic, key) DO UPDATE SET
                value = excluded.value,
                confidence = max(confidence, excluded.confidence),
                observation_count = observation_count + 1,
                last_seen = excluded.last_seen,
                source = excluded.source,
                tags = COALESCE(excluded.tags, tags)
            """,
            (key, value, confidence, tags_str, source, session_id, now, now),
        )
        conn.commit()

        out = conn.execute(
            "SELECT value, observation_count FROM learnings WHERE topic = 'routing' AND key = ?",
            (key,),
        ).fetchone()
        return {"key": key, "value": out["value"], "observation_count": out["observation_count"]}


def record_telemetry_run(
    *,
    topic: str,
    key: str,
    run_id: str,
    source: str,
    batch_id: str | None = None,
    session_id: str | None = None,
    git_sha: str | None = None,
    model_id: str | None = None,
    skill_version: str | None = None,
    token_count: int | None = None,
    wall_clock_ms: int | None = None,
    tool_errors: bool = False,
    **efficiency: int | float | str | None,
) -> None:
    """Append one per-run telemetry envelope row. Pure INSERT, never upsert.

    Best-effort fields stay NULL when the caller has no value (ADR:
    learning-telemetry-envelope). NULL is the honest value — it is never
    coerced to 0, so a query that averages tokens can report its true n.

    ``efficiency`` takes the v19 columns named in ``_TELEMETRY_EFFICIENCY_COLUMNS``
    (turn_count, tool_call_count, input_tokens, ...); any other name is an error.
    """
    allowed = {name for name, _ in _TELEMETRY_EFFICIENCY_COLUMNS}
    unknown = sorted(set(efficiency) - allowed)
    if unknown:
        raise TypeError(f"record_telemetry_run: unknown efficiency field(s): {', '.join(unknown)}")
    extra = [(name, efficiency[name]) for name, _ in _TELEMETRY_EFFICIENCY_COLUMNS if name in efficiency]
    columns = [
        "run_id",
        "batch_id",
        "topic",
        "key",
        "session_id",
        "git_sha",
        "model_id",
        "skill_version",
        "token_count",
        "wall_clock_ms",
        "tool_errors",
        "source",
        *(name for name, _ in extra),
    ]
    values = [
        run_id,
        batch_id,
        topic,
        key,
        session_id,
        git_sha,
        model_id,
        skill_version,
        token_count,
        wall_clock_ms,
        1 if tool_errors else 0,
        source,
        *(value for _, value in extra),
    ]
    init_db()
    with get_connection() as conn:
        conn.execute(
            f"INSERT INTO telemetry_runs ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",  # security-review: ignore — columns come from a fixed allowlist
            values,
        )
        conn.commit()


_COMPACTION_INT_FIELDS = (
    "messages_before",
    "messages_after",
    "tokens_before",
    "tokens_after",
    "dropped_calls",
    "truncated_results",
    "pinned",
    "prefiltered",
    "jev_judged",
    "jev_api_calls",
    "latency_ms",
    "duration_ms",
)


def _opt_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, str, bytes, bytearray)):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    return None


def _opt_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, str, bytes, bytearray)):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    return None


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_jev_call(
    *,
    script: str,
    ok: bool,
    latency_ms: float | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    n_questions: int | None = None,
    n_redacted: int | None = None,
    error: str | None = None,
    session_id: str | None = None,
    ts: str | None = None,
    payload_hash: str | None = None,
    answers_json: str | None = None,
    cached: bool | None = None,
) -> bool:
    """Record one Jev API call. Called from ``jev_router_common.call_jev``; never raises."""
    try:
        init_db()
        # Cap answers_json at 64 KB; store null if larger.
        if answers_json is not None and len(answers_json) > 65536:
            answers_json = None
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO jev_calls (ts, script, session_id, ok, latency_ms, input_tokens, output_tokens, "
                "n_questions, n_redacted, error, payload_hash, answers_json, cached) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts or _now_iso(),
                    script[:120],
                    session_id,
                    1 if ok else 0,
                    latency_ms,
                    _opt_int(input_tokens),
                    _opt_int(output_tokens),
                    _opt_int(n_questions),
                    _opt_int(n_redacted),
                    (error or None) and str(error)[:200],
                    _bounded_text(payload_hash, 16),
                    answers_json,
                    None if cached is None else (1 if cached else 0),
                ),
            )
            conn.commit()
        return True
    except Exception:
        return False


def record_jev_intent_alignment(
    *,
    phase: str,
    transport: str,
    alignment: str,
    model: str | None = None,
    agent_model: str | None = None,
    agent_effort: str | None = None,
    agent_runtime: str | None = None,
    materially_differs: bool | None = None,
    route_mismatch: bool | None = None,
    clarification_needed: bool | None = None,
    questions_version: str | None = None,
    issues: list[str] | None = None,
    scores: dict[str, float] | None = None,
    request_hash: str | None = None,
    proposed_intent_hash: str | None = None,
    latency_ms: float | None = None,
    session_id: str | None = None,
    ts: str | None = None,
) -> bool:
    """Record one privacy-bounded /d intent-alignment judgment; never raises."""
    try:
        init_db()
        issues_json = json.dumps(issues or [], separators=(",", ":"))[:4000]
        scores_json = json.dumps(scores or {}, sort_keys=True, separators=(",", ":"))[:8000]
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO jev_intent_alignments "
                "(ts, session_id, phase, transport, model, agent_model, agent_effort, agent_runtime, alignment, materially_differs, route_mismatch, "
                "clarification_needed, questions_version, issues_json, scores_json, request_hash, proposed_intent_hash, latency_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts or _now_iso(),
                    _bounded_text(session_id, 160),
                    _bounded_text(phase, 20) or "unknown",
                    _bounded_text(transport, 80) or "unknown",
                    _bounded_text(model, 160),
                    _bounded_text(agent_model, 160),
                    _bounded_text(agent_effort, 40),
                    _bounded_text(agent_runtime, 40),
                    _bounded_text(alignment, 40) or "unknown",
                    None if materially_differs is None else (1 if materially_differs else 0),
                    None if route_mismatch is None else (1 if route_mismatch else 0),
                    None if clarification_needed is None else (1 if clarification_needed else 0),
                    _bounded_text(questions_version, 80),
                    issues_json,
                    scores_json,
                    _bounded_text(request_hash, 64),
                    _bounded_text(proposed_intent_hash, 64),
                    _opt_float(latency_ms),
                ),
            )
            conn.commit()
        return True
    except Exception:
        return False


def jev_intent_alignment_stats(days: float = 30.0) -> list[dict]:
    """Aggregate alignment and material-difference rates by model and transport."""
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT model, agent_model, agent_effort, agent_runtime, transport, phase, COUNT(*) AS judgments, "
            "SUM(CASE WHEN materially_differs = 1 THEN 1 ELSE 0 END) AS material_differences, "
            "SUM(CASE WHEN route_mismatch = 1 THEN 1 ELSE 0 END) AS route_mismatches, "
            "SUM(CASE WHEN clarification_needed = 1 THEN 1 ELSE 0 END) AS clarifications, "
            "SUM(CASE WHEN alignment = 'review' THEN 1 ELSE 0 END) AS reviews, "
            "SUM(CASE WHEN alignment IN ('error', 'unavailable') THEN 1 ELSE 0 END) AS unavailable, "
            "COUNT(materially_differs) AS measured_differences, "
            "AVG(latency_ms) AS avg_latency_ms "
            "FROM jev_intent_alignments WHERE phase = 'proposed' AND julianday(ts) >= julianday('now', ?) "
            "GROUP BY model, agent_model, agent_effort, agent_runtime, transport, phase ORDER BY judgments DESC",
            (f"-{int(days * 86400)} seconds",),
        ).fetchall()
    results = []
    for row in rows:
        item = dict(row)
        measured = item["measured_differences"]
        item["material_difference_rate"] = item["material_differences"] / measured if measured > 0 else None
        results.append(item)
    return results


def _is_shift_detected(score: object, level: object) -> bool:
    s = _opt_float(score)
    if s is not None:
        return s >= 1.5
    lvl = _opt_int(level)
    return lvl is not None and lvl >= 2


def record_jev_model_routing_signal(
    *,
    transport: str,
    status: str,
    session_id: str | None = None,
    turn_index: int | None = None,
    model: str | None = None,
    questions_version: str | None = None,
    task_type: str | None = None,
    task_type_confidence: float | None = None,
    task_type_margin: float | None = None,
    open_endedness_score: float | None = None,
    open_endedness_level: int | None = None,
    open_endedness_label: str | None = None,
    task_shift_score: float | None = None,
    task_shift_level: int | None = None,
    task_shift_label: str | None = None,
    recommended_policy: str | None = None,
    recommended_model: str | None = None,
    recommended_effort: str | None = None,
    suggest_reroute: bool | None = None,
    scores: dict | None = None,
    request_hash: str | None = None,
    prev_request_hash: str | None = None,
    latency_ms: float | None = None,
    ts: str | None = None,
) -> bool:
    """Record one privacy-bounded Jev model-routing classification; never raises."""
    try:
        init_db()
        scores_json = json.dumps(scores or {}, sort_keys=True, separators=(",", ":"))[:8000]
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO jev_model_routing_signals "
                "(ts, session_id, turn_index, transport, model, questions_version, "
                "task_type, task_type_confidence, task_type_margin, "
                "open_endedness_score, open_endedness_level, open_endedness_label, "
                "task_shift_score, task_shift_level, task_shift_label, "
                "recommended_policy, recommended_model, recommended_effort, suggest_reroute, "
                "status, scores_json, request_hash, prev_request_hash, latency_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts or _now_iso(),
                    _bounded_text(session_id, 160),
                    _opt_int(turn_index),
                    _bounded_text(transport, 80) or "unknown",
                    _bounded_text(model, 160),
                    _bounded_text(questions_version, 80),
                    _bounded_text(task_type, 80),
                    _opt_float(task_type_confidence),
                    _opt_float(task_type_margin),
                    _opt_float(open_endedness_score),
                    _opt_int(open_endedness_level),
                    _bounded_text(open_endedness_label, 80),
                    _opt_float(task_shift_score),
                    _opt_int(task_shift_level),
                    _bounded_text(task_shift_label, 80),
                    _bounded_text(recommended_policy, 80),
                    _bounded_text(recommended_model, 160),
                    _bounded_text(recommended_effort, 40),
                    None if suggest_reroute is None else (1 if suggest_reroute else 0),
                    _bounded_text(status, 40) or "unknown",
                    scores_json,
                    _bounded_text(request_hash, 64),
                    _bounded_text(prev_request_hash, 64),
                    _opt_float(latency_ms),
                ),
            )
            conn.commit()
        return True
    except Exception:
        return False


def record_jev_eval_outcome(
    *,
    eval_source: str,
    transport: str,
    status: str,
    session_id: str | None = None,
    case_id: str | None = None,
    router: str | None = None,
    agent_model: str | None = None,
    model: str | None = None,
    questions_version: str | None = None,
    task_completion: str | None = None,
    task_completion_confidence: float | None = None,
    task_completion_margin: float | None = None,
    objective_veto: bool | None = None,
    user_sentiment: str | None = None,
    user_sentiment_confidence: float | None = None,
    user_sentiment_margin: float | None = None,
    scores: dict | None = None,
    request_hash: str | None = None,
    followup_hash: str | None = None,
    latency_ms: float | None = None,
    ts: str | None = None,
) -> bool:
    """Record one privacy-bounded Jev eval outcome; never raises."""
    try:
        init_db()
        scores_json = json.dumps(scores or {}, sort_keys=True, separators=(",", ":"))[:8000]
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO jev_eval_outcomes "
                "(ts, session_id, eval_source, case_id, router, agent_model, transport, model, "
                "questions_version, task_completion, task_completion_confidence, task_completion_margin, "
                "objective_veto, user_sentiment, user_sentiment_confidence, user_sentiment_margin, "
                "status, scores_json, request_hash, followup_hash, latency_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts or _now_iso(),
                    _bounded_text(session_id, 160),
                    _bounded_text(eval_source, 80) or "unknown",
                    _bounded_text(case_id, 160),
                    _bounded_text(router, 40),
                    _bounded_text(agent_model, 160),
                    _bounded_text(transport, 80) or "unknown",
                    _bounded_text(model, 160),
                    _bounded_text(questions_version, 80),
                    _bounded_text(task_completion, 80),
                    _opt_float(task_completion_confidence),
                    _opt_float(task_completion_margin),
                    None if objective_veto is None else (1 if objective_veto else 0),
                    _bounded_text(user_sentiment, 80),
                    _opt_float(user_sentiment_confidence),
                    _opt_float(user_sentiment_margin),
                    _bounded_text(status, 40) or "unknown",
                    scores_json,
                    _bounded_text(request_hash, 64),
                    _bounded_text(followup_hash, 64),
                    _opt_float(latency_ms),
                ),
            )
            conn.commit()
        return True
    except Exception:
        return False


def jev_model_routing_stats(days: float = 30.0) -> dict:
    """Aggregate Jev model-routing classification stats over the last ``days``."""
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT status, task_type, open_endedness_score, task_shift_score, task_shift_level, "
            "suggest_reroute, recommended_policy, latency_ms "
            "FROM jev_model_routing_signals WHERE julianday(ts) >= julianday('now', ?)",
            (f"-{int(days * 86400)} seconds",),
        ).fetchall()
    total = len(rows)
    ok = 0
    unavailable = 0
    task_types: dict[str, int] = {}
    recommended_policies: dict[str, int] = {}
    open_scores: list[float] = []
    latencies: list[float] = []
    shift_detected_count = 0
    reroute_suggested_count = 0
    for row in rows:
        status = row["status"]
        if status == "ok":
            ok += 1
        elif status in ("unavailable", "error"):
            unavailable += 1
        tt = row["task_type"]
        if tt:
            task_types[tt] = task_types.get(tt, 0) + 1
        pol = row["recommended_policy"]
        if pol:
            recommended_policies[pol] = recommended_policies.get(pol, 0) + 1
        if row["open_endedness_score"] is not None:
            open_scores.append(float(row["open_endedness_score"]))
        if _is_shift_detected(row["task_shift_score"], row["task_shift_level"]):
            shift_detected_count += 1
        if row["suggest_reroute"] == 1:
            reroute_suggested_count += 1
        if row["latency_ms"] is not None:
            latencies.append(float(row["latency_ms"]))
    return {
        "total": total,
        "ok": ok,
        "unavailable": unavailable,
        "task_types": task_types,
        "avg_open_endedness": round(sum(open_scores) / len(open_scores), 4) if open_scores else None,
        "shift_detected_count": shift_detected_count,
        "reroute_suggested_count": reroute_suggested_count,
        "recommended_policies": recommended_policies,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
    }


def jev_eval_outcome_stats(days: float = 30.0) -> dict:
    """Aggregate Jev eval outcome stats over the last ``days``."""
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT status, router, task_completion, objective_veto, user_sentiment, latency_ms "
            "FROM jev_eval_outcomes WHERE julianday(ts) >= julianday('now', ?)",
            (f"-{int(days * 86400)} seconds",),
        ).fetchall()
    total = len(rows)
    ok = 0
    unavailable = 0
    task_completion: dict[str, int] = {}
    user_sentiment: dict[str, int] = {}
    by_router: dict[str, dict[str, dict[str, int]]] = {}
    objective_vetoes = 0
    latencies: list[float] = []
    for row in rows:
        status = row["status"]
        if status == "ok":
            ok += 1
        elif status in ("unavailable", "error"):
            unavailable += 1
        tc = row["task_completion"]
        if tc:
            task_completion[tc] = task_completion.get(tc, 0) + 1
        if row["objective_veto"] == 1:
            objective_vetoes += 1
        us = row["user_sentiment"]
        if us:
            user_sentiment[us] = user_sentiment.get(us, 0) + 1
        rtr = row["router"]
        if rtr:
            bucket = by_router.setdefault(rtr, {"task_completion": {}, "user_sentiment": {}})
            if tc:
                bucket["task_completion"][tc] = bucket["task_completion"].get(tc, 0) + 1
            if us:
                bucket["user_sentiment"][us] = bucket["user_sentiment"].get(us, 0) + 1
        if row["latency_ms"] is not None:
            latencies.append(float(row["latency_ms"]))
    return {
        "total": total,
        "ok": ok,
        "unavailable": unavailable,
        "task_completion": task_completion,
        "objective_vetoes": objective_vetoes,
        "user_sentiment": user_sentiment,
        "by_router": by_router,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
    }


def record_harness_run(
    *,
    run_id: str,
    program: str,
    round: int,
    lever: str,
    variant: str,
    metric_accuracy: float | None = None,
    metric_brier: float | None = None,
    metric_f1: float | None = None,
    kept: bool,
    reason: str | None = None,
    answer_distribution: str | None = None,
    dev_size: int | None = None,
    test_size: int | None = None,
    baseline_accuracy: float | None = None,
    baseline_brier: float | None = None,
    session_id: str | None = None,
) -> bool:
    """Record one harness variant trial. Never raises."""
    try:
        init_db()
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO harness_runs (run_id, program, round, lever, variant, "
                "metric_accuracy, metric_brier, metric_f1, kept, reason, "
                "answer_distribution, dev_size, test_size, baseline_accuracy, baseline_brier, "
                "session_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    _bounded_text(program, 200),
                    round,
                    _bounded_text(lever, 100),
                    _bounded_text(variant, 500),
                    metric_accuracy,
                    metric_brier,
                    metric_f1,
                    1 if kept else 0,
                    _bounded_text(reason, 500),
                    _bounded_text(answer_distribution, 4000),
                    _opt_int(dev_size),
                    _opt_int(test_size),
                    baseline_accuracy,
                    baseline_brier,
                    _bounded_text(session_id, 160),
                ),
            )
            conn.commit()
        return True
    except Exception:
        return False


def jev_call_stats(days: float = 7.0) -> list[dict]:
    """Per-script call counts for the last ``days``: calls, failures, avg latency, tokens."""
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT script, COUNT(*) AS calls, SUM(1 - ok) AS failed, AVG(latency_ms) AS avg_ms, "
            "SUM(COALESCE(input_tokens, 0)) AS input_tokens, SUM(COALESCE(n_questions, 0)) AS questions "
            "FROM jev_calls WHERE julianday(ts) >= julianday('now', ?) GROUP BY script ORDER BY calls DESC",
            (f"-{int(days * 86400)} seconds",),
        ).fetchall()
    return [dict(r) for r in rows]


def jev_answers_for(payload_hash: str) -> list[dict]:
    """Return all stored answers for a given payload hash, newest first."""
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT ts, script, answers_json, ok, cached FROM jev_calls "
            "WHERE payload_hash = ? AND answers_json IS NOT NULL ORDER BY id DESC",
            (payload_hash,),
        ).fetchall()
    results: list[dict] = []
    for r in rows:
        try:
            answers = json.loads(r["answers_json"]) if r["answers_json"] else None
        except (json.JSONDecodeError, TypeError):
            answers = None
        results.append(
            {
                "ts": r["ts"],
                "script": r["script"],
                "answers": answers,
                "ok": bool(r["ok"]),
                "cached": bool(r["cached"]) if r["cached"] is not None else None,
            }
        )
    return results


def jev_calls_with_answers(
    *,
    script: str | None = None,
    since: str | None = None,
    limit: int = 500,
) -> list[dict]:
    """Return jev_calls rows that have stored answers, newest first.

    Args:
        script: Filter by script name (exact match).
        since: ISO timestamp lower bound on ``ts``.
        limit: Maximum rows (capped at 5000).
    """
    init_db()
    clauses = ["answers_json IS NOT NULL"]
    params: list = []
    if script:
        clauses.append("script = ?")
        params.append(script)
    if since:
        clauses.append("ts >= ?")
        params.append(since)
    where = " AND ".join(clauses)
    params.append(max(1, min(int(limit), 5000)))
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT id, ts, script, payload_hash, answers_json, ok, latency_ms, cached "  # security-review: ignore (fixed clauses; user values bound as ?)
            f"FROM jev_calls WHERE {where} ORDER BY id DESC LIMIT ?",  # security-review: ignore (where contains fixed clauses; all values use bound parameters)
            params,
        ).fetchall()
    results: list[dict] = []
    for r in rows:
        try:
            answers = json.loads(r["answers_json"]) if r["answers_json"] else None
        except (json.JSONDecodeError, TypeError):
            answers = None
        results.append(
            {
                "id": r["id"],
                "ts": r["ts"],
                "script": r["script"],
                "payload_hash": r["payload_hash"],
                "answers": answers,
                "ok": bool(r["ok"]),
                "latency_ms": r["latency_ms"],
                "cached": bool(r["cached"]) if r["cached"] is not None else None,
            }
        )
    return results


def record_compaction_event(
    *,
    session_id: str,
    ts: str,
    source: str,
    trigger: str | None = None,
    engine: str | None = None,
    agent_id: str | None = None,
    reduction_ratio: float | None = None,
    note: str | None = None,
    **counts: object,
) -> bool:
    """Append one compaction row. Returns False when the row already exists.

    `source` names who reports: `plugin` (jev-auto-compact claim),
    `precompact-hook` (Python PreCompact guidance), or `transcript` (the
    engine's own compact_boundary record, the ground truth). `engine` says
    what compacted: `jev`, `builtin`, `skipped`, `guidance`, or `error`.
    Count fields (see _COMPACTION_INT_FIELDS) stay NULL when absent; any
    other keyword raises TypeError naming it. A duplicate (session_id, ts,
    source) is ignored, so ingestion is idempotent.
    """
    unknown = sorted(set(counts) - set(_COMPACTION_INT_FIELDS))
    if unknown:
        raise TypeError(f"record_compaction_event() got unexpected keyword arguments: {', '.join(unknown)}")
    init_db()
    ints = {name: _opt_int(counts.get(name)) for name in _COMPACTION_INT_FIELDS}
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO compaction_events (session_id, ts, source, trigger, engine, "
            "agent_id, messages_before, messages_after, tokens_before, tokens_after, "
            "reduction_ratio, dropped_calls, truncated_results, pinned, prefiltered, "
            "jev_judged, jev_api_calls, latency_ms, duration_ms, note) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                session_id,
                ts,
                source,
                _bounded_text(trigger, 32),
                _bounded_text(engine, 32),
                _bounded_text(agent_id, 128),
                ints["messages_before"],
                ints["messages_after"],
                ints["tokens_before"],
                ints["tokens_after"],
                _opt_float(reduction_ratio),
                ints["dropped_calls"],
                ints["truncated_results"],
                ints["pinned"],
                ints["prefiltered"],
                ints["jev_judged"],
                ints["jev_api_calls"],
                ints["latency_ms"],
                ints["duration_ms"],
                _bounded_text(note, 500),
            ),
        )
        conn.commit()
        return bool(cur.rowcount > 0)


def record_session_usage(
    *,
    session_id: str,
    ts: str,
    phase: str,
    turn: int | None = None,
    context_tokens: int | None = None,
    context_window: int | None = None,
    context_percent: float | None = None,
    cost_usd: float | None = None,
) -> bool:
    """Append one context-window sample. Returns False on a duplicate.

    `phase` says when the sample was taken: `turn_complete` (before the
    plugin triggers compaction) or `post_compact`. Absent figures stay NULL.
    """
    init_db()
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO session_usage (session_id, ts, phase, turn, context_tokens, "
            "context_window, context_percent, cost_usd) VALUES (?,?,?,?,?,?,?,?)",
            (
                session_id,
                ts,
                _bounded_text(phase, 32),
                _opt_int(turn),
                _opt_int(context_tokens),
                _opt_int(context_window),
                _opt_float(context_percent),
                _opt_float(cost_usd),
            ),
        )
        conn.commit()
        return bool(cur.rowcount > 0)


def _bounded_text(value: object, limit: int = 2000) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:limit]


def _json_text(value: object) -> str | None:
    if value is None:
        return None
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    except TypeError:
        return json.dumps(str(value))


def _parse_json_text(value: str | None) -> object:
    if not value:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _target_hash(target: str | None) -> str | None:
    if not target:
        return None
    return hashlib.sha256(target.encode("utf-8", errors="replace")).hexdigest()[:24]


def _route_key(agent: str, skill: str | None = None) -> str:
    clean_agent = (agent or "").strip()
    clean_skill = (skill or "").strip()
    return f"{clean_agent}:{clean_skill}" if clean_skill else f"{clean_agent}:"


def _event_id(*parts: object) -> str:
    raw = "|".join("" if part is None else str(part) for part in parts)
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def _bool_or_none(value: object) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _event_row(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["success"] = _bool_or_none(data.get("success"))
    data["metadata"] = _parse_json_text(data.get("metadata")) or {}
    return data


def _record_evidence_session(conn: sqlite3.Connection, session_id: str | None, project_path: str | None = None) -> None:
    if not session_id:
        return
    conn.execute(
        """
        INSERT INTO evidence_sessions (session_id, project_path, started_at, last_seen_at)
        VALUES (?, ?, datetime('now'), datetime('now'))
        ON CONFLICT(session_id) DO UPDATE SET
            project_path = COALESCE(excluded.project_path, evidence_sessions.project_path),
            last_seen_at = datetime('now')
        """,
        (session_id, project_path),
    )


def _upsert_evidence_event(
    conn: sqlite3.Connection,
    *,
    event_type: str,
    source: str,
    session_id: str | None = None,
    project_path: str | None = None,
    agent: str | None = None,
    skill: str | None = None,
    tool_name: str | None = None,
    route_key: str | None = None,
    action: str | None = None,
    target: str | None = None,
    success: bool | None = None,
    error: str | None = None,
    model: str | None = None,
    tokens: int | None = None,
    metadata: dict | list | str | None = None,
    event_id: str | None = None,
    ts: str | None = None,
    record_session_row: bool = True,
) -> str:
    """Upsert an evidence_events row on an existing connection (caller commits)."""
    event_type = _bounded_text(event_type, 120) or "event"
    source = _bounded_text(source, 160) or "unknown"
    session_id = _bounded_text(session_id, 160)
    project_path = _bounded_text(project_path, 1000)
    agent = _bounded_text(agent, 160)
    skill = _bounded_text(skill, 160)
    tool_name = _bounded_text(tool_name, 160)
    route_key = _bounded_text(route_key, 320)
    action = _bounded_text(action, 160)
    target = _bounded_text(target, 1000)
    error = _bounded_text(error, 2000)
    model = _bounded_text(model, 160)
    metadata_text = _bounded_text(_json_text(metadata), 4000)
    target_hash = _target_hash(target)
    ts = _bounded_text(ts, 80)
    raw_event_id = event_id or _event_id(
        datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        event_type,
        source,
        session_id,
        agent,
        skill,
        tool_name,
        route_key,
        action,
        target_hash,
    )
    resolved_event_id = _bounded_text(raw_event_id, 160) or str(raw_event_id)[:160]
    if record_session_row:
        _record_evidence_session(conn, session_id, project_path)
    conn.execute(
        """
        INSERT INTO evidence_events (
            event_id, session_id, ts, event_type, source, agent, skill, tool_name,
            route_key, action, target, target_hash, success, error, model, tokens, metadata
        )
        VALUES (?, ?, COALESCE(?, datetime('now')), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(event_id) DO UPDATE SET
            session_id = excluded.session_id,
            ts = excluded.ts,
            event_type = excluded.event_type,
            source = excluded.source,
            agent = excluded.agent,
            skill = excluded.skill,
            tool_name = excluded.tool_name,
            route_key = excluded.route_key,
            action = excluded.action,
            target = excluded.target,
            target_hash = excluded.target_hash,
            success = excluded.success,
            error = excluded.error,
            model = excluded.model,
            tokens = excluded.tokens,
            metadata = excluded.metadata
        """,
        (
            resolved_event_id,
            session_id,
            ts,
            event_type,
            source,
            agent,
            skill,
            tool_name,
            route_key,
            action,
            target,
            target_hash,
            None if success is None else int(bool(success)),
            error,
            model,
            tokens,
            metadata_text,
        ),
    )
    return resolved_event_id


def record_evidence_event(
    *,
    event_type: str,
    source: str,
    session_id: str | None = None,
    project_path: str | None = None,
    agent: str | None = None,
    skill: str | None = None,
    tool_name: str | None = None,
    route_key: str | None = None,
    action: str | None = None,
    target: str | None = None,
    success: bool | None = None,
    error: str | None = None,
    model: str | None = None,
    tokens: int | None = None,
    metadata: dict | list | str | None = None,
    event_id: str | None = None,
    ts: str | None = None,
) -> dict:
    """Record a queryable agent evidence event and return the inserted row."""
    init_db()
    with get_connection() as conn:
        eid = _upsert_evidence_event(
            conn,
            event_type=event_type,
            source=source,
            session_id=session_id,
            project_path=project_path,
            agent=agent,
            skill=skill,
            tool_name=tool_name,
            route_key=route_key,
            action=action,
            target=target,
            success=success,
            error=error,
            model=model,
            tokens=tokens,
            metadata=metadata,
            event_id=event_id,
            ts=ts,
        )
        conn.commit()
        row = conn.execute("SELECT * FROM evidence_events WHERE event_id = ?", (eid,)).fetchone()
        return _event_row(row)


_ROUTE_DECISION_UPDATE_SET = """
                session_id = excluded.session_id,
                route_key = excluded.route_key,
                agent = excluded.agent,
                skill = excluded.skill,
                complexity = excluded.complexity,
                model = excluded.model,
                action = excluded.action,
                health = excluded.health,
                n = excluded.n,
                failure = excluded.failure,
                gate_inputs_present = excluded.gate_inputs_present,
                outcome = excluded.outcome,
                outcome_basis = excluded.outcome_basis,
                request_snippet = excluded.request_snippet,
                stack = excluded.stack,
                pipeline = excluded.pipeline,
                alternates = excluded.alternates,
"""

# Literal SQL only; both statements are fixed text with `?` placeholders.
_ROUTE_DECISION_UPSERT_SQL = (
    """
            INSERT INTO evidence_route_decisions (
                decision_id, session_id, route_key, agent, skill, complexity, model, action,
                health, n, failure, gate_inputs_present, outcome, outcome_basis,
                request_snippet, stack, pipeline, alternates, spec_score, spec_missing, prompt_chars,
                created_at, updated_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now')
            )
            ON CONFLICT(decision_id) DO UPDATE SET"""
    + _ROUTE_DECISION_UPDATE_SET
    + """                spec_score = excluded.spec_score,
                spec_missing = excluded.spec_missing,
                prompt_chars = excluded.prompt_chars,
                updated_at = datetime('now')
            """
)

# Pre-v10 shape: same row without the three spec columns.
_ROUTE_DECISION_UPSERT_SQL_LEGACY = (
    """
            INSERT INTO evidence_route_decisions (
                decision_id, session_id, route_key, agent, skill, complexity, model, action,
                health, n, failure, gate_inputs_present, outcome, outcome_basis,
                request_snippet, stack, pipeline, alternates, created_at, updated_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now')
            )
            ON CONFLICT(decision_id) DO UPDATE SET"""
    + _ROUTE_DECISION_UPDATE_SET
    + """                updated_at = datetime('now')
            """
)
_DEBUG_LOG_PATH = "/tmp/claude_hook_debug.log"


def _debug_line(message: str) -> None:
    """Append one line to the hook debug log (0600) when CLAUDE_HOOKS_DEBUG is set; never raises."""
    append_hook_debug_log(Path(_DEBUG_LOG_PATH), f"[learning_db_v2] {message}")


def record_evidence_route_decision(
    *,
    session_id: str | None,
    agent: str,
    skill: str | None = None,
    complexity: str | None = None,
    model: str | None = None,
    request_snippet: str | None = None,
    stack: list[str] | tuple[str, ...] | str | None = None,
    pipeline: str | None = None,
    health: float | None = None,
    n: int | None = None,
    failure: bool | None = None,
    action: str | None = None,
    alternates: list[str] | tuple[str, ...] | str | None = None,
    gate_inputs_present: bool = False,
    decision_id: str | None = None,
    outcome: str | None = None,
    outcome_basis: str | None = None,
    spec_score: int | None = None,
    spec_missing: str | None = None,
    prompt_chars: int | None = None,
) -> dict:
    """Record a route decision plus a companion evidence event.

    spec_score, spec_missing, and prompt_chars carry handoff completeness for
    /do dispatches; leave them None for anything else.
    """
    init_db()
    agent = _bounded_text(agent, 160) or "unknown"
    skill = _bounded_text(skill, 160)
    route_key = _route_key(agent, skill)
    session_id = _bounded_text(session_id, 160)
    decision_id = _bounded_text(
        decision_id
        or _event_id(
            datetime.now(timezone.utc).isoformat(timespec="microseconds"), session_id, route_key, request_snippet
        ),
        160,
    )
    stack_text = _bounded_text(_json_text(stack), 2000)
    alternates_text = _bounded_text(_json_text(alternates), 2000)
    base_params = (
        decision_id,
        session_id,
        route_key,
        agent,
        skill,
        _bounded_text(complexity, 80),
        _bounded_text(model, 160),
        _bounded_text(action, 80),
        health,
        n,
        None if failure is None else int(bool(failure)),
        int(bool(gate_inputs_present)),
        _bounded_text(outcome, 80),
        _bounded_text(outcome_basis, 120),
        _bounded_text(request_snippet, 1000),
        stack_text,
        _bounded_text(pipeline, 160),
        alternates_text,
    )
    # spec_missing "" means every label present; keep it distinct from NULL.
    spec_params = (spec_score, spec_missing, prompt_chars)

    with get_connection() as conn:
        with _immediate_transaction(conn):
            _record_evidence_session(conn, session_id)
            try:
                conn.execute(_ROUTE_DECISION_UPSERT_SQL, base_params + spec_params)
            except sqlite3.OperationalError as exc:
                # A DB that has not run the v10 migration lacks the spec columns.
                # Keep the decision row; drop only the three new fields.
                if "column" not in str(exc):
                    raise
                _debug_line(f"evidence_route_decisions lacks spec columns; wrote row without them: {exc}")
                conn.execute(_ROUTE_DECISION_UPSERT_SQL_LEGACY, base_params)
            _upsert_evidence_event(
                conn,
                event_type="route_decision",
                source="hook:routing",
                session_id=session_id,
                agent=agent,
                skill=skill,
                route_key=route_key,
                action=action,
                success=None if failure is None else not bool(failure),
                model=model,
                metadata={
                    "complexity": complexity,
                    "health": health,
                    "n": n,
                    "gate_inputs_present": gate_inputs_present,
                    "stack": stack,
                    "outcome": outcome,
                    "outcome_basis": outcome_basis,
                },
                event_id=f"route:{decision_id}",
                record_session_row=False,
            )
        row = conn.execute("SELECT * FROM evidence_route_decisions WHERE decision_id = ?", (decision_id,)).fetchone()
    data = dict(row)
    data["failure"] = _bool_or_none(data.get("failure"))
    data["gate_inputs_present"] = bool(data.get("gate_inputs_present"))
    data["stack"] = _parse_json_text(data.get("stack")) or []
    data["alternates"] = _parse_json_text(data.get("alternates")) or []
    return data


def update_evidence_route_outcome(
    *,
    route_key: str,
    session_id: str | None = None,
    outcome: str,
    outcome_basis: str | None = None,
    decision_id: str | None = None,
) -> None:
    """Attach an outcome to one route decision row.

    Row choice, first match wins:

    1. ``decision_id``, when given and present: the exact dispatch.
    2. With a ``session_id``: the oldest matching row with no outcome yet. N
       dispatches of one key in one session then fill N rows in dispatch
       order. Without one, this step is skipped: the oldest open row of the
       key could belong to any session.
    3. The newest matching row: a later signal overwrites an earlier one.

    Matching by newest row alone wrote every outcome of a repeated key to the
    same row and left the others NULL.
    """
    init_db()
    clauses = ["route_key = ?"]
    params: list = [route_key]
    if session_id:
        clauses.append("session_id = ?")
        params.append(session_id)
    where = " AND ".join(clauses)
    with get_connection() as conn, _immediate_transaction(conn):
        row = None
        if decision_id:
            row = conn.execute(
                "SELECT decision_id FROM evidence_route_decisions WHERE decision_id = ?",
                (_bounded_text(decision_id, 160),),
            ).fetchone()
        if not row and session_id:
            row = conn.execute(
                f"SELECT decision_id FROM evidence_route_decisions WHERE {where} AND outcome IS NULL ORDER BY id ASC LIMIT 1",  # security-review: ignore (fixed clauses; user values bound as ?)
                params,
            ).fetchone()
        if not row:
            row = conn.execute(
                f"SELECT decision_id FROM evidence_route_decisions WHERE {where} ORDER BY id DESC LIMIT 1",  # security-review: ignore (fixed clauses; user values bound as ?)
                params,
            ).fetchone()
        if not row:
            return
        conn.execute(
            """
            UPDATE evidence_route_decisions
            SET outcome = ?, outcome_basis = ?, updated_at = datetime('now')
            WHERE decision_id = ?
            """,
            (_bounded_text(outcome, 80), _bounded_text(outcome_basis, 120), row["decision_id"]),
        )


def list_evidence_events(
    *,
    limit: int = 50,
    session_id: str | None = None,
    event_type: str | None = None,
    route_key: str | None = None,
    agent: str | None = None,
    skill: str | None = None,
    target: str | None = None,
    failures_only: bool = False,
) -> list[dict]:
    init_db()
    clauses: list[str] = []
    params: list = []
    if session_id:
        clauses.append("session_id = ?")
        params.append(session_id)
    if event_type:
        clauses.append("event_type = ?")
        params.append(event_type)
    if route_key:
        clauses.append("route_key = ?")
        params.append(route_key)
    if agent:
        clauses.append("agent = ?")
        params.append(agent)
    if skill:
        clauses.append("skill = ?")
        params.append(skill)
    if target:
        clauses.append("(target_hash = ? OR target LIKE ?)")
        params.extend([_target_hash(target), f"%{target}%"])
    if failures_only:
        clauses.append("success = 0")
    joined_clauses = " AND ".join(clauses)
    where = ("WHERE " + joined_clauses) if clauses else ""  # security-review: ignore (fixed clauses; pre-existing)
    params.append(max(1, min(int(limit), 500)))
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM evidence_events {where} ORDER BY id DESC LIMIT ?",  # security-review: ignore (fixed clauses; user values bound as ?)
            params,
        ).fetchall()
    return [_event_row(row) for row in rows]


def get_evidence_failures(
    *,
    limit: int = 50,
    route_key: str | None = None,
    agent: str | None = None,
    skill: str | None = None,
) -> list[dict]:
    return list_evidence_events(
        limit=limit,
        route_key=route_key,
        agent=agent,
        skill=skill,
        failures_only=True,
    )


def get_evidence_file_history(target: str, *, limit: int = 50) -> list[dict]:
    return list_evidence_events(limit=limit, target=target)


def _decision_row(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["failure"] = _bool_or_none(data.get("failure"))
    data["gate_inputs_present"] = bool(data.get("gate_inputs_present"))
    data["stack"] = _parse_json_text(data.get("stack")) or []
    data["alternates"] = _parse_json_text(data.get("alternates")) or []
    return data


def get_evidence_route_context(route_key: str, *, limit: int = 20) -> dict:
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM evidence_route_decisions
            WHERE route_key = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (route_key, max(1, min(int(limit), 200))),
        ).fetchall()
        totals = conn.execute(
            """
            SELECT
                COUNT(*) AS decisions,
                COALESCE(SUM(CASE WHEN failure = 1 OR outcome = 'failure' THEN 1 ELSE 0 END), 0) AS failures,
                COALESCE(SUM(CASE WHEN outcome IN ('success', 'weak_success') THEN 1 ELSE 0 END), 0) AS successes,
                MAX(updated_at) AS last_seen
            FROM evidence_route_decisions
            WHERE route_key = ?
            """,
            (route_key,),
        ).fetchone()
    total_data = dict(totals)
    return {
        "route_key": route_key,
        "totals": total_data,
        "recent": [_decision_row(row) for row in rows],
        "failures": get_evidence_failures(route_key=route_key, limit=limit),
    }


def get_evidence_decision(route_key: str) -> dict:
    context = get_evidence_route_context(route_key, limit=10)
    totals = context["totals"]
    decisions = int(totals.get("decisions") or 0)
    failures = int(totals.get("failures") or 0)
    successes = int(totals.get("successes") or 0)
    if decisions == 0:
        return {
            "route_key": route_key,
            "recommendation": "no_data",
            "confidence": "none",
            "reasons": ["No local evidence has been recorded for this route."],
            "context": context,
        }

    failure_rate = failures / decisions
    reasons = [
        f"{decisions} recorded decision(s)",
        f"{failure_rate:.0%} failure rate",
    ]
    if successes:
        reasons.append(f"{successes} successful outcome(s)")

    if failure_rate > 0.65:
        recommendation = "investigate"
        confidence = "medium" if decisions >= 3 else "low"
    elif failure_rate >= 0.25:
        recommendation = "watch"
        confidence = "medium" if decisions >= 4 else "low"
    else:
        recommendation = "keep"
        confidence = "medium" if decisions >= 3 else "low"

    return {
        "route_key": route_key,
        "recommendation": recommendation,
        "confidence": confidence,
        "reasons": reasons,
        "context": context,
    }


def query_learnings(
    *,
    topic: str | None = None,
    category: str | None = None,
    tags: list[str] | None = None,
    min_confidence: float = 0.0,
    project_path: str | None = None,
    session_id: str | None = None,
    exclude_graduated: bool = True,
    exclude_test_sources: bool = True,
    order_by: str = "confidence DESC",
    limit: int = 50,
) -> list[dict]:
    """Query learnings with filtering and ordering.

    Args:
        topic: Filter by topic prefix.
        category: Filter by category.
        tags: Filter by tags (matches ANY).
        min_confidence: Minimum confidence threshold.
        project_path: Filter by project path (NULL or exact match).
        session_id: Filter by session id.
        exclude_graduated: If True, omit entries with a graduation target.
        exclude_test_sources: If True (default), omit entries where source
            starts with 'test'. This prevents test fixtures from leaking
            into production session-context injection. Pass False to include
            test-source rows (e.g. for auditing or purge scripts).
        order_by: SQL ORDER BY clause (whitelisted).
        limit: Maximum rows to return.
    """
    init_db()

    conditions = ["confidence >= ?"]
    params: list = [min_confidence]

    if topic:
        conditions.append("topic = ?")
        params.append(topic)
    if category:
        conditions.append("category = ?")
        params.append(category)
    if project_path:
        conditions.append("(project_path IS NULL OR project_path = ?)")
        params.append(project_path)
    if session_id:
        conditions.append("session_id = ?")
        params.append(session_id)
    if exclude_graduated:
        conditions.append("graduated_to IS NULL")
    if exclude_test_sources:
        conditions.append("source NOT LIKE 'test%'")

    if tags:
        tag_clauses = []
        for tag in tags:
            tag_clauses.append("tags LIKE ?")
            params.append(f"%{tag}%")
        conditions.append(f"({' OR '.join(tag_clauses)})")

    # Whitelist valid ORDER BY to prevent injection
    valid_orders = {
        "confidence DESC",
        "confidence ASC",
        "last_seen DESC",
        "last_seen ASC",
        "observation_count DESC",
        "observation_count ASC",
        "first_seen DESC",
        "first_seen ASC",
    }
    if order_by not in valid_orders:
        order_by = "confidence DESC"

    where = " AND ".join(conditions)
    params.append(limit)

    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM learnings WHERE {where} ORDER BY {order_by} LIMIT ?",  # security-review: ignore (internal clauses; user values bound as ?; pre-existing)
            params,
        ).fetchall()
        return [dict(row) for row in rows]


def record_instruction_compliance(
    instruction_id: str,
    compliant: bool,
    session_id: str | None = None,
    directive_expected: bool | None = None,
) -> None:
    """Record a single instruction compliance observation.

    Each call INSERTs a new row — observations accumulate, never overwrite.
    For multiple observations, prefer record_instruction_compliance_batch().

    Args:
        instruction_id: Instruction identifier (e.g. "M01").
        compliant: Whether the instruction was followed.
        session_id: Current session identifier.
        directive_expected: Whether this dispatch was expected to carry the
            directive at all. None means the caller cannot say.
    """
    record_instruction_compliance_batch([(instruction_id, compliant, session_id, directive_expected)])


def record_instruction_compliance_batch(
    records: list[tuple[str, bool, str | None]] | list[tuple[str, bool, str | None, bool | None]],
) -> None:
    """Record multiple instruction compliance observations in one transaction.

    Args:
        records: List of (instruction_id, compliant, session_id) or
            (instruction_id, compliant, session_id, directive_expected) tuples.
            A 3-tuple records an unknown population (NULL): a caller that does
            not state whether the directive was expected must not be guessed at.
    """
    if not records:
        return
    init_db()
    now = datetime.now(timezone.utc).isoformat()
    rows = [(record[0], record[1], record[2], record[3] if len(record) > 3 else None, now) for record in records]
    with get_connection() as conn:
        conn.executemany(
            "INSERT INTO instruction_compliance "
            "(instruction_id, compliant, session_id, directive_expected, timestamp) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()


def query_instruction_skip_rate(days: int = 30) -> list[dict]:
    """Query instruction compliance skip rates from the dedicated table.

    The skip rate is computed ONLY over observations where the directive was
    expected (directive_expected = 1). Dispatches that never carried the
    directive, and rows recorded before the flag existed, are counted and
    reported separately — folding either into the rate would measure the wrong
    population. skip_rate is None when the scored population is empty.

    Args:
        days: Look back window in days (default 30).

    Returns:
        List of dicts with instruction_id, observations, non_compliant,
        scored_observations, scored_non_compliant, not_expected, unknown,
        and skip_rate.
    """
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT instruction_id,
                   COUNT(*) as observations,
                   SUM(CASE WHEN NOT compliant THEN 1 ELSE 0 END) as non_compliant,
                   SUM(CASE WHEN directive_expected = 1 THEN 1 ELSE 0 END) as scored,
                   SUM(CASE WHEN directive_expected = 1 AND NOT compliant THEN 1 ELSE 0 END) as scored_skipped,
                   SUM(CASE WHEN directive_expected = 0 THEN 1 ELSE 0 END) as not_expected,
                   SUM(CASE WHEN directive_expected IS NULL THEN 1 ELSE 0 END) as unknown
            FROM instruction_compliance
            WHERE julianday(timestamp) > julianday('now', ?)
            GROUP BY instruction_id
            ORDER BY instruction_id
            """,
            (f"-{days} days",),
        ).fetchall()
        results = []
        for row in rows:
            scored = row["scored"]
            scored_skipped = row["scored_skipped"]
            results.append(
                {
                    "instruction_id": row["instruction_id"],
                    "observations": row["observations"],
                    "non_compliant": row["non_compliant"],
                    "scored_observations": scored,
                    "scored_non_compliant": scored_skipped,
                    "not_expected": row["not_expected"],
                    "unknown": row["unknown"],
                    "skip_rate": round(scored_skipped / scored * 100, 1) if scored else None,
                }
            )
        return results


def boost_confidence(topic: str, key: str, delta: float = 0.10) -> float:
    """Boost confidence for an entry. Returns new confidence."""
    init_db()
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT confidence, success_count FROM learnings WHERE topic = ? AND key = ?",
            (topic, key),
        ).fetchone()
        if not row:
            conn.rollback()
            return 0.0
        new_conf = float(min(1.0, row["confidence"] + delta))
        conn.execute(
            "UPDATE learnings SET confidence = ?, success_count = success_count + 1, last_seen = ? WHERE topic = ? AND key = ?",
            (new_conf, now, topic, key),
        )
        conn.commit()
        return new_conf


def decay_confidence(topic: str, key: str, delta: float = 0.10) -> float:
    """Decay confidence for an entry. Returns new confidence."""
    init_db()
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT confidence, failure_count FROM learnings WHERE topic = ? AND key = ?",
            (topic, key),
        ).fetchone()
        if not row:
            conn.rollback()
            return 0.0
        new_conf = float(max(0.0, row["confidence"] - delta))
        conn.execute(
            "UPDATE learnings SET confidence = ?, failure_count = failure_count + 1, last_seen = ? WHERE topic = ? AND key = ?",
            (new_conf, now, topic, key),
        )
        conn.commit()
        return new_conf


VALID_EVENT_TYPES = {
    "secret_detected",
    "approval_requested",
    "policy_violation",
    "security_finding",
    "hook_blocked",
}

VALID_SEVERITIES = {"critical", "high", "medium", "warning"}

VALID_RESOLUTIONS = {"dismissed", "false_positive", "remediated"}


def governance_timestamp(age: timedelta | None = None) -> str:
    """The current UTC time, less ``age``, in ISO 8601 format.

    Using UTC aligns ``governance_events.created_at`` with SQLite's
    ``julianday('now', ...)`` used by :func:`prune_ancillary` so pruning and
    lookback queries do not skew by the local UTC offset.
    """
    now = datetime.now(timezone.utc)
    return (now - age if age else now).isoformat()


def record_governance_event(
    event_type: str,
    *,
    session_id: str | None = None,
    tool_name: str | None = None,
    hook_phase: str | None = None,
    severity: str | None = None,
    payload: dict | None = None,
    blocked: bool = False,
    event_id: str | None = None,
) -> str | None:
    """Record a governance event to the governance_events table.

    Recording failures are always silent — this function never raises and
    never causes a hook to block. Returns the event id on success, None on failure.

    Args:
        event_type: One of secret_detected | approval_requested |
                    policy_violation | security_finding | hook_blocked.
        session_id: Claude Code session identifier.
        tool_name: Tool that triggered the event (Bash, Write, Edit, ...).
        hook_phase: 'pre' or 'post'.
        severity: One of critical | high | medium | warning.
        payload: Arbitrary dict serialised as JSON (command fingerprint,
                 matched pattern, secret types, etc.).
        blocked: True if the hook returned exit 2 to block the action.
        event_id: Override auto-generated id (for testing / idempotency).
    """
    import json as _json
    import time as _time

    try:
        init_db()

        ts_ns = _time.time_ns()
        ts_ms = ts_ns // 1_000_000
        suffix = hashlib.md5(f"{event_type}{session_id}{ts_ns}".encode()).hexdigest()[:6]
        eid = event_id or f"gov-{ts_ms}-{suffix}"

        payload_str = _json.dumps(payload) if payload else None
        created_at = governance_timestamp()

        with get_connection() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO governance_events
                (id, session_id, event_type, tool_name, hook_phase,
                 severity, payload, blocked, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    session_id,
                    event_type,
                    tool_name,
                    hook_phase,
                    severity,
                    payload_str,
                    1 if blocked else 0,
                    created_at,
                ),
            )
            conn.commit()
        return eid
    except Exception:
        return None


def resolve_governance_event(
    event_id: str,
    resolution: str,
) -> bool:
    """Mark a governance event as resolved.

    Args:
        event_id: The event id to resolve.
        resolution: One of dismissed | false_positive | remediated.

    Returns:
        True if the event was found and updated, False otherwise.
    """
    if resolution not in VALID_RESOLUTIONS:
        return False

    try:
        init_db()
        resolved_at = governance_timestamp()
        with get_connection() as conn:
            result = conn.execute(
                "UPDATE governance_events SET resolved_at = ?, resolution = ? WHERE id = ?",
                (resolved_at, resolution, event_id),
            )
            conn.commit()
            return bool(result.rowcount > 0)
    except Exception:
        return False


def query_governance_events(
    *,
    days: int | None = None,
    event_type: str | None = None,
    severity: str | None = None,
    unresolved_only: bool = False,
    session_id: str | None = None,
    limit: int = 200,
) -> list[dict]:
    """Query governance events with optional filters.

    Args:
        days: Restrict to events created within the last N days.
        event_type: Filter by event type.
        severity: Filter by severity level.
        unresolved_only: If True, return only events with no resolution.
        session_id: Filter by session.
        limit: Maximum rows to return.

    Returns:
        List of event dicts ordered by created_at descending.
    """
    try:
        init_db()

        conditions: list[str] = []
        params: list = []

        if days is not None:
            cutoff = governance_timestamp(timedelta(days=days))
            conditions.append("julianday(created_at) >= julianday(?)")
            params.append(cutoff)

        if event_type:
            conditions.append("event_type = ?")
            params.append(event_type)

        if severity:
            conditions.append("severity = ?")
            params.append(severity)

        if unresolved_only:
            conditions.append("resolved_at IS NULL")

        if session_id:
            conditions.append("session_id = ?")
            params.append(session_id)

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""  # security-review: ignore (fixed condition strings; pre-existing)  # fmt: skip
        params.append(limit)

        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM governance_events {where} ORDER BY created_at DESC LIMIT ?",  # security-review: ignore (fixed clauses; user values bound as ?; pre-existing)
                params,
            ).fetchall()
            return [dict(row) for row in rows]
    except Exception:
        return []


def record_session(
    session_id: str,
    *,
    files_modified: int = 0,
    tools_used: int = 0,
    errors_encountered: int = 0,
    errors_resolved: int = 0,
    learnings_captured: int = 0,
    project_path: str | None = None,
    end_session: bool = False,
    summary: str | None = None,
) -> None:
    """Record or update session metrics."""
    init_db()
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()

        if row:
            conn.execute(
                """
                UPDATE sessions SET
                    files_modified = files_modified + ?,
                    tools_used = tools_used + ?,
                    errors_encountered = errors_encountered + ?,
                    errors_resolved = errors_resolved + ?,
                    learnings_captured = learnings_captured + ?,
                    end_time = CASE WHEN ? THEN ? ELSE end_time END,
                    summary = COALESCE(?, summary)
                WHERE session_id = ?
                """,
                (
                    files_modified,
                    tools_used,
                    errors_encountered,
                    errors_resolved,
                    learnings_captured,
                    end_session,
                    now if end_session else None,
                    summary,
                    session_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO sessions
                (session_id, start_time, project_path,
                 files_modified, tools_used,
                 errors_encountered, errors_resolved,
                 learnings_captured, summary)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    now,
                    project_path,
                    files_modified,
                    tools_used,
                    errors_encountered,
                    errors_resolved,
                    learnings_captured,
                    summary,
                ),
            )
        conn.commit()


def get_stats() -> dict:
    """Get learning statistics for dashboards."""
    init_db()

    with get_connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM learnings").fetchone()[0]
        high_conf = conn.execute("SELECT COUNT(*) FROM learnings WHERE confidence >= 0.7").fetchone()[0]
        graduated = conn.execute("SELECT COUNT(*) FROM learnings WHERE graduated_to IS NOT NULL").fetchone()[0]

        by_category = {}
        for row in conn.execute("SELECT category, COUNT(*) as cnt FROM learnings GROUP BY category").fetchall():
            by_category[row["category"]] = row["cnt"]

        by_topic = {}
        for row in conn.execute(
            "SELECT topic, COUNT(*) as cnt FROM learnings GROUP BY topic ORDER BY cnt DESC LIMIT 20"
        ).fetchall():
            by_topic[row["topic"]] = row["cnt"]

        sessions_count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        learnings_per_session = total / max(sessions_count, 1)

        return {
            "total_learnings": total,
            "by_category": by_category,
            "by_topic": by_topic,
            "high_confidence": high_conf,
            "graduated": graduated,
            "sessions_tracked": sessions_count,
            "learnings_per_session": round(learnings_per_session, 2),
        }


def prune_ancillary(
    governance_days: int = 180,
    sessions_days: int = 365,
    activations_days: int = 90,
    jev_calls_days: int = 90,
    evidence_days: int = 90,
    telemetry_days: int = 180,
) -> dict[str, int]:
    """Prune old rows from ancillary and telemetry tables. Returns per-table deletion counts.

    Args:
        governance_days: Delete governance_events older than this many days.
        sessions_days: Delete sessions and session_stats older than this many days.
        activations_days: Delete activations older than this many days.
        jev_calls_days: Delete jev_calls, jev_intent_alignments, jev_model_routing_signals,
            and jev_eval_outcomes older than this many days.
        evidence_days: Delete evidence_events older than this many days.
        telemetry_days: Delete telemetry_runs and evidence_route_decisions older than this many days.

    Returns:
        Dict mapping table name to number of rows deleted.
    """
    init_db()
    counts: dict[str, int] = {}

    # Table name → (timestamp column, cutoff days)
    table_specs = [
        ("governance_events", "created_at", governance_days),
        ("sessions", "start_time", sessions_days),
        ("session_stats", "created_at", sessions_days),
        ("activations", "timestamp", activations_days),
        ("jev_calls", "ts", jev_calls_days),
        ("jev_intent_alignments", "ts", jev_calls_days),
        ("jev_model_routing_signals", "ts", jev_calls_days),
        ("jev_eval_outcomes", "ts", jev_calls_days),
        ("evidence_events", "ts", evidence_days),
        ("evidence_route_decisions", "created_at", telemetry_days),
        ("telemetry_runs", "recorded_at", telemetry_days),
    ]

    with get_connection() as conn:
        for table, ts_col, days in table_specs:
            try:
                cursor = conn.execute(
                    f"DELETE FROM {table} WHERE {ts_col} IS NOT NULL AND julianday({ts_col}) < julianday('now', ?)",  # security-review: ignore (table/ts_col from hardcoded table_specs; days bound as ?; pre-existing)
                    (f"-{days} days",),
                )
                counts[table] = cursor.rowcount
            except sqlite3.OperationalError:
                counts[table] = 0  # Table may not exist yet
        conn.commit()

    return counts


def prune(min_confidence: float = 0.3, older_than_days: int = 90) -> int:
    """Remove low-confidence entries older than threshold."""
    init_db()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat()
    with get_connection() as conn:
        result = conn.execute(
            "DELETE FROM learnings WHERE confidence < ? AND julianday(last_seen) < julianday(?) AND graduated_to IS NULL",
            (min_confidence, cutoff),
        )
        conn.commit()
        return int(result.rowcount)


# ─── Import / Export ───────────────────────────────────────────


def import_from_patterns_db(db_path: str) -> dict:
    """Import existing patterns.db into learning.db."""
    patterns_path = Path(db_path)
    if not patterns_path.exists():
        return {"imported": 0, "skipped": 0, "errors": ["patterns.db not found"]}

    imported = 0
    skipped = 0
    errors = []

    try:
        with sqlite3.connect(patterns_path) as conn_old:
            conn_old.row_factory = sqlite3.Row

            rows = conn_old.execute("SELECT * FROM patterns").fetchall()
            for row in rows:
                try:
                    error_type = row["error_type"]
                    signature = row["signature"]
                    message = row["error_message"]
                    solution = row["solution"] or ""
                    value = f"{message[:200]}"
                    if solution:
                        value += f" → {solution}"

                    record_learning(
                        topic=error_type,
                        key=signature,
                        value=value,
                        category="error",
                        confidence=row["confidence"],
                        source="migrated:patterns-db",
                        project_path=row["project_path"],
                        error_signature=signature,
                        error_type=error_type,
                        fix_type=row["fix_type"],
                        fix_action=row["fix_action"],
                    )

                    # Set counts directly
                    with get_connection() as conn:
                        conn.execute(
                            """
                            UPDATE learnings SET
                                success_count = ?, failure_count = ?,
                                observation_count = ?
                            WHERE topic = ? AND key = ?
                            """,
                            (
                                row["success_count"],
                                row["failure_count"],
                                row["success_count"] + row["failure_count"],
                                error_type,
                                signature,
                            ),
                        )
                        conn.commit()

                    imported += 1
                except Exception as e:
                    errors.append(f"pattern {row['signature']}: {e}")
                    skipped += 1

            # Import sessions too
            try:
                session_rows = conn_old.execute("SELECT * FROM sessions").fetchall()
                for srow in session_rows:
                    record_session(
                        srow["session_id"],
                        files_modified=srow["files_modified"] or 0,
                        tools_used=srow["tools_used"] or 0,
                        errors_encountered=srow["errors_encountered"] or 0,
                        errors_resolved=srow["errors_resolved"] or 0,
                        project_path=srow["project_path"],
                    )
            except Exception:
                pass  # Sessions are nice-to-have

    except Exception as e:
        errors.append(f"database: {e}")

    return {"imported": imported, "skipped": skipped, "errors": errors}


def export_markdown(fmt: str = "l2", output_dir: str | None = None) -> str:
    """Export learnings as markdown for human reading."""
    init_db()

    if fmt == "l1":
        return _export_l1()
    elif fmt == "l2":
        return _export_l2(output_dir)
    elif fmt == "full":
        return _export_full()
    else:
        return f"Unknown format: {fmt}"


def _export_l1() -> str:
    """Generate L1-style summary from learnings."""
    entries = query_learnings(
        min_confidence=0.5,
        exclude_graduated=True,
        order_by="confidence DESC",
        limit=30,
    )

    lines = ["# Accumulated Knowledge (L1 Summary)", ""]

    # Group by topic
    by_topic: dict[str, list[dict]] = {}
    for e in entries:
        t = e["topic"]
        if t not in by_topic:
            by_topic[t] = []
        by_topic[t].append(e)

    line_budget = 30
    lines_used = 2
    for topic, topic_entries in by_topic.items():
        if lines_used >= line_budget:
            break
        heading = topic.replace("-", " ").title() + " Patterns"
        lines.append(f"## {heading}")
        lines_used += 1
        for e in topic_entries:
            if lines_used >= line_budget:
                break
            first_line = e["value"].split("\n")[0][:120]
            lines.append(f"- {e['key']}: {first_line}")
            lines_used += 1
        lines.append("")
        lines_used += 1

    return "\n".join(lines) + "\n"


def _export_l2(output_dir: str | None) -> str:
    """Generate L2-style topic files from learnings."""
    entries = query_learnings(
        exclude_graduated=False,
        order_by="confidence DESC",
        limit=500,
    )

    by_topic: dict[str, list[dict]] = {}
    for e in entries:
        t = e["topic"]
        if t not in by_topic:
            by_topic[t] = []
        by_topic[t].append(e)

    files_written = []
    for topic, topic_entries in by_topic.items():
        all_tags = set()
        for e in topic_entries:
            if e["tags"]:
                all_tags.update(e["tags"].split(","))

        lines = [
            f"# Retro: {topic.replace('-', ' ').title()}",
            "**Source**: learning.db",
            f"**Tags**: {', '.join(sorted(all_tags)) if all_tags else topic}",
            "",
        ]

        for e in topic_entries:
            key_display = e["key"].replace("-", " ").title()
            suffix = ""
            if e["observation_count"] > 1:
                suffix += f" [{e['observation_count']}x]"
            if e["graduated_to"]:
                suffix += f" [GRADUATED → {e['graduated_to']}]"
            lines.append(f"### {key_display}{suffix}")
            lines.append(e["value"])
            lines.append("")

        content = "\n".join(lines)

        if output_dir:
            out_path = Path(output_dir)
            out_path.mkdir(parents=True, exist_ok=True)
            (out_path / f"{topic}.md").write_text(content)
            files_written.append(f"{topic}.md")
        else:
            files_written.append(content)

    if output_dir:
        return f"Wrote {len(files_written)} files: {', '.join(files_written)}"
    return "\n---\n".join(files_written)


def _export_full() -> str:
    """Full dump with metadata."""
    entries = query_learnings(
        min_confidence=0.0,
        exclude_graduated=False,
        limit=1000,
    )

    lines = ["# Full Learning Database Export", ""]
    for e in entries:
        lines.append(f"## [{e['category']}] {e['topic']}/{e['key']}")
        lines.append(f"- Confidence: {e['confidence']:.2f}")
        lines.append(f"- Observations: {e['observation_count']}")
        lines.append(f"- Source: {e['source']}")
        if e["graduated_to"]:
            lines.append(f"- Graduated to: {e['graduated_to']}")
        lines.append(f"- First seen: {e['first_seen']}")
        lines.append(f"- Last seen: {e['last_seen']}")
        lines.append("")
        lines.append(e["value"])
        lines.append("")

    return "\n".join(lines)


if __name__ == "__main__":
    init_db()
    print(f"Database: {get_db_path()}")
    stats = get_stats()
    print(f"Stats: {stats}")

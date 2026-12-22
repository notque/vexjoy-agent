---
name: debugging
description: "Debugging: find and fix application bugs, guided diagnosis, and post-mortem of failed agent sessions."
user-invocable: false
allowed-tools:
  - Read
  - Grep
  - Glob
  - Bash
  - Edit
  - Write
routing:
  not_for: "code review (use review), building features (use workflow)"
  triggers:
    - "debug"
    - "why is this broken"
    - "find root cause"
    - "reproduce bug"
    - "fix this bug"
    - "not working"
    - "getting an error"
    - "unexpected behavior"
    - "guide debugging"
    - "question-based"
    - "teach debugging"
    - "ask me questions"
    - "help me think through"
    - "guide me"
    - "coaching mode"
    - "teach me to find it"
    - forensics
    - "what went wrong"
    - "why did this fail"
    - "stuck loop"
    - "diagnose workflow"
    - post-mortem
    - "workflow failure"
    - "session crashed"
    - "why is this stuck"
    - "investigate failure"
    - "why did this break"
    - "incident review"
  category: process
  pairs_with:
    - workflow
    - review
---

# Debugging

| Signal | Mode |
|---|---|
| Code fails, errors, or gives a wrong result | **Fix** |
| Guide me, teach debugging, ask me questions, coaching | **Guided** |
| What went wrong, post-mortem, stuck loop, session crashed | **Forensics** |

For an "all green" run that proves nothing, count what ran: a pass over zero
cases is not a pass.

## Fix

Reproduce the failure first and keep the failing command. Change one thing at a
time. Done means the same command now passes, with a non-zero test count.

## Guided

Read the code first, then ask one question at a time. Never state the answer.
After 12 questions without progress, or when the user says "just tell me",
offer to switch to Fix.

## Forensics

Post-mortem of a failed or stuck agent session. Read-only: report and recommend,
even when asked to fix. Look for workflow patterns (the same file edited five
times with no progress), not single tool errors.

1. **Target.** Explicit branch, then current branch, then explicit plan. Read
   the last 50 commits at most.
2. **Plan.** Check `task_plan.md`, `.feature/state/plan/`, and `plan/active/`.
   A missing plan does not end the analysis; the stuck-loop and crash checks
   work without one.
3. **Working tree.** Include orphaned worktrees
   (`git worktree list --porcelain | grep prunable`). Report them as crash
   evidence; do not remove them. When a test run leaves unexpected files, find
   the test with
   `python3 ~/.claude/scripts/find-test-polluter.py --target <path> <test-files...>`.
4. **Run all five checks**, since one problem often causes the next: stuck loop,
   missing artifacts, abandoned work, scope drift, crash or interruption. Give
   each finding a confidence level.
5. **Report**: branch, commit count and plan path; findings, highest confidence
   first; one causal chain tied to commits or files; what to do next. Replace
   credentials with `[REDACTED]` and home paths with `~/`.

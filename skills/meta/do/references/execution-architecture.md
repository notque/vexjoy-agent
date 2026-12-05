# Execution Architecture

**Router → Worker → Skill → Script**

1. **Router** (`/do` or `/d`) classifies request, selects skill + pipeline + stack (no specialist agents; plans/009)
2. **Worker** (the main thread, or a built-in `general-purpose` agent when dispatch pays) executes with the skill, which carries the domain:
   - **Claude Code**: `Agent` tool (`subagent_type`, `isolation: "worktree"`) or JS `Workflow` tool (`fan-out-workflow.js`).
   - **Antigravity CLI (`agy`) / Google AI (Gemini 4 Neon)**: Trivial and Simple run in-thread; Medium uses a single subagent dispatch (`Workspace="inherit"` with `~/.gemini/config/skills/<skill>/SKILL.md` loading); `/teamwork` parallel subagent primitives (`define_subagent`, `invoke_subagent(..., Workspace="branch"|"share")`, `send_message`, `manage_subagents`) or Python `run_workflow` tool (`fan-out-workflow.py`) for Complex/Fan-out tasks, paired with `/goal` completion verification (`antigravity-execution.md`).
3. **Skill** (process) guides workflow, invokes deterministic scripts
4. **Script** (Python CLI) performs mechanical operations

**LLMs orchestrate. Programs execute.** When validation is needed, call a script. When state must persist, write a file.

# Condense

Cut prose filler from `.md` files and keep every instruction.

1. **Scope.** For a glob, list the matches and confirm them. For 10+ files, dispatch one worker per file. Then strip whitespace:

   ```bash
   python3 scripts/check-whitespace.py --fix TARGET   # 0 = clean, 1 = violations fixed
   ```

2. **Condense** each file in place. Record word counts before and after.
   - Keep every instruction, rule, gate, phase, table, code block, command, path, and the frontmatter values. Keep section order, reference loading tables, error handling, and reasons that are not obvious.
   - Cut restatements, motivational framing, reasons for obvious rules, and examples that repeat the text.
   - Before each cut, ask: does the reader lose an instruction, rule, or decision? If so, keep it.
3. **Verify.** Parse the frontmatter. Grep the original for phase names, gate names, and commands, and restore any that are missing:

   ```bash
   python3 -c "import yaml; yaml.safe_load(open('FILE').read().split('---')[1])"
   ```

Report a table of file, words before, words after, and reduction. If a file has nothing to cut, report 0%.

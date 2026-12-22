# Content calendar

`content-calendar.md` in the project root holds all pipeline state. Re-read the file before each operation, and again after you write it.

## Format

```markdown
# YourBlog Content Calendar

## Pipeline Overview
| Stage | Count |
|-------|-------|
| Ideas | 1 |
| Outlined | 1 |
| Drafted | 1 |
| Editing | 1 |
| Ready | 1 |
| Published (this month) | 1 |

## Ideas
- [ ] Hugo partial caching issues

## Outlined
- [ ] **PaperMod customization** (outline: 2025-01-10)

## Drafted
- [ ] **Image optimization workflow** (draft: 2025-01-12)

## Editing
- [ ] **Advanced Hugo templating** (editing: 2025-01-13)

## Ready
- [x] **Hugo build errors** (ready: 2025-01-14)
  - Scheduled: 2025-01-20

## Published
- [x] **First post** (published: 2025-01-01)

## Historical (Archive)
### 2024-12
- Theme setup (2024-12-15)
```

## Rules

- An item moves forward one stage at a time. Stamp the new stage's date (`YYYY-MM-DD`) on each move.
- The checkbox changes to `[x]` on the move from Editing to Ready.
- Update the overview counts on every move. "Published (this month)" counts the current month only. Archived items are not counted.
- Before you add an idea, check all stages for the same title, ignoring case.
- Schedule only Ready items, for today or later.
- Archive a Published item under its `### YYYY-MM` heading when the month ends.
- A status view shows counts, items scheduled in the next 14 days, and work in progress. Flag any item that has sat in one stage for 14 days or more.

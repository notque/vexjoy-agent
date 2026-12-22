# Spec writer

Write a SPEC.md before design. It says what to build and where the edges are,
never how: no code, architecture, or schemas.

1. Read AGENTS.md. Find who benefits and what already exists. Ask once for code
   that already behaves the way the user wants.
2. Write the five sections:

```markdown
# Spec: [Feature Name]

## 1. User Stories
- **US-1**: As a [role], I want [action] so that [benefit].

## 2. Acceptance Criteria
### US-1: [Story title]
- GIVEN [context] WHEN [action] THEN [result]

## 3. Out of Scope
- [Excluded item]: [why]

## 4. Risks & Assumptions
| Risk/Assumption | Impact | Mitigation |
|---|---|---|

## 5. Estimation
| Dimension | Assessment | Justification |
|---|---|---|
| T-shirt size | S / M / L / XL | |
| Files changed | ~N files | |
| Testing complexity | Low / Medium / High | |
```

3. Check the limits:

| Section | Limit |
|---|---|
| User stories | At most 7. More means several specs |
| Acceptance criteria | 2-5 per story, each testable. Replace "fast" or "intuitive" with a number |
| Out of scope | At least 3 items, each with its reason. If you cannot name 3, the scope is not defined yet |
| Estimation | Skip for exploratory work |

4. Save to `.feature/SPEC.md` when `.feature/` exists, else `SPEC.md` at the
   project root. Report the path. Design comes next; the plan phase reads the
   criteria, and the validate phase checks them.

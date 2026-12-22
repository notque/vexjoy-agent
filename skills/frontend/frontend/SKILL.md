---
name: frontend
description: "Frontend: UI design, distinctive visual styles, HTML artifacts and slide decks, Three.js WebGPU, web and React UI work."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Agent
  - Skill
routing:
  force_route: false
  not_for: "game UI and combat rendering (use game-dev), backend work (use workflow), brand or logo design without code, TypeScript race conditions or runtime exceptions (use programming), backend or algorithmic performance in a specific language (use programming)"
  triggers:
    - "design"
    - "design system"
    - "accessibility"
    - "WCAG"
    - "frontend design"
    - "visual identity"
    - "HTML artifact"
    - "make HTML"
    - "self-contained HTML"
    - "threejs"
    - "three.js"
    - "3D web"
    - "3D scene"
    - "WebGL"
    - "WebGPU"
    - "pptx"
    - "powerpoint"
    - "slide deck"
    - "design critique"
    - "react"
    - "next.js"
    - "frontend"
    - ".tsx"
    - "UI"
    - "tailwind"
    - "responsive"
    - "animations"
    - "portfolio"
    - "gallery"
    - "core web vitals"
    - "bundle size"
    - "web performance"
    - "lighthouse"
  category: frontend
  pairs_with:
    - code-quality
    - programming
    - testing
    - game-dev
---

# Frontend Skill

Walk the real task from entry through error recovery, at narrow and wide widths, with realistic content.

## Load first for any UI work

1. Read `skills/shared-patterns/ui-design-judgment.md`. It holds the rules, the tells of generated UI, and the render-and-look loop (section 10). Where a file below conflicts with it, it wins. You can override any default; state the reason.
2. For a game screen (menu, HUD, loading, onboarding, reveal), `skills/shared-patterns/console-game-ui.md` binds. Check it with `scripts/game-ui-check.py`. For games, simulations, and key reveals, also read `skills/shared-patterns/make-the-movie.md`.

## Modes

| Request | What to do |
|---|---|
| Landing, launch, portfolio, campaign, or event page; visual identity | DISTINCTIVE in `references/mode-workflows.md` |
| HTML artifact, HTML report, interactive document, diagram page, slide deck, PDF or PPTX export of one | HTML-ARTIFACT in `references/mode-workflows.md` |
| Three.js with `WebGPURenderer`, TSL, or compute shaders | `references/threejs-builder-refs/webgpu.md` |
| Other Three.js or React Three Fiber work | Ask which one if it is unclear; do not mix an imperative loop with R3F. Keep allocations out of the render loop. Finish with section 10 of the core doc |
| Design critique or accessibility audit | Open the rendered design and run section 10. Report element, problem, effect, and fix, worst first |
| React page or shared-element transitions | `references/typescript-frontend/react-view-transitions.md` |
| Tailwind, design tokens, spacing | House rules below |
| Other React, Next.js, or web performance work | Follow the project's conventions. Measure Lighthouse scores with the `content` skill's PageSpeed script |

## House rules for tokens

- Add a color, spacing value, or font to the theme as a named token the second time it appears. Use an arbitrary value (`[#1a237e]`) only once.
- Snap spacing and font sizes to a 4 px grid. `1px` and `2px` are for borders and outlines. Check with `python3 scripts/design-scale-check.py path/to/styles.css` (exit 1 on violations; `--base 8` or `--allow 1,2` to adjust).
- Design with real content. If the headline or product name does not exist yet, report that as a blocker.

## Scripts

- `scripts-distinctive-frontend-design/`: `validate_design.py`, `css_slop_rules.py`
- `scripts-html-artifact/`: `fill-template.py`, `detect-shape.py`, `assemble-template.py`, `validate-artifact.py`, `to-pdf.py`, `render-github-issues.py`, `pptx-bridge/run-unified.py`
- `templates/`: themes, shapes, components, fonts, print styles, saved layouts
- `agents/html-builder.md`: the worker prompt for HTML artifacts

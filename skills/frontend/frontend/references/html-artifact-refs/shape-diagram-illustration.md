# Shape: diagram

Layout CSS is in `templates/shapes/diagram.css`; `assemble-template.py` injects it. General SVG conventions are in `design-system.md`.

## SVG construction rules

| Element | Pattern |
|---|---|
| viewBox | `0 0 720 320`, or `720 480` for tall |
| Stroke | `1.5` for boxes, `2` for emphasis; `rx="10"` |
| Labels | `font-size="11"`, `font-family="var(--font-mono)"` |
| Node | Fill `color-mix(in srgb, <color> 10%, var(--bg-page))`; stroke the full semantic color |
| Sync arrow | Solid gray line with `marker-end` |
| Async arrow | `stroke-dasharray="6 4"` in the info color |
| Group | Dashed `<rect>` with a low-opacity fill |

Always include a legend and a text label on every node. A clickable node needs `tabindex="0"`, `role="button"`, and an Enter/Space handler. A hover effect needs a click alternative.

## CSS classes

| Class | Purpose |
|---|---|
| `.diagram-container` | Bordered surface with a horizontal scroll fallback |
| `.diagram-legend` | Wrapping legend below the diagram |
| `.figure-grid`, `.figure-panel` | Figure sheet and its cards (SVG, caption, copy button) |
| `.copy-svg-btn` | Copies the SVG markup |
| `.diagram-node` | Clickable SVG group with hover and focus states |
| `.node-detail-panel` | Detail for the clicked node; set `aria-live="polite"` |
| `.callout-dot` | Numbered SVG circle for annotated diagrams |

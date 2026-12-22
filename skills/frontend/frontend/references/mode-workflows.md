# Frontend mode workflows

Read `skills/shared-patterns/ui-design-judgment.md` first. Scripts live under `${CLAUDE_SKILL_DIR}`.

## DISTINCTIVE mode

Output: tokens, base styles, and a rendered page. File names below are in `references/distinctive-frontend-design-refs/`.

1. **Classify the surface.** For a tool, stop here and use `skills/shared-patterns/ui-design-judgment.md`. For a brand page, continue. For a mix, use brand rules on public pages and tool rules in the app.
2. **Brief.** Gather real content. Pick one `macro:*` structure from `macrostructure-catalog.md`. Compare two directions, then commit to one and give the reason.
3. **Type.** Pick a category in `font-catalog.json` that fits the direction (`product_ui_neutral` for tools). Choose one display face and one text face.
4. **Color.** Take the accent from the brand. Without a brand, take a starting hue from `color-inspirations.json`.
5. **Motion.** Use 2-3 motions in total: at most one entrance (500-800 ms), one scroll effect, and one interaction on the primary action.
6. **Stamp.** Make this the first line of the generated CSS:

   ```
   /* vexjoy-design: macro=<id> theme=<name> contrast=<pass|fail> nav=<id> footer=<id> mobile=<pass|fail> */
   ```

   `macro` is the `macro:*` id and `theme` is the palette name. `nav` and `footer` name the pattern, such as `top-bar`, `slim`, or `none`. Set `contrast` to `pass` only after a WCAG AA check, and `mobile` only after you look at 375 px. `validate_design.py` reads the macro id from the stamp when you do not pass `--macrostructure`.
7. **Validate.**

   ```bash
   python3 ${CLAUDE_SKILL_DIR}/scripts-distinctive-frontend-design/validate_design.py \
     --fonts "Display,Body" --palette palette.json --project NAME \
     --macrostructure macro:ID --emitted-css generated.html
   ```

   Add `--animation` when the design has a motion plan. Warnings are advisory. `--strict` exits 1 below 80. An error in the emitted CSS, such as invisible text, exits 1 with or without `--strict`. A score of 70 or more records the project in `references/project-history.json`, which feeds the variety check.
8. **Look, then fix.** Run section 10 of the core doc on the rendered page.

`palette.json` format, as the script reads it:

```json
{
  "palette_name": "Concrete & Voltage",
  "dominant": {"surface": "#E8E6E3", "rationale": "warm concrete gray"},
  "secondary": {"container": "#3A3A3A", "rationale": "charcoal, not pure black"},
  "accent": {"primary": "#FFDE00", "primary_dark": "#CDB100", "rationale": "industrial yellow"},
  "functional": {"success": "#00C853", "error": "#D32F2F"}
}
```

| Warning | Fix |
|---|---|
| `reflexive font pick` | Keep it on a tool. On a brand page, choose from the catalog or give the brand reason |
| `common default palette` | Take the accent from the brand, or say why this is the brand color |
| No dominant/secondary/accent groups | Group the palette as shown above |
| Font pairing or macrostructure matches a recent project | Pick another, or say why the match is right for this brand |

## HTML-ARTIFACT mode

One self-contained `.html` file: inline CSS and JS, no CDN, at most 500 KB. Write it to disk and open it in Chrome. Publish a Claude Artifact only when the user asks for one by name. Use Perses for metrics dashboards.

Scripts below are in `${CLAUDE_SKILL_DIR}/scripts-html-artifact/`.

1. **Check saved templates.** Run `fill-template.py --list`. On a match, fill its slots only (`templates/saved/README.md`) and go to step 5. For a GitHub issue report, run `render-github-issues.py`.
2. **Detect the shape.** Run `detect-shape.py --request "{request}"`. Shapes: `spec`, `code-review`, `prototype`, `report` (default), `editor`, `data-viz`, `diagram`, `deck`.
3. **Assemble.** Run `assemble-template.py --shape {shape} --title "{title}" --components {components}`. Load `references/html-artifact-refs/design-system.md`. For a diagram, also load `references/html-artifact-refs/shape-diagram-illustration.md`.
4. **Generate.** Give a worker `agents/html-builder.md`, the assembled template, and the request.
5. **Validate, then look.** Run `validate-artifact.py {html_file}` and fix every error, in at most 3 rounds. Then run section 10 of the core doc.
6. **Deliver.** Open the file (`open -a "Google Chrome" <file>` on macOS; `google-chrome <file>` on Linux when `$DISPLAY` is set and `$SSH_TTY` is not). Print the absolute path and a one-line summary.
7. **Export, on request only.** PDF: `references/html-artifact-refs/pdf-export.md`. PPTX, deck shape only: `references/html-artifact-refs/pptx-export.md`.

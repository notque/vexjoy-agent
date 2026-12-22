# UI design judgment

Read this before any UI work. Each rule is a default: break it when you can name why it does not fit the product. The rules are for the web. On native platforms, the platform guidelines win.

Weak designs usually fail on content or hierarchy, not color or motion. Fix those first.

## 1. Start from the job and the real content

- Name the one job this screen does and the one action that matters most. If you can't, the screen does too much; split it or ask.
- Boil the screen down to its quintessence: the purest, most concentrated essence of what the app does. UI that is busy for the sake of being busy is a tell of vibe design: panels, stat strips, sidebars, badges, and toolbars that no task needs. For each element, ask whether the user would miss it if it were gone; if not, cut it. Quintessence cuts what you added, never what the brief names.
- Use the word in your own prompts and briefs when you generate or revise UI: "focus on the quintessence of what this app does." It steers a model away from busy output better than "minimal" or "clean", which tend to restyle the clutter instead of removing it.
- Design with real or realistic content: real names, real lengths, real numbers, the longest label. Lorem ipsum and "Item 1" hide every layout problem.
- Match the surface and opening format. Tools and content formats (dashboards, admin, editors, news, docs, directories, resumes) open directly into live content with zero marketing hero banner. Hero-led brand or launch pages abandon the generic 50/50 left-text / right-media split for full-width or depth compositions, pair the headline with at most 25 words of supporting copy and one primary CTA, and omit 3-column or 4-column KPI/spec footer strips.
- Build what the brief asks for, all of it, and nothing it doesn't. Every field, column, section, and state the brief names must appear. Omit invented features, plans, roles, prices, legal details, or claims; if the design needs one, add a visibly marked placeholder (`[Needs real value]`).
- Use the conventions users already know for the platform and the pattern. Put originality in the parts that carry the brand, not in navigation, forms, or tables.

## 2. Hierarchy and layout

- One primary action per region. For mode, filter, or size choices, use toggles, tabs, radios, or `<select>`, not a wall of buttons.
- Start sections with the `<h1>` or `<h2>`: no eyebrow labels, `01`/`02` prefixes, or decorative chips.
- Use one spacing scale (4, 8, 12, 16, 24, 32, 48, 64) and one container level. No cards inside cards.
- At 375 px the page never scrolls sideways, and navigation stays reachable.

## 3. Color, states, and motion

- Without a brand, take the palette from the subject's real materials and audience. Avoid both default looks: dark slate with neon purple, and warm beige with rust.
- Ship dark mode by default, with values of its own. In a standalone HTML file, use `@media (prefers-color-scheme: dark)`.
- Design the loading, empty, error, and long-content states of every data view.
- When one data source fails, drop only that panel and keep the rest working.
- Placeholders show the format (`name@example.com`), not a realistic value.
- In standalone HTML, draw icons as inline SVG. Emoji and icon fonts render as empty boxes when the font is missing.
- Never start a section at `opacity: 0` and wait for a scroll observer: it stays blank in print, in screenshots, and when the script fails.
- Never write `transition: all`. Name the properties, and respect `prefers-reduced-motion`.
- Never invent metrics, testimonials, logos, or user counts.
- For a game screen, [Console game UI](./console-game-ui.md) binds. For key reveals, apply [Make the movie](./make-the-movie.md).

## 4. Typography

- Use at most two font families: one versatile sans for product UI, or a purposeful display-plus-body pair for expressive pages. A well-made system or neutral sans (platform UI font, Inter, Geist) is a good default for tools.
- Lock body copy below the hero to at most 3 font-size tokens (`--text-heading`, `--text-body`, `--text-sm`); add a 4th step only when a dense dashboard or data table requires it. Hero `<h1>` and the navbar wordmark sit outside this ceiling. Ship zero text under `13px` (`0.8125rem`) above the fold.
- Keep body paragraphs and bullet or numbered lists at one uniform scale (no oversized `.lead` paragraph above smaller text, no shrunk lists). Body text 16 px on the web; 14 px is fine for dense tools.
- Line height about 1.5 for body text and 0.95-1.2 for headings. Tighten letter spacing (`-0.02em` to `-0.05em`) on large display headings; never on small text.
- Differentiate `<h3>`, buttons, and labels via weight, family, or color (two or three weights, not five). Set UI labels and table headers in sentence case.
- Use `font-variant-numeric: tabular-nums` in the primary sans for aligned or changing numbers (tables, prices, timers) instead of adding a 3rd monospace font unless building code, docs, or terminal tools. Right-align numeric columns.

## 9. Tells of generated UI

These patterns mark a design as default output. Replace them with deliberate choices:

| Tell | Instead |
|---|---|
| Busy for the sake of being busy: panels, stat strips, sidebars, badges, and toolbars no task needs | The quintessence: keep what serves the one job, cut what the user would not miss |
| Dark slate + neon purple-blue gradients, or warm beige/cream + rust/terracotta overcorrection | Subject-fit palette derived from real materials and audience |
| 50/50 split hero, 3-4 column KPI strip, three feature cards in a row, repeat | Full-width or depth hero (<= 25 words, 1 CTA) on brand pages; direct live content on tools |
| `.eyebrow`/`.kicker` labels, `01`/`02` prefixes, decorative non-interactive chips/badges/tags | Direct `<h1>`/`<h2>` headings, plain metadata, or real interactive filters |
| Button walls for mode, filter, or size selection | One primary CTA per section; toggles, tabs, radios, switches, or `<select>` for choices |
| Emoji as icons; an icon on every heading and bullet | One inline SVG icon set, used where it aids scanning |
| Nested card-in-card cages with shadow, border, and big radius on everything | One container level; spacing and typography for grouping |
| Mixed micro-sizes (< 13px above fold), oversized `.lead`, shrunk lists, 3rd monospace font | 3-size body scale, uniform paragraph/list size, `tabular-nums` in primary sans |
| `transition: all` / `transition-all`, `ease-in`, scroll-hidden `opacity: 0` sections | Explicit `transform`/`opacity`/`clip-path` at `140-240 ms` `cubic-bezier(0.22, 1, 0.36, 1)` |
| Fake stats, testimonials, logos, or `"Get started"` / `"Learn more"` / `"Submit"` | Real data or marked placeholder; outcome-named button labels |

## 10. Look, then fix

Code that compiles is not a finished design. Render it and look.

1. **Render.** Use whatever the harness has: Playwright, chrome-devtools, a browser screenshot tool, or an HTML preview. If none exists, say so and list what the user should check by eye.
2. **Check at three widths** (375 or 390x844 mobile, 768, 1280 desktop) at true desktop height, and in light and dark mode. Inspect both the opening viewport and scrolled below-the-fold sections so lazy content loads and blank bands are caught.
   Run this in the page (Playwright `evaluate`, DevTools console) at each width; every value should be empty or false:

   ```js
   ({
     sideScroll: document.documentElement.scrollWidth > innerWidth,
     hidden: [...document.querySelectorAll('section, main > *')].filter(e => getComputedStyle(e).opacity === '0').map(e => e.className || e.tagName),
     noLabel: [...document.querySelectorAll('input, select, textarea')].filter(e => e.type !== 'hidden' && !e.labels?.length && !e.getAttribute('aria-label')).map(e => e.name || e.id || e.type),
     tinyTargets: [...document.querySelectorAll('button, a, [role=button]')].filter(e => { const r = e.getBoundingClientRect(); return r.width && r.height < 24; }).length,
   })
   ```
3. **Squint test.** Blur your view or shrink the screenshot. The primary element and action should still stand out. If everything is the same gray mass, fix the hierarchy.
4. **Grayscale test.** The order of importance should hold without color.
5. **Edge test.** Load empty, long, and error content. Tab through the page with the keyboard.
6. **Fix the biggest problem first**, in this order: content and job, hierarchy, spacing and alignment, type, color, polish. Re-render after each round. Stop after about three rounds or when the remaining issues are taste, not problems, and report what you'd try next.

Describe findings concretely: element, problem, effect, fix. "The two buttons in the header compete: both are solid primary. Make Export a ghost button." Not "the header could be cleaner."

Visual craft, typography scale, hero composition, and anti-slop rules incorporate patterns adapted from Google DemoLab's `gemini-frontend-design` skill (`https://github.com/google-gemini/demolab`), licensed under Apache-2.0.

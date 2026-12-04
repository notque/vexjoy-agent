# Console game UI standard

Every game we ship, web or native, looks, feels, and sounds like a console
game (Steam, Xbox, PlayStation, Switch), not a website. This binds every game
screen: loading, title, onboarding, menus, HUD, reveals, results, settings,
and overlays. Owner, verbatim: "we want console game style for all of our
games". Game UI is very different from web UI.

Loading screens, onboarding, and menus are the player's first impression.
Most browser games, especially vibe-coded ones, read as websites. Ours must
not.

## The test

Before you build or ship any game screen, ask: **would this exact screen
appear in a shipped Steam or Xbox game?** If no, find the web idiom and remove
it before you tune color, type, or effects. Then load
`skills/frontend/frontend/references/distinctive-frontend-design-refs/game-ui-polish.md`
for restraint, hierarchy, and text-budget rules.

Feel rules (coyote time, hitstop, impact frame, perceived latency, optimistic UI, graceful degradation, progressive disclosure, information scent) live in `interaction-feel.md` in this folder; apply them on every screen alongside the hard rules below.

## Hard rules

| # | Rule | Never ship |
|---|---|---|
| 1 | **One screen, no page scroll.** Every game screen fits the viewport at 1280x720, 1920x1080, and the target phone size. Scale or reflow the layout to fit; scroll only inside a list that the game fiction owns (inventory, roster, log), with controller-friendly paging | A page the player scrolls down to reach content or a button |
| 2 | **No web chrome.** No footers, site headers, nav bars, breadcrumbs, cookie or promo banners, "powered by" lines, credit or broadcast tickers, or version strings. Debug and build info lives behind a dev toggle | A footer of any kind, or a strip that takes space and does nothing for the player |
| 3 | **Tactile buttons with depth.** Buttons are game objects: material, bevel or shadow, a pressed state that moves (translate or scale), a hover or focus highlight, and a disabled state that reads as locked | Flat text-link CTAs, underlined links, SaaS pill buttons, browser-default buttons |
| 4 | **Interaction sound.** Tasteful SFX for focus or hover, confirm, back or cancel, error or locked, and screen transitions, under one master volume that honors mute and a settings toggle. Unlock audio on the first gesture | Silent menus |
| 5 | **Cinematic backgrounds.** Behind title, menus, and loading screens, show a live in-game scene: slow camera move, parallax, ambient particles, or the game's own renderer. Give it a reduced-motion fallback that is still the game world | A static stock image, a flat color, or a CSS gradient behind a menu |
| 6 | **Loading and onboarding are authored.** Branded loading with motion and progress that fits the fiction (tips, lore, a scene), skippable intros, and onboarding taught in play, not as a page of text | A spinner on a blank page, or a wall of instructions |
| 7 | **Controller and keyboard first.** Every screen works with arrows or WASD, Enter or Space to confirm, Esc to back out, and a gamepad (Gamepad API: D-pad or stick to move focus, A to confirm, B to back). Focus is a visible game-style selection, and button prompts match the active device | Mouse-only menus, browser focus rings, Tab order as the only navigation |
| 8 | **Screen transitions, not page loads.** Fades, wipes, slides, or camera moves between screens; state persists; Back returns to where the player was | Hard cuts that flash white, full page reloads, URL-driven navigation the player sees |
| 9 | **No browser tells.** Disable text selection, image drag, and the text cursor on UI; use a game cursor or none; suppress the context menu on game surfaces; keep native scrollbars off game screens | Selectable menu text, draggable logos, blue selection highlights |
| 10 | **Couch-readable.** Short game-signage labels, large type and hit targets, all UI inside a 5% title-safe margin, and contrast that holds over the live background | Small body-copy paragraphs, edge-hugging UI, help text under every item |

## Verify before you report

1. Run the static check and fix every error:
   `python3 scripts/game-ui-check.py <game-ui-dir>` (add `--strict` to fail on
   warnings).
2. Open every changed screen at 1280x720, 1920x1080, and the phone target, and
   confirm no page scroll. With Playwright:

   ```js
   const fits = await page.evaluate(() =>
     document.scrollingElement.scrollHeight <= innerHeight + 1 &&
     !document.querySelector('footer, [role="contentinfo"]'));
   ```

3. Drive every changed screen with keyboard only, then a gamepad if one is
   connected (or the Gamepad API mocked), and confirm each action has sound.
4. Answer the test above for each screen in the report, with a screenshot.

A screen that fails a hard rule is not done, however good it looks.

# Game QA

## Console game UI gate

Every UI change passes `skills/shared-patterns/console-game-ui.md` before it ships:

1. `python3 scripts/game-ui-check.py <ui-dir>` exits 0.
2. Each changed screen fits 1280x720, 1920x1080, and the phone target with no page scroll:

   ```js
   for (const [w, h] of [[1280, 720], [1920, 1080], [390, 844]]) {
     await page.setViewportSize({ width: w, height: h });
     expect(await page.evaluate(() =>
       document.scrollingElement.scrollHeight <= innerHeight + 1 &&
       !document.querySelector('footer, [role="contentinfo"]'))).toBe(true);
   }
   ```

3. Keyboard-only and gamepad navigation reach every action, and each action plays a sound.
4. Break one data source. The rest of the screen keeps working.

Confirm that each automated check ran on a nonzero number of screens or cases.

## Performance gate

Before a release, after a renderer or content change, and on a frame-time regression, run `game-perf-audit.md`. Before a release, also run the matching checks in `game-release-audits.md`.

## Generated scene gate

When code places props, debris, or foliage, check the rules in [world tools](world-tools.md), "Keep generated scenes stable" and "Place objects on the drawn surface":

1. Rebuild with the same seeds and compare the output hash. A changed hash with no intended change means the random streams are coupled.
2. Render a short move at ground level. Look for objects that float above the surface, long objects that rest on one end, and attached growth that hangs clear of its host.

## Scripts

Give the game a test mode behind URL parameters (`?test=1&seed=42`) that fixes the seed and steps frames by hand, so two captures can match.

```bash
# Serve a directory, run a command, and stop the server
python3 skills/game/game-dev/scripts/with_server.py \
  --port 3000 --dir dist/ "npx playwright test tests/visual.spec.js"

# Compare two captures
python3 skills/game/game-dev/scripts/imgdiff.py \
  tests/baseline.png tests/current.png --tolerance 5.0
```

- `with_server.py` binds `127.0.0.1` and returns the command's exit code. If the port is taken, it picks a free port, so read `SERVER_URL` or `SERVER_PORT` from the environment instead of hard-coding the port.
- `imgdiff.py` exits 0 on pass, 1 on fail, and 2 on error. It writes a diff image. Fonts and anti-aliasing differ between machines, so capture the baseline on the machine that runs the check.

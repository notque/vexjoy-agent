// Frame pacing probe for the game performance audit (references/game-perf-audit.md).
// Run during the capture scene: paste into the DevTools console, or from Playwright:
//   const r = await page.evaluate(`${fs.readFileSync(probePath, 'utf8')}; framePacingProbe(30)`);
// Reports frame-time percentiles, hitches (frames over 2x the median), and JS heap.
// GPU timing from a software renderer is invalid; check `renderer` before trusting ms.
function framePacingProbe(seconds = 30) {
  return new Promise((resolve) => {
    const deltas = [];
    let last = performance.now();
    const end = last + seconds * 1000;
    const step = (now) => {
      deltas.push(now - last);
      last = now;
      if (now < end) requestAnimationFrame(step);
      else resolve(summarize(deltas, seconds));
    };
    requestAnimationFrame(step);
  });
}

function summarize(deltas, seconds) {
  const sorted = [...deltas].sort((a, b) => a - b);
  const pct = (q) => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))];
  const median = pct(0.5);
  const total = deltas.reduce((a, b) => a + b, 0);
  const round = (n) => Math.round(n * 100) / 100;
  let renderer = null;
  try {
    const gl = document.createElement('canvas').getContext('webgl2');
    const ext = gl && gl.getExtension('WEBGL_debug_renderer_info');
    renderer = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : null;
  } catch {
    renderer = null;
  }
  const result = {
    frames: deltas.length,
    avgFps: round((1000 * deltas.length) / total),
    medianMs: round(median),
    p99Ms: round(pct(0.99)),
    worstMs: round(sorted[sorted.length - 1]),
    hitchesPerMin: round(deltas.filter((d) => d > 2 * median).length / (seconds / 60)),
    heapMB: performance.memory ? round(performance.memory.usedJSHeapSize / 1048576) : null,
    renderer,
  };
  console.log('[frame-probe]', JSON.stringify(result));
  return result;
}

if (typeof module !== 'undefined') module.exports = { framePacingProbe, summarize };

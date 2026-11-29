// Run: node --test plugins/jev-auto-compact/tests/register.test.mjs
// Verifies register() lifecycle: plugin-trigger skip invariant, fallback for
// non-plugin triggers, skippedAt backoff, and EVIDENCE_MAX ring-buffer eviction.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { register } from '../hooks/jev-auto-compact.mjs';

function makeHarness({ token = '', envError = null, percent = 70, messagesCount = 20, initialEvents = [] } = {}) {
  const handlers = new Map();
  register((name, fn) => handlers.set(name, fn), {});

  const store = new Map([['events', [...initialEvents]]]);
  const logs = [];
  let compactCalls = 0;
  let currentPercent = percent;
  let currentMessagesCount = messagesCount;

  const $ = {
    env: {
      async get(key) {
        if (envError) throw envError;
        return key === 'TYPESAFE_API_KEY' ? token : undefined;
      },
    },
    settings: {
      async read() {
        return { env: {} };
      },
    },
    http: {
      async fetch() {
        throw new Error('unexpected fetch');
      },
    },
    session: {
      async id() { return 'sess-1'; },
      async usage() {
        return {
          context: { tokens: 100000, window: 200000, percent: currentPercent },
          cost: { usd: 1.5 },
        };
      },
      async messages() {
        return Array.from({ length: currentMessagesCount }, (_, i) => ({ role: 'user', text: `m${i}` }));
      },
      async compact() {
        compactCalls++;
      },
    },
    store: {
      async get(k) { return store.get(k); },
      async set(k, v) { store.set(k, v); },
    },
    ui: {
      log(line) { logs.push(line); },
    },
  };

  return {
    $,
    handlers,
    store,
    logs,
    get compactCalls() { return compactCalls; },
    setPercent(p) { currentPercent = p; },
    setMessagesCount(n) { currentMessagesCount = n; },
  };
}

function fakeMessages(n) {
  return Array.from({ length: n }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', text: `msg ${i}` }));
}

test('trigger=plugin with missing api key skips instead of calling next(event) and backs off', async () => {
  const h = makeHarness({ token: '', percent: 65, messagesCount: 20 });
  const onCompact = h.handlers.get('session.compact');
  const onTurnComplete = h.handlers.get('turn.complete');

  let nextCalled = false;
  const res = await onCompact(
    h.$,
    { trigger: 'plugin', messages: fakeMessages(20) },
    async () => { nextCalled = true; return { fallback: true }; },
  );

  assert.equal(nextCalled, false, 'plugin trigger must never delegate to built-in summarizer');
  assert.ok(res && typeof res.skip === 'string', `expected {skip}, got ${JSON.stringify(res)}`);

  const events = h.store.get('events');
  const comp = events.find((e) => e.kind === 'compaction');
  assert.equal(comp.engine, 'skipped');
  assert.equal(comp.note, 'no api key');

  // Backoff: turn.complete with small growth must not re-trigger compact().
  h.setMessagesCount(23); // +3 < 8
  h.setPercent(67);       // +2 < 5
  await onTurnComplete(h.$, {}, async () => ({}));
  assert.equal(h.compactCalls, 0);

  // Growth >= 8 messages lifts backoff and re-triggers compact().
  h.setMessagesCount(28); // +8
  await onTurnComplete(h.$, {}, async () => ({}));
  assert.equal(h.compactCalls, 1);
});

test('trigger=auto with missing api key falls back to next(event) and logs builtin evidence', async () => {
  const h = makeHarness({ token: '', percent: 85, messagesCount: 20 });
  const onCompact = h.handlers.get('session.compact');

  let nextCalled = false;
  const res = await onCompact(
    h.$,
    { trigger: 'auto', messages: fakeMessages(20) },
    async () => { nextCalled = true; return { fallback: true }; },
  );

  assert.equal(nextCalled, true);
  assert.deepEqual(res, { fallback: true });
  const comp = h.store.get('events').find((e) => e.kind === 'compaction');
  assert.equal(comp.engine, 'builtin');
  assert.equal(comp.note, 'no api key');
});

test('trigger=plugin on thrown error skips instead of calling next(event) and sets skippedAt backoff', async () => {
  const h = makeHarness({ envError: new Error('env boom'), percent: 70, messagesCount: 25 });
  const onCompact = h.handlers.get('session.compact');
  const onTurnComplete = h.handlers.get('turn.complete');

  let nextCalled = false;
  const res = await onCompact(
    h.$,
    { trigger: 'plugin', messages: fakeMessages(25) },
    async () => { nextCalled = true; return { fallback: true }; },
  );

  assert.equal(nextCalled, false);
  assert.ok(res && typeof res.skip === 'string' && res.skip.includes('env boom'));
  const comp = h.store.get('events').find((e) => e.kind === 'compaction');
  assert.equal(comp.engine, 'error');
  assert.ok(comp.note.includes('env boom'));

  // Backoff prevents immediate retry on turn.complete.
  h.setMessagesCount(26);
  h.setPercent(72);
  await onTurnComplete(h.$, {}, async () => ({}));
  assert.equal(h.compactCalls, 0);

  // Context percent rise >= 5 lifts backoff.
  h.setPercent(75);
  await onTurnComplete(h.$, {}, async () => ({}));
  assert.equal(h.compactCalls, 1);
});

test('trigger=auto on thrown error falls back to next(event)', async () => {
  const h = makeHarness({ envError: new Error('settings failed'), percent: 80, messagesCount: 20 });
  const onCompact = h.handlers.get('session.compact');

  let nextCalled = false;
  const res = await onCompact(
    h.$,
    { trigger: 'auto', messages: fakeMessages(20) },
    async () => { nextCalled = true; return { fallback: true }; },
  );

  assert.equal(nextCalled, true);
  assert.deepEqual(res, { fallback: true });
  const comp = h.store.get('events').find((e) => e.kind === 'compaction');
  assert.equal(comp.engine, 'error');
});

test('EVIDENCE_MAX evicts oldest records when store exceeds 500 events', async () => {
  const initialEvents = Array.from({ length: 500 }, (_, i) => ({ kind: 'usage', seq: i }));
  const h = makeHarness({ token: '', percent: 50, messagesCount: 10, initialEvents });
  const onTurnComplete = h.handlers.get('turn.complete');

  await onTurnComplete(h.$, {}, async () => ({}));
  const events = h.store.get('events');
  assert.equal(events.length, 500);
  assert.equal(events[0].seq, 1, 'oldest entry (seq 0) should be evicted');
  assert.equal(events[499].phase, 'turn_complete', 'newest entry should be retained');
});

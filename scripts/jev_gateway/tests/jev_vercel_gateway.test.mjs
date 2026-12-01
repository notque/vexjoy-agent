// Run: node --test scripts/jev_gateway/tests/jev_vercel_gateway.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import {
  readInput,
  questionsForGateway,
  headerValue,
  retryAfterSeconds,
  safeErrorReceipt,
  legacyAnswers,
} from '../jev_vercel_gateway.mjs';

test('readInput parses valid JSON payload from string and Buffer chunks', async () => {
  const payload = { state: { text: 'hello' }, questions: { q1: { type: 'noul', instructions: 'ok?' } } };
  const raw = JSON.stringify(payload);
  const stream = Readable.from([Buffer.from(raw.slice(0, 12)), raw.slice(12)]);
  const parsed = await readInput(stream);
  assert.deepEqual(parsed, payload);
});

test('readInput rejects payloads over 2MB cap', async () => {
  const oversized = 'x'.repeat(2_000_001);
  await assert.rejects(
    () => readInput(Readable.from([oversized])),
    /exceeds bridge input limit/,
  );
});

test('readInput rejects non-object JSON payloads', async () => {
  for (const raw of ['[]', 'null', '"string"', '42', 'true']) {
    await assert.rejects(
      () => readInput(Readable.from([raw])),
      /must be an object/,
    );
  }
});

test('readInput rejects missing or non-object questions', async () => {
  for (const payload of [{ state: {} }, { state: {}, questions: null }, { state: {}, questions: [] }, { state: {}, questions: 'bad' }]) {
    await assert.rejects(
      () => readInput(Readable.from([JSON.stringify(payload)])),
      /requires questions/,
    );
  }
});

test('questionsForGateway converts noul to boolean without mutating input', () => {
  const input = {
    q_noul: { type: 'noul', instructions: 'is valid?' },
    q_choice: { type: 'choice', instructions: 'pick', choices: ['a', 'b'] },
    q_score: { type: 'score', instructions: 'rate', criteria: ['low', 'high'] },
  };
  const out = questionsForGateway(input);
  assert.deepEqual(out.q_noul, { type: 'boolean', instructions: 'is valid?' });
  assert.equal(input.q_noul.type, 'noul');
  assert.deepEqual(out.q_choice, input.q_choice);
  assert.deepEqual(out.q_score, input.q_score);
});

test('questionsForGateway rejects non-object question entries', () => {
  assert.throws(() => questionsForGateway({ q1: null }), /Question q1 must be an object/);
  assert.throws(() => questionsForGateway({ q1: [] }), /Question q1 must be an object/);
});

test('headerValue reads Headers-like objects and plain objects case-insensitively', () => {
  const mapHeaders = new Headers({ 'Retry-After': '12' });
  assert.equal(headerValue(mapHeaders, 'retry-after'), '12');
  assert.equal(headerValue({ 'Retry-After': '7' }, 'Retry-After'), '7');
  assert.equal(headerValue({ 'retry-after': '9' }, 'Retry-After'), '9');
  assert.equal(headerValue(null, 'retry-after'), undefined);
  assert.equal(headerValue('not-an-object', 'retry-after'), undefined);
});

test('retryAfterSeconds parses numeric values, HTTP dates, and rejects invalid inputs', () => {
  assert.equal(retryAfterSeconds(5), 5);
  assert.equal(retryAfterSeconds(0), 0);
  assert.equal(retryAfterSeconds('12.5'), 12.5);
  assert.equal(retryAfterSeconds(-3), undefined);
  assert.equal(retryAfterSeconds(''), undefined);
  assert.equal(retryAfterSeconds('   '), undefined);
  assert.equal(retryAfterSeconds('not-a-date'), undefined);
  assert.equal(retryAfterSeconds(null), undefined);
  assert.equal(retryAfterSeconds(undefined), undefined);

  const futureDate = new Date(Date.now() + 10_000).toUTCString();
  const futureSeconds = retryAfterSeconds(futureDate);
  assert.equal(typeof futureSeconds, 'number');
  assert.ok(futureSeconds >= 8 && futureSeconds <= 12, `expected ~10s, got ${futureSeconds}`);

  const pastDate = new Date(Date.now() - 10_000).toUTCString();
  assert.equal(retryAfterSeconds(pastDate), 0);
});

test('safeErrorReceipt extracts status and retry-after while stripping raw body and secrets', () => {
  const leakedMarker = 'sk-' + 'x'.repeat(28);
  const err = new Error(`Provider failed with body: {"value": "${leakedMarker}", "state": "private user text"}`);
  err.statusCode = 429;
  err.responseHeaders = { 'retry-after': '4' };

  const receipt = safeErrorReceipt(err);
  assert.equal(receipt.status, 429);
  assert.equal(receipt.retry_after_seconds, 4);
  assert.equal(receipt.kind, 'gateway');
  assert.equal(receipt.message, 'Vercel AI Gateway request failed');
  assert.ok(!JSON.stringify(receipt).includes(leakedMarker));
  assert.ok(!JSON.stringify(receipt).includes('private user text'));

  // Status via error.response.status and timeout classification
  const timeoutErr = new Error('Request timed out after 5000ms with value ' + leakedMarker);
  timeoutErr.response = { status: 504, headers: new Headers({ 'retry-after': '2' }) };
  const timeoutReceipt = safeErrorReceipt(timeoutErr);
  assert.equal(timeoutReceipt.kind, 'timeout');
  assert.equal(timeoutReceipt.status, 504);
  assert.equal(timeoutReceipt.retry_after_seconds, 2);
  assert.equal(timeoutReceipt.message, 'Vercel AI Gateway request timed out');
  assert.ok(!JSON.stringify(timeoutReceipt).includes(leakedMarker));
});

test('legacyAnswers maps boolean, choice, score, probabilities, and confidence', () => {
  const answers = {
    q_bool: { type: 'boolean', probability: 0.85 },
    q_choice: { type: 'choice', choice: 'yes', probabilities: { yes: 0.8, no: 0.2 } },
    q_score: { type: 'score', score: 2.4, probabilities: { '0': 0.1, '1': 0.1, '2': 0.3, '3': 0.5 } },
  };
  const providerMetadata = {
    typesafe: {
      confidence: {
        q_bool: 0.92,
        q_score: 0.77,
      },
    },
  };
  const legacy = legacyAnswers(answers, providerMetadata);
  assert.deepEqual(legacy, {
    q_bool: { type: 'noul', noul: 0.85, confidence: 0.92 },
    q_choice: { type: 'choice', choice: 'yes', probabilities: { yes: 0.8, no: 0.2 } },
    q_score: {
      type: 'score',
      score: 2.4,
      probabilities: { '0': 0.1, '1': 0.1, '2': 0.3, '3': 0.5 },
      confidence: 0.77,
    },
  });
});

test('legacyAnswers throws on unsupported answer type', () => {
  assert.throws(
    () => legacyAnswers({ q_bad: { type: 'unknown', value: 1 } }),
    /Unsupported Jev answer type for q_bad/,
  );
});

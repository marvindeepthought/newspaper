// O8-3 red tests for the 06:57 IST cron, written from scheduler/README.md, "Morning start" (Role: test-author).
// Run: node --test 'scheduler/*.test.mjs'. fetch is stubbed on globalThis; nothing touches the network.
import { test, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import * as mod from './worker.js';

const TOKEN = 'github_pat_TESTONLY0000000000000000000000000000000000000000000000000000000000000000000';
const ENV = Object.freeze({ GH_TOKEN: TOKEN });
const MORNING = '27 1 * * *';
const EDITION_CRONS = ['37 23 * * *', '37 0 * * *'];
const BODY_MARKER = 'RESPONSE-BODY-MARKER-must-not-be-echoed';
const url = (file) =>
  `https://api.github.com/repos/marvindeepthought/newspaper/actions/workflows/${file}/dispatches`;
const worker = mod.default;

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

// replies: { 'morning.yml': 204 | <status> | 'throw', 'digest.yml': ... }; anything unlisted gets 204.
function stubFetch(replies = {}) {
  const calls = [];
  globalThis.fetch = async (target, init) => {
    const file = String(target).match(/workflows\/([^/]+)\/dispatches$/)?.[1];
    calls.push({ file, url: String(target), init });
    const reply = replies[file] ?? 204;
    if (reply === 'throw') throw new TypeError(`fetch failed for Bearer ${TOKEN}`);
    return new Response(reply === 204 ? null : BODY_MARKER, { status: reply });
  };
  return calls;
}

const run = (cron, env = ENV) =>
  worker.scheduled({ cron, scheduledTime: Date.UTC(2026, 11, 28, 1, 27) }, env, { waitUntil() {} });

async function failure(promise) {
  try {
    await promise;
  } catch (err) {
    assert.ok(err instanceof Error, 'rejects with an Error');
    assert.ok(!err.message.includes(BODY_MARKER), 'response body must not be echoed');
    assert.ok(!err.message.includes(TOKEN), 'token must not be in the error');
    return err.message;
  }
  return assert.fail('scheduled must reject');
}

const names = (file, what) => new RegExp(`${file.replace('.', '\\.')}(?:(?!\\w+\\.yml)[\\s\\S])*${what}`);

test('O8-3 dispatchRequests: the 06:57 cron gives morning.yml then digest.yml on main, no inputs', () => {
  const items = mod.dispatchRequests(MORNING, ENV);
  assert.deepEqual(items.map((i) => String(i.url)), [url('morning.yml'), url('digest.yml')]);
  const expected = Object.fromEntries(new Headers(mod.dispatchRequest(ENV).init.headers));
  for (const { init } of items) {
    assert.equal(init.method, 'POST');
    assert.deepEqual(Object.fromEntries(new Headers(init.headers)), expected);
    assert.equal(init.body, '{"ref":"main"}');
  }
});

test('O8-3 dispatchRequests: any other cron gives only the daily.yml request, as before', () => {
  for (const cron of [...EDITION_CRONS, '0 0 * * *']) {
    assert.deepEqual(mod.dispatchRequests(cron, ENV), [mod.dispatchRequest(ENV)], cron);
  }
});

test('O8-3 dispatchRequests: is pure (no fetch)', () => {
  const calls = stubFetch();
  mod.dispatchRequests(MORNING, ENV);
  assert.equal(calls.length, 0);
});

test('O8-3 scheduled: the 06:57 cron starts morning.yml and digest.yml once each, never daily.yml', async () => {
  const calls = stubFetch();
  await run(MORNING);
  assert.deepEqual(calls.map((c) => c.file).sort(), ['digest.yml', 'morning.yml']);
  for (const c of calls) {
    assert.equal(c.url, url(c.file));
    assert.equal(c.init.body, '{"ref":"main"}');
    assert.equal(new Headers(c.init.headers).get('authorization'), `Bearer ${TOKEN}`);
  }
});

for (const [bad, good] of [['morning.yml', 'digest.yml'], ['digest.yml', 'morning.yml']]) {
  test(`O8-3 scheduled: ${good} is tried when ${bad} answers 403, and the Error names only ${bad}`, async () => {
    const calls = stubFetch({ [bad]: 403 });
    const message = await failure(run(MORNING));
    assert.deepEqual(calls.map((c) => c.file).sort(), ['digest.yml', 'morning.yml']);
    assert.match(message, names(bad, '\\b403\\b'));
    assert.ok(!message.includes(good), message);
  });

  test(`O8-3 scheduled: ${good} is tried when the ${bad} fetch throws`, async () => {
    const calls = stubFetch({ [bad]: 'throw' });
    const message = await failure(run(MORNING));
    assert.deepEqual(calls.map((c) => c.file).sort(), ['digest.yml', 'morning.yml']);
    assert.match(message, names(bad, 'network error'));
    assert.ok(!message.includes(good), message);
  });
}

test('O8-3 scheduled: two failures give one Error naming each file with its own status', async () => {
  stubFetch({ 'morning.yml': 404, 'digest.yml': 500 });
  const message = await failure(run(MORNING));
  assert.match(message, names('morning.yml', '\\b404\\b'));
  assert.match(message, names('digest.yml', '\\b500\\b'));
});

test('O8-3 scheduled: a 200 is a failure too', async () => {
  stubFetch({ 'morning.yml': 200 });
  assert.match(await failure(run(MORNING)), names('morning.yml', '\\b200\\b'));
});

for (const slow of ['morning.yml', 'digest.yml']) {
  test(`O8-3 scheduled: settles only after ${slow} has answered`, async () => {
    let answer;
    const held = new Promise((resolve) => (answer = resolve));
    let asked = false;
    globalThis.fetch = async (target) => {
      if (String(target).includes(slow)) {
        asked = true;
        await held;
      }
      return new Response(null, { status: 204 });
    };
    let settled = false;
    const done = run(MORNING).then(() => (settled = true));
    for (let i = 0; i < 5; i++) await new Promise((resolve) => setImmediate(resolve));
    assert.ok(asked, `${slow} was requested`);
    assert.equal(settled, false);
    answer();
    await done;
  });
}

test('O8-3 scheduled: a missing GH_TOKEN rejects before any call', async () => {
  const calls = stubFetch();
  // Precondition: with the token, this cron does reach both workflows.
  await run(MORNING);
  assert.equal(calls.length, 2);
  await failure(run(MORNING, {}));
  assert.equal(calls.length, 2);
});

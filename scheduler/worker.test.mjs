// O6 red tests for scheduler/worker.js, written from scheduler/README.md only (Role: test-author).
// Run: node --test 'scheduler/*.test.mjs'. fetch is stubbed on globalThis; nothing touches the network.
import { test, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';

const WORKER = fileURLToPath(new URL('./worker.js', import.meta.url));
const TOKEN = 'github_pat_TESTONLY0000000000000000000000000000000000000000000000000000000000000000000';
const ENV = Object.freeze({ GH_TOKEN: TOKEN });
const URL_EXPECTED =
  'https://api.github.com/repos/marvindeepthought/newspaper/actions/workflows/daily.yml/dispatches';
const BODY_MARKER = 'RESPONSE-BODY-MARKER-must-not-be-echoed';
const CONSOLE_METHODS = ['log', 'info', 'warn', 'error', 'debug', 'trace', 'dir'];

async function loadWorker() {
  assert.ok(existsSync(WORKER), 'scheduler/worker.js is missing (O6 not built yet)');
  return import(pathToFileURL(WORKER).href);
}

const realFetch = globalThis.fetch;
const realConsole = Object.fromEntries(CONSOLE_METHODS.map((m) => [m, console[m]]));
afterEach(() => {
  globalThis.fetch = realFetch;
  for (const m of CONSOLE_METHODS) console[m] = realConsole[m];
});

function stubFetch(status, body = BODY_MARKER) {
  const calls = [];
  globalThis.fetch = async (...args) => {
    calls.push(args);
    return new Response(status === 204 ? null : body, {
      status,
      statusText: status === 204 ? 'No Content' : 'Test Status',
    });
  };
  return calls;
}

function stubConsole() {
  const lines = [];
  for (const m of CONSOLE_METHODS) {
    console[m] = (...args) => lines.push(args.map((a) => (typeof a === 'string' ? a : safeString(a))).join(' '));
  }
  return lines;
}

function safeString(value) {
  try {
    return JSON.stringify(value) + String(value) + (value && value.stack ? value.stack : '');
  } catch {
    return String(value);
  }
}

function controller(cron = '37 23 * * *') {
  return { cron, scheduledTime: Date.UTC(2026, 11, 19, 23, 37), noRetry() {} };
}

function ctx() {
  const waited = [];
  return { waitUntil: (p) => waited.push(p), passThroughOnException() {}, waited };
}

function headersOf(init) {
  return new Headers(init.headers);
}

async function bodyText(init) {
  if (typeof init.body === 'string') return init.body;
  return new Response(init.body).text();
}

// Criterion: request URL, method, headers and body exactly as the contract says.

test('O6 request: dispatchRequest URL is the daily.yml dispatches endpoint', async () => {
  const { dispatchRequest } = await loadWorker();
  assert.equal(typeof dispatchRequest, 'function', 'worker.js must export dispatchRequest');
  const { url } = dispatchRequest(ENV);
  assert.equal(String(url), URL_EXPECTED);
});

test('O6 request: method is POST', async () => {
  const { dispatchRequest } = await loadWorker();
  const { init } = dispatchRequest(ENV);
  assert.equal(String(init.method).toUpperCase(), 'POST');
});

test('O6 request: headers are exactly Authorization, Accept, API version, User-Agent (Content-Type allowed)', async () => {
  const { dispatchRequest } = await loadWorker();
  const h = headersOf(dispatchRequest(ENV).init);
  assert.equal(h.get('authorization'), `Bearer ${TOKEN}`);
  assert.equal(h.get('accept'), 'application/vnd.github+json');
  assert.equal(h.get('x-github-api-version'), '2022-11-28');
  assert.equal(h.get('user-agent'), 'newspaper-cron');
  const ct = h.get('content-type');
  if (ct !== null) assert.match(ct, /^application\/json\b/);
  const names = [...h.keys()].sort();
  const allowed = ['accept', 'authorization', 'content-type', 'user-agent', 'x-github-api-version'];
  assert.deepEqual(names.filter((n) => !allowed.includes(n)), [], 'no other headers');
});

test('O6 request: body is {"ref":"main","inputs":{"mode":"run"}}', async () => {
  const { dispatchRequest } = await loadWorker();
  const text = await bodyText(dispatchRequest(ENV).init);
  assert.deepEqual(JSON.parse(text), { ref: 'main', inputs: { mode: 'run' } });
});

test('O6 request: dispatchRequest is pure (no fetch, no console)', async () => {
  const { dispatchRequest } = await loadWorker();
  const calls = stubFetch(204);
  const lines = stubConsole();
  dispatchRequest(ENV);
  assert.equal(calls.length, 0);
  assert.deepEqual(lines, []);
});

test('O6 request: scheduled calls fetch once with what dispatchRequest returns, for both crons', async () => {
  const mod = await loadWorker();
  const expected = mod.dispatchRequest(ENV);
  const expectedBody = JSON.parse(await bodyText(expected.init));
  for (const cron of ['37 23 * * *', '37 0 * * *']) {
    const calls = stubFetch(204);
    await mod.default.scheduled(controller(cron), ENV, ctx());
    assert.equal(calls.length, 1, `one fetch for cron ${cron}`);
    const [url, init] = calls[0];
    assert.equal(String(url), URL_EXPECTED);
    assert.equal(String(init.method).toUpperCase(), 'POST');
    assert.deepEqual(Object.fromEntries(headersOf(init)), Object.fromEntries(headersOf(expected.init)));
    assert.deepEqual(JSON.parse(await bodyText(init)), expectedBody);
  }
});

// Criterion: 204 resolves.

test('O6 status: a 204 reply resolves', async () => {
  const { default: worker } = await loadWorker();
  stubFetch(204);
  await assert.doesNotReject(async () => worker.scheduled(controller(), ENV, ctx()));
});

// Criterion: any non-204 reply throws an Error naming the status, without the body.

for (const status of [200, 401, 403, 404, 422, 500, 503]) {
  test(`O6 status: a ${status} reply rejects with an Error naming ${status} and not the body`, async () => {
    const { default: worker } = await loadWorker();
    stubFetch(status);
    stubConsole();
    let caught;
    try {
      await worker.scheduled(controller(), ENV, ctx());
    } catch (err) {
      caught = err;
    }
    assert.ok(caught instanceof Error, `scheduled must reject with an Error on ${status}`);
    assert.match(caught.message, new RegExp(`\\b${status}\\b`));
    assert.ok(!caught.message.includes(BODY_MARKER), 'response body must not be echoed');
    assert.ok(!caught.message.includes(TOKEN), 'token must not be in the error');
  });
}

// Criterion: the token never appears in console output.

for (const status of [204, 401, 500]) {
  test(`O6 secret: the token never reaches the console (reply ${status})`, async () => {
    const mod = await loadWorker();
    const calls = stubFetch(status);
    const lines = stubConsole();
    const c = ctx();
    try {
      mod.dispatchRequest(ENV);
      await mod.default.scheduled(controller(), ENV, c);
      await Promise.allSettled(c.waited);
    } catch {
      // the status tests check the throw; this test checks only the console
    }
    assert.equal(calls.length, 1, 'scheduled must have reached fetch, so the path was exercised');
    for (const line of lines) {
      assert.ok(!line.includes(TOKEN), 'token logged');
      assert.ok(!line.includes(TOKEN.slice(0, 24)), 'part of the token logged');
    }
  });
}

// Criterion: no public HTTP surface (no fetch handler, or 404 for everything without calling out).

test('O6 surface: no fetch handler, or one that answers 404 and calls nothing', async () => {
  const { default: worker } = await loadWorker();
  assert.equal(typeof worker.scheduled, 'function', 'default export must have scheduled');
  // Precondition: the scheduled handler is the one way to reach GitHub (not a stub).
  const viaCron = stubFetch(204);
  await worker.scheduled(controller(), ENV, ctx());
  assert.equal(viaCron.length, 1, 'scheduled must call fetch once');
  if (worker.fetch === undefined) return;
  const calls = stubFetch(204);
  for (const [method, path] of [['GET', '/'], ['POST', '/'], ['POST', '/dispatch'], ['GET', '/__scheduled']]) {
    const res = await worker.fetch(new Request(`https://newspaper-cron.example${path}`, { method }), ENV, ctx());
    assert.equal(res.status, 404, `${method} ${path}`);
  }
  assert.equal(calls.length, 0, 'the fetch handler must not call GitHub');
});

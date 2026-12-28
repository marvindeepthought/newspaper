// O6 red tests for scheduler/wrangler.toml, written from scheduler/README.md only (Role: test-author).
// Run: node --test 'scheduler/*.test.mjs'. A small line parser; no TOML package, no network.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const TOML = fileURLToPath(new URL('./wrangler.toml', import.meta.url));
const CRONS = ['37 23 * * *', '37 0 * * *', '27 1 * * *']; // the third: O8-3 (README, "Morning start")

function readToml() {
  assert.ok(existsSync(TOML), 'scheduler/wrangler.toml is missing (O6 not built yet)');
  return readFileSync(TOML, 'utf8');
}

function stripComments(text) {
  return text
    .split('\n')
    .map((line) => line.replace(/\s+#.*$/, '').replace(/^\s*#.*$/, ''))
    .join('\n');
}

// Top-level keys: the lines before the first [table] header.
function topLevel(text) {
  const out = {};
  for (const line of stripComments(text).split('\n')) {
    if (/^\s*\[/.test(line)) break;
    const m = line.match(/^\s*([A-Za-z0-9_]+)\s*=\s*"([^"]*)"\s*$/);
    if (m) out[m[1]] = m[2];
  }
  return out;
}

function triggersCrons(text) {
  const body = stripComments(text);
  const m = body.match(/^\s*\[triggers\]\s*$([\s\S]*?)(?=^\s*\[|$(?![\s\S]))/m);
  assert.ok(m, '[triggers] table missing');
  const c = m[1].match(/^\s*crons\s*=\s*\[([\s\S]*?)\]/m);
  assert.ok(c, 'crons missing under [triggers]');
  return [...c[1].matchAll(/"([^"]*)"/g)].map((x) => x[1]);
}

// A daily cron "M H * * *" in UTC, shown as HH:MM in Asia/Kolkata on a fixed date.
function istTime(cron) {
  const f = cron.trim().split(/\s+/);
  assert.equal(f.length, 5, `cron "${cron}" must have 5 fields`);
  assert.deepEqual(f.slice(2), ['*', '*', '*'], `cron "${cron}" must run every day`);
  const [min, hour] = f.slice(0, 2).map(Number);
  const when = new Date(Date.UTC(2026, 11, 19, hour, min));
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(when);
}

// Criterion: name, main and compatibility_date.

test('O6 wrangler: name is newspaper-cron, main is worker.js, compatibility_date is a fixed date', () => {
  const top = topLevel(readToml());
  assert.equal(top.name, 'newspaper-cron');
  assert.equal(top.main, 'worker.js');
  assert.match(top.compatibility_date ?? '', /^\d{4}-\d{2}-\d{2}$/);
});

// Criterion: crons are exactly the three UTC strings and map to 05:07, 06:07 and (O8-3) 06:57 IST.

test('O6 wrangler: [triggers] crons are exactly "37 23 * * *", "37 0 * * *" and "27 1 * * *" (O8-3)', () => {
  assert.deepEqual(triggersCrons(readToml()), CRONS);
});

test('O6 wrangler: the crons fire at 05:07, 06:07 and 06:57 Asia/Kolkata (O8-3)', () => {
  const times = triggersCrons(readToml()).map(istTime).sort();
  assert.deepEqual(times, ['05:07', '06:07', '06:57']);
});

test('O6 wrangler: the expected UTC crons themselves map to 05:07, 06:07 and 06:57 IST (helper check)', () => {
  // Guards the helper above against a wrong zone; independent of wrangler.toml.
  assert.deepEqual(CRONS.map(istTime), ['05:07', '06:07', '06:57']);
  readToml();
});

// Criterion: no account id and nothing secret-looking in the file.

test('O6 wrangler: no account_id and no secret-looking values', () => {
  const text = readToml();
  const banned = [
    [/^\s*account_id\s*=/im, 'account_id'],
    [/\bapi_token\b/i, 'api_token'],
    [/^\s*GH_TOKEN\s*=/im, 'GH_TOKEN value'],
    [/\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}/, 'GitHub classic token'],
    [/github_pat_[A-Za-z0-9_]{20,}/, 'GitHub fine-grained token'],
    [/\b[0-9a-f]{32}\b/i, '32-hex id (account id shape)'],
    [/Bearer\s+\S+/i, 'bearer credential'],
    [/^\s*\[vars\][\s\S]*?(token|secret|key|password)\s*=/im, 'secret in [vars]'],
  ];
  for (const [re, what] of banned) assert.doesNotMatch(text, re, `wrangler.toml holds ${what}`);
});

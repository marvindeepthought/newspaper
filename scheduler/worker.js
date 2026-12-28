// O6: Cloudflare Worker cron that starts daily.yml (mode run) on main at 05:07 and 06:07 IST.
// At 06:57 IST it starts morning.yml and digest.yml instead (issue O8).
// Contract: scheduler/README.md. GH_TOKEN is a Worker secret; it is never logged.

const WORKFLOWS_URL = 'https://api.github.com/repos/marvindeepthought/newspaper/actions/workflows';
const MORNING_CRON = '27 1 * * *';

function request(file, body, env) {
  return {
    url: `${WORKFLOWS_URL}/${file}/dispatches`,
    init: {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${env.GH_TOKEN}`,
        Accept: 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'newspaper-cron',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
    },
  };
}

export function dispatchRequest(env) {
  return request('daily.yml', { ref: 'main', inputs: { mode: 'run' } }, env);
}

export function dispatchRequests(cron, env) {
  if (cron !== MORNING_CRON) return [dispatchRequest(env)];
  return ['morning.yml', 'digest.yml'].map((file) => request(file, { ref: 'main' }, env));
}

const fileOf = (url) => url.split('/').at(-2);

// null when GitHub accepted the dispatch, else what failed. Never the body or the token.
async function send({ url, init }) {
  try {
    const res = await fetch(url, init);
    return res.status === 204 ? null : `${fileOf(url)} ${res.status}`;
  } catch {
    return `${fileOf(url)} network error`;
  }
}

export default {
  // Awaited, so a failure shows as a failed cron invocation. Every item is tried, whatever the others do.
  async scheduled(controller, env, ctx) {
    if (!env || !env.GH_TOKEN) {
      throw new Error('GH_TOKEN secret is not set on the Worker');
    }
    const results = await Promise.all(dispatchRequests(controller.cron, env).map(send));
    const failed = results.filter((r) => r !== null);
    if (failed.length > 0) {
      throw new Error(`GitHub dispatch failed: ${failed.join(', ')}`);
    }
  },

  // No public HTTP surface: every request gets 404 and nothing is called.
  async fetch() {
    return new Response('Not found', { status: 404 });
  },
};

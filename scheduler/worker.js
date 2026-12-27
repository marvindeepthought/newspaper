// O6: Cloudflare Worker cron that starts daily.yml (mode run) on main at 05:07 and 06:07 IST.
// Contract: scheduler/README.md. GH_TOKEN is a Worker secret; it is never logged.

const DISPATCH_URL =
  'https://api.github.com/repos/marvindeepthought/newspaper/actions/workflows/daily.yml/dispatches';

export function dispatchRequest(env) {
  return {
    url: DISPATCH_URL,
    init: {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${env.GH_TOKEN}`,
        Accept: 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'newspaper-cron',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ ref: 'main', inputs: { mode: 'run' } }),
    },
  };
}

export default {
  // Same request for both crons; awaited so a failure shows as a failed cron invocation.
  async scheduled(controller, env, ctx) {
    if (!env || !env.GH_TOKEN) {
      throw new Error('GH_TOKEN secret is not set on the Worker');
    }
    const { url, init } = dispatchRequest(env);
    const res = await fetch(url, init);
    if (res.status !== 204) {
      throw new Error(`GitHub dispatch failed: ${res.status}`);
    }
  },

  // No public HTTP surface: every request gets 404 and nothing is called.
  async fetch() {
    return new Response('Not found', { status: 404 });
  },
};

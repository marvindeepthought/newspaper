// O8-5: scripts/live-check.mjs, run as a child process against a small server on 127.0.0.1 (Role: test-author).
// Contract: pipeline/README.md, "Morning check (issue O8)". The script opens its own browser: WebKit in CI,
// Chromium with PW_BROWSER=chromium. A try without a card takes the script's own 15 s, hence the long timeouts.
import { expect, test } from "@playwright/test";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { fileURLToPath } from "node:url";

test.describe.configure({ mode: "parallel" });

const SCRIPT = fileURLToPath(new URL("../../scripts/live-check.mjs", import.meta.url));
const CARD = '<article data-testid="card"><h2 data-testid="card-headline">Story 1 headline</h2></article>';
const EMPTY_HEADLINE = '<article data-testid="card"><h2 data-testid="card-headline"> </h2>Some text</article>';
const HIDDEN_CARD = `<div style="display:none">${CARD}</div>`;
const NO_CARD = '<p data-testid="edition-state">Edition delayed.</p>';

interface Report {
  now: string;
  zone: string;
  agent: string;
  marked: boolean;
}

interface Result {
  code: number | null;
  stdout: string;
  stderr: string;
  loads: number;
  reports: Report[];
}

/** Serve bodies[n] to the n-th page load (the last one repeats) and run the script against it. */
async function liveCheck(...bodies: string[]): Promise<Result> {
  let loads = 0;
  const reports: Report[] = [];
  const server = createServer((req, res) => {
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    if (url.pathname === "/report") {
      reports.push(JSON.parse(url.searchParams.get("r") ?? "null") as Report);
      res.writeHead(204).end();
    } else if (url.pathname === "/") {
      const body = bodies[Math.min(loads, bodies.length - 1)];
      loads += 1;
      res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      // Reports what the page sees before it shows anything, so a passing try has always reported.
      res.end(`<!doctype html><html lang="en"><body><main id="root"></main><script>
        const r = { now: new Date().toISOString(), zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
          agent: navigator.userAgent, marked: localStorage.getItem("seen") !== null };
        localStorage.setItem("seen", "1");
        fetch("/report?r=" + encodeURIComponent(JSON.stringify(r))).then(() => {
          document.getElementById("root").innerHTML = ${JSON.stringify(body)};
        });
      </script></body></html>`);
    } else {
      res.writeHead(404).end();
    }
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const { port } = server.address() as AddressInfo;
    const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !/_proxy$/i.test(k)));
    const child = spawn(process.execPath, [SCRIPT, `http://127.0.0.1:${port}`], { env });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (d: Buffer) => (stdout += d.toString()));
    child.stderr.on("data", (d: Buffer) => (stderr += d.toString()));
    const code = await new Promise<number | null>((resolve, reject) => {
      child.on("error", reject);
      child.on("close", resolve);
    });
    return { code, stdout, stderr, loads, reports };
  } finally {
    server.closeAllConnections();
    server.close();
  }
}

const istDate = (d: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(d);

test("O8-5 live-check: a card with a headline passes on the first try", async () => {
  test.setTimeout(60_000);
  const r = await liveCheck(CARD);
  expect(r.code, r.stderr).toBe(0);
  expect(r.stdout.trim()).toBe("app-opens");
  expect(r.loads).toBe(1);
});

test("O8-5 live-check: the page sees 07:01 IST today, zone Asia/Kolkata, on an iPhone", async () => {
  test.setTimeout(60_000);
  const before = istDate(new Date());
  const r = await liveCheck(CARD);
  const after = istDate(new Date());
  expect(r.code, r.stderr).toBe(0);
  expect(r.reports).toHaveLength(1);
  const { now, zone, agent } = r.reports[0];
  const ist = new Date(Date.parse(now) + 5.5 * 3600_000).toISOString();
  expect(ist.slice(11, 16)).toBe("07:01");
  expect([before, after]).toContain(ist.slice(0, 10)); // the same date unless the test crosses midnight IST
  expect(["Asia/Kolkata", "Asia/Calcutta"]).toContain(zone);
  expect(agent).toContain("iPhone");
});

test("O8-5 live-check: a failed first try and a good second one pass, in a fresh context", async () => {
  test.setTimeout(90_000);
  const r = await liveCheck(NO_CARD, CARD);
  expect(r.code, r.stderr).toBe(0);
  expect(r.stdout.trim()).toBe("app-opens");
  expect(r.loads).toBe(2);
  expect(r.reports.map((x) => x.marked)).toEqual([false, false]);
});

for (const [what, body] of [
  ["no card shows", NO_CARD],
  ["the headline is empty", EMPTY_HEADLINE],
  ["the card is not visible", HIDDEN_CARD],
] as const) {
  test(`O8-5 live-check: fails after exactly two tries when ${what}`, async () => {
    test.setTimeout(120_000);
    const r = await liveCheck(body);
    expect(r.stdout.trim(), r.stderr).toMatch(/^app-wont-open: \S.*$/);
    expect(r.code).toBe(1);
    expect(r.loads).toBe(2);
  });
}

// A9: a new version shows on the first open (docs/issues.md, A9-1 to A9-4).
//
// Three builds of the app are made into temporary folders and served, one after
// the other, from a small server at one origin per test:
//  - "legacy": what phones have today. Its own copy of the pre-A9 registration and
//    service worker options, so it stays the old kind after the fix lands.
//  - "current": the checked-out app, through its real vite.config.ts.
//  - "next": the same with another version string, i.e. the deploy after this one.
// They differ in the version constant, so in the hashed bundle name, index.html and
// the precache list in sw.js, as two real deploys do.
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import preact from "@preact/preset-vite";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer, type Server, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { build, type InlineConfig } from "vite";
import { VitePWA } from "vite-plugin-pwa";
import { makeEdition, readEvents, setClock, swipe } from "../helpers";

const APP = fileURLToPath(new URL("../..", import.meta.url));
const DATE = "2026-12-11";
/** How long "no further reload" is watched for. The only fixed waits in this file. */
const QUIET_MS = 2_500;
/** An update check, install and reload; browsers may delay the check by a second or more. */
const UPDATE_MS = 15_000;

// ---------------------------------------------------------------- the versions

type VersionName = "legacy" | "current" | "next";
interface Version {
  dir: string;
  /** Path of the entry script in this version's index.html. */
  bundle: string;
}

/** src/main.tsx as it was before A9 (commit ff21bb8). */
const LEGACY_MAIN = `
import { render } from "preact";
import { registerSW } from "virtual:pwa-register";
import { App } from "./App";
import "./app.css";
registerSW({ immediate: true });
render(<App />, document.getElementById("app"));
`;

/** The service worker options of vite.config.ts before A9, pinned here on purpose. */
const legacyConfig: InlineConfig = {
  configFile: false,
  define: { __APP_VERSION__: JSON.stringify("0.0.0+legacy") },
  plugins: [
    {
      name: "legacy-main",
      enforce: "pre",
      load: (id) => (id.split("?")[0].endsWith("/src/main.tsx") ? LEGACY_MAIN : null),
    },
    preact(),
    VitePWA({
      registerType: "autoUpdate",
      injectRegister: false,
      manifest: { name: "Newspaper", short_name: "Newspaper", start_url: "/", display: "standalone" },
      workbox: {
        globPatterns: ["**/*.{js,css,html,svg,webmanifest}"],
        navigateFallback: "/index.html",
        navigateFallbackDenylist: [/^\/editions\//],
        runtimeCaching: [],
      },
    }),
  ],
};

const CONFIGS: Record<VersionName, InlineConfig> = {
  legacy: legacyConfig,
  current: {},
  next: { define: { __APP_VERSION__: JSON.stringify("0.0.0+next") } },
};

const bundleOf = (html: string) => /src="(\/assets\/[^"]+\.js)"/.exec(html)?.[1] ?? "no bundle";

// Two openings, an update and the quiet waits; the default 30 s is tight on a slow runner.
test.describe.configure({ timeout: 60_000 });

let tmp: string;
let versions: Record<VersionName, Version>;

test.beforeAll(async () => {
  tmp = mkdtempSync(join(tmpdir(), "a9-"));
  // Playwright sets NODE_ENV=test, which would make these development builds.
  const nodeEnv = process.env.NODE_ENV;
  process.env.NODE_ENV = "production";
  try {
    const made: Partial<Record<VersionName, Version>> = {};
    for (const name of ["legacy", "current", "next"] as const) {
      const dir = join(tmp, name);
      await build({ root: APP, logLevel: "error", ...CONFIGS[name], build: { outDir: dir, emptyOutDir: true } });
      made[name] = { dir, bundle: bundleOf(readFileSync(join(dir, "index.html"), "utf8")) };
    }
    versions = made as Record<VersionName, Version>;
  } finally {
    process.env.NODE_ENV = nodeEnv;
  }
  const all = Object.values(versions);
  expect(new Set(all.map((v) => v.bundle)).size, "each version has its own bundle").toBe(3);
  for (const v of all) {
    expect(readFileSync(join(v.dir, "sw.js"), "utf8"), "sw.js precaches its version").toContain(v.bundle.slice(1));
  }
  // The old kind of worker: it only skips waiting when a page asks it to, and never claims.
  const legacySw = readFileSync(join(versions.legacy.dir, "sw.js"), "utf8");
  expect(legacySw.replace(/"SKIP_WAITING"===\w+\.data\.type&&self\.skipWaiting\(\)/, "")).not.toMatch(/skipWaiting/);
  expect(legacySw).not.toMatch(/clientsClaim|clients\.claim/);
});

test.afterAll(() => {
  if (tmp) rmSync(tmp, { recursive: true, force: true });
});

// ------------------------------------------------------------------ the server

const TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".webmanifest": "application/manifest+json",
};

/** One origin whose deployed version can change. It also serves the day's edition. */
class Site {
  private live: VersionName = "legacy";
  private down = false;
  private holding = false;
  private held: (() => void)[] = [];
  private readonly server: Server = createServer((req, res) => {
    const path = new URL(req.url ?? "/", "http://localhost").pathname;
    if (this.down) return void req.socket.destroy();
    if (path === "/sw.js" && this.holding) return void this.held.push(() => this.answer(path, res));
    this.answer(path, res);
  });

  async start() {
    await new Promise<void>((done) => this.server.listen(0, "localhost", done));
  }

  get origin() {
    return `http://localhost:${(this.server.address() as AddressInfo).port}`;
  }

  deploy(name: VersionName) {
    this.live = name;
  }

  /** Keeps update checks waiting, so a test decides when the new version arrives. */
  holdWorker() {
    this.holding = true;
  }

  heldChecks() {
    return this.held.length;
  }

  releaseWorker() {
    this.holding = false;
    for (const answer of this.held.splice(0)) answer();
  }

  /** From now on every request fails, as with no network. */
  goDown() {
    this.down = true;
    this.server.closeAllConnections();
  }

  async stop() {
    this.server.closeAllConnections();
    await new Promise((done) => this.server.close(done));
  }

  private answer(path: string, res: ServerResponse) {
    if (path === `/editions/${DATE}.json`) {
      res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-cache" });
      return void res.end(JSON.stringify(makeEdition({ date: DATE, count: 6 })));
    }
    const { dir } = versions[this.live];
    const file = resolve(dir, `.${path === "/" ? "/index.html" : path}`);
    let body: Buffer;
    try {
      if (!file.startsWith(dir + sep)) throw new Error("outside the site");
      body = readFileSync(file);
    } catch {
      res.writeHead(404, { "Content-Type": "text/plain" });
      return void res.end("Not found");
    }
    res.writeHead(200, {
      "Content-Type": TYPES[extname(file)] ?? "application/octet-stream",
      // As app/public/_headers and Cloudflare Pages' default have it.
      "Cache-Control": path.startsWith("/assets/")
        ? "public, max-age=31536000, immutable"
        : "public, max-age=0, must-revalidate",
    });
    res.end(body);
  }
}

let site: Site;
test.beforeEach(async () => {
  site = new Site();
  await site.start();
});
test.afterEach(async () => {
  await site.stop();
});

// ------------------------------------------------------------------- the phone

interface OpenApp {
  page: Page;
  /** Documents loaded in this opening of the app: 1 is the opening itself, each reload adds one. */
  loads: () => number;
}

/** Opens the app in a new page, at `time` IST on the edition's day. */
async function openApp(context: BrowserContext, time: string): Promise<OpenApp> {
  const page = await context.newPage();
  await setClock(page, `${DATE}T${time}:00+05:30`);
  let loads = 0;
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) loads += 1;
  });
  await page.goto(site.origin);
  return { page, loads: () => loads };
}

/** The entry script of the document on screen. */
const runningBundle = (page: Page) =>
  page.evaluate(() => {
    const script = document.querySelector('script[type="module"][src]');
    return script && new URL((script as HTMLScriptElement).src).pathname;
  });

/** Where the page's service worker stands. */
const workerState = (page: Page) =>
  page.evaluate(async () => {
    const reg = await navigator.serviceWorker.getRegistration();
    return {
      active: reg?.active?.state ?? null,
      pending: Boolean(reg?.installing ?? reg?.waiting),
      controlsPage: Boolean(reg?.active) && navigator.serviceWorker.controller === reg?.active,
    };
  });

const CONTROLLED = { active: "activated", pending: false, controlsPage: true };

/** Installs `name` as a phone has it: opened once, then opened again under its worker, then closed. */
async function install(context: BrowserContext, name: VersionName) {
  site.deploy(name);
  const first = await openApp(context, "07:10");
  await expect.poll(async () => (await workerState(first.page)).active, { timeout: UPDATE_MS }).toBe("activated");
  await first.page.close();
  const second = await openApp(context, "07:15");
  await expect(second.page.getByTestId("card")).toBeVisible();
  expect(await workerState(second.page), "the installed version controls the page").toEqual(CONTROLLED);
  expect(await runningBundle(second.page)).toBe(versions[name].bundle);
  return second;
}

/** The open app moved itself to `name`, under that version's worker, with one reload. */
async function expectUpdated({ page, loads }: OpenApp, name: VersionName) {
  // A page in the middle of reloading can't be evaluated; that reads as "not yet".
  await expect
    .poll(() => runningBundle(page).catch(() => "reloading"), {
      message: `the open app ends on the ${name} version`,
      timeout: UPDATE_MS,
    })
    .toBe(versions[name].bundle);
  await expect.poll(() => workerState(page).catch(() => null), { timeout: UPDATE_MS }).toEqual(CONTROLLED);
  await page.waitForTimeout(QUIET_MS);
  expect(loads(), "the opening plus exactly one reload").toBe(2);
  expect(await workerState(page)).toEqual(CONTROLLED);
}

/** With the site gone, the page's worker answers with `name`'s shell: it is that version's worker. */
async function expectWorkerServes(page: Page, name: VersionName) {
  site.goDown();
  const html = await page.evaluate(async () => (await fetch("/index.html", { cache: "no-store" })).text());
  expect(bundleOf(html)).toBe(versions[name].bundle);
}

const position = (page: Page) => page.getByTestId("card").getAttribute("data-position");

async function swipeTo(page: Page, n: number) {
  await swipe(page, "left");
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", String(n));
}

async function saveCard(page: Page) {
  const save = page.getByRole("button", { name: "Save", exact: true });
  await save.click();
  await expect(save).toHaveAttribute("aria-pressed", "true");
}

// ------------------------------------------------------------------- the tests

const UPDATES: { from: VersionName; to: VersionName; what: string }[] = [
  { from: "legacy", to: "current", what: "from the version phones have today" },
  { from: "current", to: "next", what: "from this version to the one after it" },
];

for (const { from, to, what } of UPDATES) {
  test(`A9-1 opening the app once ends on the newer version, with one reload, ${what}`, async ({ context }) => {
    await (await install(context, from)).page.close();
    site.deploy(to);

    const app = await openApp(context, "07:30");
    await expectUpdated(app, to);
    await expect(app.page.getByTestId("card")).toBeVisible();
    await expectWorkerServes(app.page, to);
  });

  test(`A9-2 the reload keeps the card, saved stories and events, ${what}`, async ({ context }) => {
    const before = await install(context, from);
    await swipeTo(before.page, 2);
    await saveCard(before.page);
    await swipeTo(before.page, 3);
    await before.page.close();

    // The new version arrives only after the reader has read on in this opening.
    site.deploy(to);
    site.holdWorker();
    const app = await openApp(context, "07:30");
    await expect(app.page.getByTestId("card")).toHaveAttribute("data-position", "3");
    await swipeTo(app.page, 4);
    await saveCard(app.page);
    await expect.poll(() => site.heldChecks(), { message: "the app checks for an update", timeout: UPDATE_MS }).toBeGreaterThan(0);
    expect(await runningBundle(app.page)).toBe(versions[from].bundle);
    // Card 4 and its save are logged before the update lands.
    await expect
      .poll(async () => {
        const events = await readEvents(app.page);
        return events.some((e) => e.name === "card_shown" && (e.fields as { position?: number }).position === 4);
      })
      .toBe(true);
    const logged = await readEvents(app.page);

    site.releaseWorker();
    await expectUpdated(app, to);

    await expect(app.page.getByTestId("card")).toBeVisible();
    expect(await position(app.page), "back on the card the reader was on").toBe("4");
    await expect(app.page.getByRole("button", { name: "Save", exact: true })).toHaveAttribute("aria-pressed", "true");
    const after = new Map((await readEvents(app.page)).map((e) => [e.event_id, e]));
    for (const row of logged) expect(after.get(row.event_id), `event ${String(row.name)}`).toEqual(row);
    await app.page.getByRole("button", { name: "Saved" }).click();
    const saved = app.page.getByTestId("saved-item-headline");
    await expect(saved).toHaveText(["Story 4 headline", "Story 2 headline"]);
  });

  test(`A9-4 the app opens offline after the update, ${what}`, async ({ context }) => {
    await (await install(context, from)).page.close();
    site.deploy(to);
    const app = await openApp(context, "07:30");
    await expectUpdated(app, to);
    await expect(app.page.getByTestId("card")).toBeVisible();
    await app.page.close();

    site.goDown();
    const offline = await openApp(context, "07:45");
    await expect(offline.page.getByTestId("card")).toBeVisible();
    expect(await runningBundle(offline.page)).toBe(versions[to].bundle);
    expect(await workerState(offline.page)).toEqual(CONTROLLED);
    await offline.page.waitForTimeout(QUIET_MS);
    expect(offline.loads(), "no reload while offline").toBe(1);
  });
}

test("A9-3 a first-ever visit never reloads the page", async ({ context }) => {
  site.deploy("current");
  const { page, loads } = await openApp(context, "07:10");
  await expect(page.getByTestId("card")).toBeVisible();
  // The worker is installed and running, which is when a wrong reload would come.
  await expect.poll(async () => (await workerState(page)).active, { timeout: UPDATE_MS }).toBe("activated");
  await page.waitForTimeout(QUIET_MS);
  expect(loads()).toBe(1);
});

test("A9-3 opening the app when nothing changed never reloads the page", async ({ context }) => {
  await (await install(context, "current")).page.close();

  const { page, loads } = await openApp(context, "07:30");
  await expect(page.getByTestId("card")).toBeVisible();
  expect(await workerState(page)).toEqual(CONTROLLED);
  // A full update check, whatever delay the browser puts on its own.
  await page.evaluate(async () => {
    await (await navigator.serviceWorker.getRegistration())!.update();
  });
  await page.waitForTimeout(QUIET_MS);
  expect(loads()).toBe(1);
  expect(await workerState(page), "still the same worker, none waiting").toEqual(CONTROLLED);
});

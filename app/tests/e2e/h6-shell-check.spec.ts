// H6 check: "no third-party scripts or fonts", and the PWA shell (vite-plugin-pwa)
// on the production build. Green as soon as the H2/H6 shell builds; a guard after.
import { expect, test } from "@playwright/test";
import { serveEditions, setClock } from "../helpers";

test("no third-party scripts or fonts: the shell requests only its own origin", async ({ page, baseURL }) => {
  const origin = new URL(baseURL!).origin;
  const foreign: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.protocol.startsWith("http") && u.origin !== origin) foreign.push(r.url());
  });
  await setClock(page, "2026-12-11T07:30:00+05:30");
  await serveEditions(page, {});
  await page.goto("/");
  await page.waitForLoadState("networkidle");
  expect(foreign).toEqual([]);

  const external = await page.evaluate(() => ({
    scripts: [...document.querySelectorAll("script[src]")].map((s) => (s as HTMLScriptElement).src),
    links: [...document.querySelectorAll("link[href]")].map((l) => (l as HTMLLinkElement).href),
    fonts: [...document.fonts].map((f) => f.family),
  }));
  for (const u of [...external.scripts, ...external.links]) expect(new URL(u).origin, u).toBe(origin);
  expect(external.fonts).toEqual([]);
});

test("vite-plugin-pwa: the shell links a manifest and registers a service worker", async ({ page }) => {
  await page.goto("/");
  const manifest = await page.locator('link[rel="manifest"]').getAttribute("href");
  expect(manifest).toBeTruthy();
  const res = await page.request.get(manifest!);
  expect(res.ok()).toBe(true);
  expect((await res.json()).display).toBe("standalone");
  const scope = await page.evaluate(async () => (await navigator.serviceWorker.ready).scope);
  expect(new URL(scope).pathname).toBe("/");
});

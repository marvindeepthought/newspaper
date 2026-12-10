// A6: light and dark mode follow the system (PRD section 10). With the color
// scheme emulated as dark, then light, the deck renders in that theme (judged
// from the pixels on screen, not from CSS) and the axe scan of the deck finds
// no serious or critical issue in either. Black-box: helpers and test ids only.
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { inflateSync } from "node:zlib";
import { makeEdition, readEvents, serveEditions, setClock, setStandalone } from "../helpers";

const DATE = "2026-12-11";

/** Decodes a non-interlaced 8-bit RGB or RGBA PNG (what Playwright screenshots are) to RGB pixels. */
function decodePng(png: Buffer): { width: number; height: number; rgb: number[][] } {
  let pos = 8;
  let width = 0;
  let height = 0;
  let colorType = 0;
  const idat: Buffer[] = [];
  while (pos < png.length) {
    const len = png.readUInt32BE(pos);
    const type = png.toString("ascii", pos + 4, pos + 8);
    const data = png.subarray(pos + 8, pos + 8 + len);
    if (type === "IHDR") {
      width = data.readUInt32BE(0);
      height = data.readUInt32BE(4);
      if (data[8] !== 8 || data[12] !== 0) throw new Error("only 8-bit, non-interlaced PNGs");
      colorType = data[9];
    } else if (type === "IDAT") idat.push(data);
    pos += 12 + len;
  }
  const bpp = colorType === 6 ? 4 : colorType === 2 ? 3 : 0;
  if (!bpp) throw new Error(`unsupported PNG color type ${colorType}`);
  const raw = inflateSync(Buffer.concat(idat));
  const stride = width * bpp;
  const out = Buffer.alloc(stride * height);
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)];
    for (let x = 0; x < stride; x++) {
      const v = raw[y * (stride + 1) + 1 + x];
      const a = x >= bpp ? out[y * stride + x - bpp] : 0;
      const b = y > 0 ? out[(y - 1) * stride + x] : 0;
      const c = x >= bpp && y > 0 ? out[(y - 1) * stride + x - bpp] : 0;
      let pred = 0;
      if (filter === 1) pred = a;
      else if (filter === 2) pred = b;
      else if (filter === 3) pred = (a + b) >> 1;
      else if (filter === 4) {
        const p = a + b - c;
        const pa = Math.abs(p - a);
        const pb = Math.abs(p - b);
        const pc = Math.abs(p - c);
        pred = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
      }
      out[y * stride + x] = (v + pred) & 0xff;
    }
  }
  const rgb: number[][] = [];
  for (let i = 0; i < out.length; i += bpp) rgb.push([out[i], out[i + 1], out[i + 2]]);
  return { width, height, rgb };
}

/** Relative luminance (WCAG), 0 black to 1 white. */
function luminance([r, g, b]: number[]): number {
  const lin = (v: number) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

/** The background (most common pixel) and the ink (the pixel farthest from it) of an element as rendered. */
async function rendered(target: Locator): Promise<{ background: number; ink: number }> {
  const { rgb } = decodePng(await target.screenshot({ animations: "disabled" }));
  const counts = new Map<string, number>();
  for (const p of rgb) counts.set(p.join(","), (counts.get(p.join(",")) ?? 0) + 1);
  const mode = [...counts.entries()].sort((x, y) => y[1] - x[1])[0][0].split(",").map(Number);
  const background = luminance(mode);
  const ink = rgb.map(luminance).reduce((far, l) => (Math.abs(l - background) > Math.abs(far - background) ? l : far), background);
  return { background, ink };
}

async function openDeck(page: Page): Promise<void> {
  await setStandalone(page, true);
  await setClock(page, `${DATE}T07:30:00+05:30`);
  await serveEditions(page, { [DATE]: makeEdition({ date: DATE, count: 3 }) });
  await page.goto("/");
  await expect(page.getByTestId("card")).toBeVisible();
}

for (const colorScheme of ["dark", "light"] as const) {
  test.describe(`${colorScheme} scheme`, () => {
    test.use({ colorScheme });

    test(`A6 the deck renders in the ${colorScheme} theme and its axe scan has no serious issues`, async ({ page }) => {
      await openDeck(page);
      const dark = colorScheme === "dark";
      const onDark = (l: number) => (dark ? l < 0.2 : l > 0.8);

      for (const [what, target] of [
        ["page", page.locator("body")],
        ["card", page.getByTestId("card")],
        ["headline", page.getByTestId("card-headline")],
      ] as const) {
        const { background, ink } = await rendered(target);
        expect(onDark(background), `${what} background luminance ${background.toFixed(3)} in ${colorScheme}`).toBe(true);
        // The text on it is the opposite: light ink on dark, dark ink on light.
        expect(dark ? ink > 0.6 : ink < 0.4, `${what} ink luminance ${ink.toFixed(3)} in ${colorScheme}`).toBe(true);
      }

      const open = (await readEvents(page)).find((e) => e.name === "app_open");
      expect(open?.theme, "events record the theme shown").toBe(colorScheme);

      const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
      const serious = result.violations
        .filter((v) => v.impact === "serious" || v.impact === "critical")
        .map((v) => `${v.id} (${v.impact}) on ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
      expect(serious).toEqual([]);
    });
  });
}

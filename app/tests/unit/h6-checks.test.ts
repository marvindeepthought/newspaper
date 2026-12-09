// H6 "Check:" criteria, as file-level tests:
// 1. Vite + Preact + TS + vite-plugin-pwa + idb; _headers sets no-cache on
//    /editions/* and a CSP of self only; no third-party scripts or fonts.
// 4. TS types are generated from H4's schema into app/src/edition.ts, and CI fails if they drift.
// 5. app/tests/README.md is the contract for T2 (clock, zone, fixtures, 404, broken,
//    offline, share stub, test ids, gesture helpers, PRD section 4 strings).
// These read committed files only; they are green as soon as the contract commit
// delivers the files, and guard against regressions after.
import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const APP = fileURLToPath(new URL("../..", import.meta.url));
const ROOT = join(APP, "..");
const read = (p: string) => readFileSync(p, "utf8");

function headerBlocks(text: string): Map<string, string[]> {
  const blocks = new Map<string, string[]>();
  let current: string | null = null;
  for (const raw of text.split("\n")) {
    if (!raw.trim() || raw.trim().startsWith("#")) continue;
    if (!/^\s/.test(raw)) {
      current = raw.trim();
      blocks.set(current, []);
    } else if (current) {
      blocks.get(current)!.push(raw.trim());
    }
  }
  return blocks;
}

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

describe("H6 check: stack, headers, no third parties", () => {
  it("Vite + Preact + TS + vite-plugin-pwa + idb are the app's stack", () => {
    const pkg = JSON.parse(read(join(APP, "package.json"))) as {
      dependencies: Record<string, string>;
      devDependencies: Record<string, string>;
    };
    expect(Object.keys(pkg.dependencies)).toEqual(expect.arrayContaining(["preact", "idb"]));
    expect(Object.keys(pkg.devDependencies)).toEqual(
      expect.arrayContaining(["vite", "vite-plugin-pwa", "typescript", "@preact/preset-vite"]),
    );
    const vite = read(join(APP, "vite.config.ts"));
    expect(vite).toMatch(/VitePWA\(/);
    expect(vite).toMatch(/preact\(\)/);
  });

  it("_headers sets no-cache on /editions/* and a CSP of self only", () => {
    const blocks = headerBlocks(read(join(APP, "public", "_headers")));
    const editions = blocks.get("/editions/*") ?? [];
    expect(editions.some((h) => /^Cache-Control:\s*no-cache\b/i.test(h))).toBe(true);

    const all = blocks.get("/*") ?? [];
    const csp = all.find((h) => /^Content-Security-Policy:/i.test(h));
    expect(csp).toBeDefined();
    const directives = new Map(
      csp!
        .replace(/^Content-Security-Policy:\s*/i, "")
        .split(";")
        .map((d) => d.trim())
        .filter(Boolean)
        .map((d) => {
          const [k, ...v] = d.split(/\s+/);
          return [k, v] as const;
        }),
    );
    expect(directives.get("default-src")).toEqual(["'self'"]);
    for (const [k, v] of directives) {
      for (const source of v) {
        // Self only: no hosts, schemes other than data: for images, no unsafe-inline/eval.
        expect(["'self'", "'none'", "data:"], `${k} ${source}`).toContain(source);
        if (source === "data:") expect(k).toBe("img-src");
      }
    }
    for (const k of ["script-src", "style-src", "font-src", "connect-src"]) {
      expect(directives.get(k) ?? directives.get("default-src")).toEqual(["'self'"]);
    }
  });

  it("no third-party scripts or fonts in index.html or src/", () => {
    const files = [join(APP, "index.html"), ...walk(join(APP, "src"))];
    for (const f of files) {
      const text = read(f);
      expect(text, f).not.toMatch(/<script[^>]+src=["']https?:/i);
      expect(text, f).not.toMatch(/<link[^>]+href=["']https?:/i);
      expect(text, f).not.toMatch(/@import\s+url\(["']?https?:/i);
      expect(text, f).not.toMatch(/fonts\.(googleapis|gstatic)\.com|use\.typekit|cdn\.jsdelivr|unpkg\.com|cdnjs/i);
    }
  });
});

describe("H6 check: generated edition types", () => {
  it("TS types are generated from H4's schema into app/src/edition.ts (check passes on the committed file)", () => {
    const r = spawnSync(process.execPath, [join(APP, "scripts", "gen-edition-types.mjs"), "--check"], {
      cwd: APP,
      encoding: "utf8",
    });
    expect(r.status, r.stderr).toBe(0);
    expect(read(join(APP, "src", "edition.ts"))).toMatch(/export interface Edition\b/);
    expect(read(join(APP, "src", "edition.ts"))).toMatch(/export interface Story\b/);
  });

  it("CI fails if the edition types drift from the schema", () => {
    // A copy of the layout the generator expects, with one schema description changed.
    const tmp = mkdtempSync(join(tmpdir(), "h6-drift-"));
    mkdirSync(join(tmp, "pipeline", "schemas"), { recursive: true });
    mkdirSync(join(tmp, "app", "scripts"), { recursive: true });
    mkdirSync(join(tmp, "app", "src"), { recursive: true });
    const schema = JSON.parse(read(join(ROOT, "pipeline", "schemas", "edition.schema.json"))) as Record<string, unknown>;
    schema.description = `${String(schema.description ?? "")} (drifted)`;
    writeFileSync(join(tmp, "pipeline", "schemas", "edition.schema.json"), JSON.stringify(schema));
    cpSync(join(APP, "scripts", "gen-edition-types.mjs"), join(tmp, "app", "scripts", "gen-edition-types.mjs"));
    cpSync(join(APP, "src", "edition.ts"), join(tmp, "app", "src", "edition.ts"));
    symlinkSync(join(APP, "node_modules"), join(tmp, "app", "node_modules"), "dir");
    const r = spawnSync(process.execPath, [join(tmp, "app", "scripts", "gen-edition-types.mjs"), "--check"], {
      cwd: join(tmp, "app"),
      encoding: "utf8",
    });
    expect(r.status).not.toBe(0);

    // And CI runs that check: `npm run typecheck` calls it, and ci.yml runs typecheck.
    const pkg = JSON.parse(read(join(APP, "package.json"))) as { scripts: Record<string, string> };
    expect(pkg.scripts.typecheck).toMatch(/gen-edition-types\.mjs --check/);
    expect(read(join(ROOT, ".github", "workflows", "ci.yml"))).toMatch(/npm run typecheck/);
  });
});

describe("H6 check: app/tests/README.md is the contract for T2", () => {
  const readme = read(join(APP, "tests", "README.md"));
  const prd = read(join(ROOT, "docs", "prd.md"));

  it("app/tests/README.md covers clock, zone, fixture, 404, broken file, offline and navigator.share", () => {
    for (const needle of [
      "setClock(",
      "page.clock",
      "timezoneId",
      "Asia/Kolkata",
      "serveEditions(",
      "makeEdition(",
      "404",
      '"broken"',
      "setOffline(true)",
      "stubShare(",
      "sharedPayloads(",
      "navigator.share",
    ]) {
      expect(readme, needle).toContain(needle);
    }
  });

  it("app/tests/README.md names the data-testid names and the swipe and tap helpers", () => {
    for (const id of [
      "screen-deck",
      "screen-saved",
      "screen-stats",
      "header-date",
      "edition-state",
      "card",
      "card-headline",
      "card-summary",
      "card-sources",
      "card-update-label",
      "card-why",
      "progress",
      "end-card",
      "end-card-count",
      "export-reminder",
      "saved-list",
      "saved-item",
      "saved-empty",
      "stats-opened",
      "stats-finished",
      "stats-median",
      "stats-dots",
      "stats-dot",
      "stats-earliest-event",
      "stats-last-export",
      "stats-empty",
      "install-hint",
    ]) {
      // Quoted as a whole name, in backticks or double quotes.
      expect(readme, id).toMatch(new RegExp(`[\`"]${id}[\`"]`));
    }
    for (const helper of ["tapCard(", "swipe(", "pullDown(", "setVisibility(", "setStandalone(", "readEvents(", "seedEvents("]) {
      expect(readme, helper).toContain(helper);
    }
  });

  it("app/tests/README.md helpers exist in app/tests/helpers.ts and import no app code", () => {
    const helpers = read(join(APP, "tests", "helpers.ts"));
    for (const name of [
      "makeEdition",
      "serveEditions",
      "setClock",
      "setStandalone",
      "stubShare",
      "sharedPayloads",
      "forceRenderError",
      "clearForcedError",
      "setVisibility",
      "tapCard",
      "swipe",
      "pullDown",
      "readEvents",
      "seedEvents",
    ]) {
      expect(helpers, name).toMatch(new RegExp(`export (async )?function ${name}\\b`));
    }
    expect(helpers).not.toMatch(/from ["']\.\.\/src\//);
  });

  it("app/tests/README.md quotes the exact on-screen strings from PRD section 4", () => {
    const section = /## Exact on-screen strings[\s\S]*?\n## /.exec(readme)?.[0] ?? "";
    const strings = [...section.matchAll(/^\| [^|]+ \| `([^`]+)`/gm)].map((m) => m[1]);
    expect(strings).toEqual(
      expect.arrayContaining([
        "Next edition at 7 AM.",
        "Edition delayed. Checking again in a few minutes.",
        "You're offline. Today's edition will load when you're back online.",
        "Something went wrong. Pull down to retry.",
        "Add to Home Screen for the daily edition",
        "That's today's edition. Next one at 7 AM.",
        "Export your stats (last export N days ago)",
        "Nothing saved. Tap the bookmark on a card to keep it.",
        "No mornings yet. Stats start with your first edition.",
        "Why it matters",
      ]),
    );
    const prd4 = /## 4\. Screens and states[\s\S]*?\n## 5\./.exec(prd)?.[0] ?? "";
    for (const s of strings) expect(prd4, s).toContain(s);
  });

  it("app/tests/README.md points to the shared stats fixture that P10 also uses", () => {
    expect(readme).toContain("fixtures/stats/events.jsonl");
    expect(readme).toContain("fixtures/stats/expected.json");
    expect(readme).toMatch(/P10/);
  });
});

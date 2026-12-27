// Issue A8, criterion A8-1: `app_version` names the commit the app was built from,
// as `<package.json version>+<commit>`
// (tests/README.md, "App version (A8)").
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { buildVersion } from "../../build-version";
import { closeDb } from "../../src/db";
import { logEvent } from "../../src/events";

const HEAD_SHA = "905ddc2f3a1b4c5d6e7f8091a2b3c4d5e6f70819";
const ENV_SHA = "8ed60b0c1d2e3f405162738495a6b7c8d9e0f1a2";
const throws = () => {
  throw new Error("fatal: not a git repository");
};

describe("A8-1 the version the app is built with", () => {
  beforeEach(async () => {
    globalThis.indexedDB = new IDBFactory();
    await closeDb();
  });
  afterEach(() => closeDb());

  const pkg = JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8")) as { version: string };
  const checkedOut = () =>
    `${pkg.version}+${execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim().slice(0, 12)}`;

  it("A8-1 __APP_VERSION__ is the package version, +, and the first 12 characters of git rev-parse HEAD", () => {
    expect(__APP_VERSION__).toMatch(/^\d+\.\d+\.\d+\+[0-9a-f]{12}$/);
    expect(__APP_VERSION__).toBe(checkedOut());
  });

  it("A8-1 a logged event carries that commit as app_version", async () => {
    const row = await logEvent("report_problem_tap", { screen: "stats", error_count: 0 });
    expect(row.app_version).toBe(checkedOut());
  });
});

describe("A8-1 buildVersion", () => {
  it("A8-1 takes the first 12 characters of the checked-out sha, ahead of GITHUB_SHA", () => {
    expect(buildVersion("0.0.0", () => HEAD_SHA, {})).toBe("0.0.0+905ddc2f3a1b");
    expect(buildVersion("0.0.0", () => HEAD_SHA, { GITHUB_SHA: ENV_SHA })).toBe("0.0.0+905ddc2f3a1b");
  });

  it("A8-1 puts the version it is given in front", () => {
    expect(buildVersion("1.20.3", () => HEAD_SHA, {})).toBe("1.20.3+905ddc2f3a1b");
    expect(buildVersion("1.20.3", throws, { GITHUB_SHA: ENV_SHA })).toBe("1.20.3+8ed60b0c1d2e");
    expect(buildVersion("1.20.3", throws, {})).toBe("1.20.3+unknown");
  });

  it("A8-1 ignores white space around the sha", () => {
    expect(buildVersion("0.0.0", () => `${HEAD_SHA}\n`, {})).toBe("0.0.0+905ddc2f3a1b");
    expect(buildVersion("0.0.0", () => `  ${HEAD_SHA}\r\n`, { GITHUB_SHA: ENV_SHA })).toBe("0.0.0+905ddc2f3a1b");
  });

  it("A8-1 falls back to GITHUB_SHA when there is no git checkout", () => {
    expect(buildVersion("0.0.0", throws, { GITHUB_SHA: ENV_SHA })).toBe("0.0.0+8ed60b0c1d2e");
  });

  it.each([
    ["empty", ""],
    ["a word", "HEAD"],
    ["39 characters", HEAD_SHA.slice(1)],
    ["41 characters", `${HEAD_SHA}0`],
    ["40 characters that are not hex", "g".repeat(40)],
    ["a sha with text after it", `${HEAD_SHA} dirty`],
  ])("A8-1 a readHead answer that is not a full sha (%s) falls back to GITHUB_SHA, then to unknown", (_what, bad) => {
    expect(buildVersion("0.0.0", () => bad, { GITHUB_SHA: ENV_SHA })).toBe("0.0.0+8ed60b0c1d2e");
    expect(buildVersion("0.0.0", () => bad, {})).toBe("0.0.0+unknown");
  });

  it("A8-1 says unknown, and never throws, when neither source holds a full sha", () => {
    expect(buildVersion("0.0.0", throws, {})).toBe("0.0.0+unknown");
    expect(buildVersion("0.0.0", throws, { GITHUB_SHA: undefined })).toBe("0.0.0+unknown");
    expect(buildVersion("0.0.0", throws, { GITHUB_SHA: "" })).toBe("0.0.0+unknown");
    expect(buildVersion("0.0.0", throws, { GITHUB_SHA: "main" })).toBe("0.0.0+unknown");
    expect(buildVersion("0.0.0", throws, { GITHUB_SHA: ENV_SHA.slice(0, 12) })).toBe("0.0.0+unknown");
  });
});

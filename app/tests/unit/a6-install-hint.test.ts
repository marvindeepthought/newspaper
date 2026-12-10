// A6 builder unit test: the install hint's show rule (Locked 9 Dec): a Safari tab
// shows it until an install_hint_dismissed event exists; standalone never does.
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { closeDb } from "../../src/db";
import { logEvent } from "../../src/events";
import { shouldShowInstallHint } from "../../src/InstallHint";

beforeEach(() => {
  globalThis.indexedDB = new IDBFactory();
});
afterEach(() => closeDb());

describe("shouldShowInstallHint", () => {
  it("shows in a Safari tab with no events, and after it was shown but not dismissed", async () => {
    expect(await shouldShowInstallHint(false)).toBe(true);
    await logEvent("install_hint_shown", {});
    expect(await shouldShowInstallHint(false)).toBe(true);
  });

  it("never shows once dismissed", async () => {
    await logEvent("install_hint_dismissed", {});
    expect(await shouldShowInstallHint(false)).toBe(false);
  });

  it("never shows standalone", async () => {
    expect(await shouldShowInstallHint(true)).toBe(false);
  });
});

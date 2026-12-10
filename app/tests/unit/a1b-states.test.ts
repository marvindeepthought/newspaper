// A1b builder unit tests: edition states and retries (PRD section 4.1 states;
// TDD section 8 retries). The black-box behaviour is in tests/acceptance/app/states.spec.ts.
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  BEFORE_7_TEXT,
  DELAYED_TEXT,
  ERROR_TEXT,
  OFFLINE_TEXT,
  RETRY_MS,
  isPullDown,
  retryResult,
  throwIfForcedRenderError,
  waitingState,
} from "../../src/states";
import type { Edition } from "../../src/edition";

afterEach(() => vi.unstubAllGlobals());

describe("state texts (PRD section 4.1, app/tests/README.md)", () => {
  it("match the PRD word for word, with plain apostrophes", () => {
    expect(BEFORE_7_TEXT).toBe("Next edition at 7 AM.");
    expect(DELAYED_TEXT).toBe("Edition delayed. Checking again in a few minutes.");
    expect(OFFLINE_TEXT).toBe("You're offline. Today's edition will load when you're back online.");
    expect(ERROR_TEXT).toBe("Something went wrong. Pull down to retry.");
    for (const t of [BEFORE_7_TEXT, DELAYED_TEXT, OFFLINE_TEXT, ERROR_TEXT]) expect(t).not.toMatch(/[‘’]/);
  });

  it("retries every 5 minutes", () => {
    expect(RETRY_MS).toBe(300_000);
  });
});

describe("retryResult (edition_retry result)", () => {
  const edition = {} as Edition;
  it("maps each load result", () => {
    expect(retryResult({ status: "loaded", edition, fromCache: false })).toBe("loaded");
    expect(retryResult({ status: "loaded", edition, fromCache: true })).toBe("loaded");
    expect(retryResult({ status: "missing", reason: "not_found" })).toBe("still_missing");
    expect(retryResult({ status: "missing", reason: "invalid" })).toBe("invalid");
    expect(retryResult({ status: "unreachable" })).toBe("still_missing");
  });
});

describe("waitingState", () => {
  it("is Offline only when unreachable and the phone reports no network", () => {
    expect(waitingState({ status: "unreachable" }, false)).toBe("offline");
    expect(waitingState({ status: "unreachable" }, true)).toBe("delayed");
    expect(waitingState({ status: "missing", reason: "not_found" }, false)).toBe("delayed");
    expect(waitingState({ status: "missing", reason: "invalid" }, true)).toBe("delayed");
  });
});

describe("isPullDown (app/tests/README.md gestures)", () => {
  it("accepts a drag of 80 px or more down from the top 40 px", () => {
    expect(isPullDown({ x: 100, y: 10 }, { x: 100, y: 160 })).toBe(true);
    expect(isPullDown({ x: 100, y: 40 }, { x: 110, y: 120 })).toBe(true);
  });
  it("rejects a start below 40 px, a short drag, an upward drag and a mostly sideways drag", () => {
    expect(isPullDown({ x: 100, y: 41 }, { x: 100, y: 200 })).toBe(false);
    expect(isPullDown({ x: 100, y: 10 }, { x: 100, y: 89 })).toBe(false);
    expect(isPullDown({ x: 100, y: 30 }, { x: 100, y: 0 })).toBe(false);
    expect(isPullDown({ x: 0, y: 10 }, { x: 200, y: 100 })).toBe(false);
  });
});

describe("throwIfForcedRenderError (criterion 34 test hook)", () => {
  it("is inert without a window or without the global", () => {
    expect(() => throwIfForcedRenderError()).not.toThrow();
    vi.stubGlobal("window", {});
    expect(() => throwIfForcedRenderError()).not.toThrow();
    vi.stubGlobal("window", { __NEWSPAPER_TEST__: { throwOnRender: false } });
    expect(() => throwIfForcedRenderError()).not.toThrow();
  });
  it("throws when the test sets throwOnRender", () => {
    vi.stubGlobal("window", { __NEWSPAPER_TEST__: { throwOnRender: true } });
    expect(() => throwIfForcedRenderError()).toThrow(/forced render error/);
  });
});

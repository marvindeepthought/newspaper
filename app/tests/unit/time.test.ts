// Builder unit tests for src/time.ts (IST date and the 07:00 edition window).
import { describe, expect, it } from "vitest";
import { inEditionWindow, istDate } from "../../src/time";

describe("istDate and inEditionWindow", () => {
  it("uses the IST date, not the device zone", () => {
    expect(istDate(new Date("2026-12-11T18:29:59Z"))).toBe("2026-12-11"); // 23:59:59 IST
    expect(istDate(new Date("2026-12-11T18:30:00Z"))).toBe("2026-12-12"); // 00:00 IST
  });

  it("opens at 07:00:00 IST and closes at midnight", () => {
    expect(inEditionWindow(new Date("2026-12-11T01:29:59Z"))).toBe(false); // 06:59:59 IST
    expect(inEditionWindow(new Date("2026-12-11T01:30:00Z"))).toBe(true); // 07:00 IST
    expect(inEditionWindow(new Date("2026-12-11T18:29:59Z"))).toBe(true); // 23:59:59 IST
    expect(inEditionWindow(new Date("2026-12-11T18:30:00Z"))).toBe(false); // 00:00 IST
  });
});

import { describe, expect, it } from "vitest";
import { App } from "../../src/App";

describe("App", () => {
  it("is a component", () => {
    expect(typeof App).toBe("function");
  });
});

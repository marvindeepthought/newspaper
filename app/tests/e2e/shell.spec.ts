import { expect, test } from "@playwright/test";
import { markPending } from "../pending";

test("the shell renders", async ({ page }) => {
  // The placeholder text went with A1a; what the deck shows depends on the clock.
  await page.goto("/");
  await expect(page).toHaveTitle("Newspaper");
  await expect(page.getByRole("main")).toBeVisible();
});

test("a pending criterion that fails is an expected failure (criterion_planted_fail)", async () => {
  markPending(test.info().title, new Set(["criterion_planted_fail"]));
  expect(1).toBe(2);
});

// PRD criterion 31 (issue T2c): opened in a Safari tab, the install hint shows;
// dismissed, it never shows again. Locked reading (docs/decisions.md, 2026-12-09, owner's
// card): the hint shows on every open in a Safari tab until dismissed, then never again.
import { expect, test } from "@playwright/test";
import { markPending } from "../../../app/tests/pending";
import { setStandalone } from "../../../app/tests/helpers";
import { openDeck, rows } from "./t2c-support";

test.beforeEach(() => markPending(test.info().title));

const HINT = "Add to Home Screen for the daily edition";

test("criterion_31 opened in a Safari tab, the install hint shows with its text and a Dismiss button", async ({ page }) => {
  await openDeck(page, { standalone: false });
  const hint = page.getByTestId("install-hint");
  await expect(hint).toBeVisible();
  await expect(hint).toContainText(HINT);
  await expect(hint.getByRole("button", { name: "Dismiss", exact: true })).toBeVisible();
  await expect.poll(async () => (await rows(page)).filter((r) => r.name === "install_hint_shown").length).toBe(1);
});

test("criterion_31 not dismissed, the install hint shows on every Safari open", async ({ page }) => {
  await openDeck(page, { standalone: false });
  await expect(page.getByTestId("install-hint")).toBeVisible();
  for (let open = 2; open <= 3; open++) {
    await page.reload();
    await expect(page.getByTestId("card")).toBeVisible();
    await expect(page.getByTestId("install-hint")).toBeVisible();
    await expect.poll(async () => (await rows(page)).filter((r) => r.name === "install_hint_shown").length).toBe(open);
  }
});

test("criterion_31 dismissed, the install hint never shows again", async ({ page }) => {
  await openDeck(page, { standalone: false });
  const hint = page.getByTestId("install-hint");
  await expect(hint).toBeVisible();
  await hint.getByRole("button", { name: "Dismiss", exact: true }).click();
  await expect(hint).toHaveCount(0);
  await expect.poll(async () => (await rows(page)).filter((r) => r.name === "install_hint_dismissed").length).toBe(1);
  const shownBefore = (await rows(page)).filter((r) => r.name === "install_hint_shown").length;

  for (let i = 0; i < 2; i++) {
    await page.reload();
    await expect(page.getByTestId("card")).toBeVisible();
    await expect(page.getByTestId("install-hint")).toHaveCount(0);
  }
  expect((await rows(page)).filter((r) => r.name === "install_hint_shown")).toHaveLength(shownBefore);
});

test("criterion_31 dismissed in Safari, then opened from the Home Screen: no install hint", async ({ page }) => {
  await openDeck(page, { standalone: false });
  await page.getByTestId("install-hint").getByRole("button", { name: "Dismiss", exact: true }).click();
  await expect(page.getByTestId("install-hint")).toHaveCount(0);
  await setStandalone(page, true);
  await page.reload();
  await expect(page.getByTestId("card")).toBeVisible();
  await expect(page.getByTestId("install-hint")).toHaveCount(0);
});

test("criterion_31 opened from the Home Screen, no install hint shows", async ({ page }) => {
  await openDeck(page, { standalone: true });
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", "1");
  await expect(page.getByTestId("install-hint")).toHaveCount(0);
  await expect.poll(async () => (await rows(page)).some((r) => r.name === "card_shown")).toBe(true);
  expect((await rows(page)).filter((r) => r.name === "install_hint_shown")).toHaveLength(0);
});

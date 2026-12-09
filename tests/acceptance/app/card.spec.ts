// T2a: PRD section 12 criteria 13 and 33 (flip, Update label), black-box through the
// H6 contract in app/tests/README.md. Synthetic fixtures only.
import { expect, test, type Page } from "@playwright/test";
import { makeEdition, serveEditions, setClock, swipe, tapCard } from "../../../app/tests/helpers";
import { markPending } from "../../../app/tests/pending";

const TODAY = "2026-12-11";
const MORNING = "2026-12-11T07:30:00+05:30";

async function openDeck(page: Page, updates: number[] = []): Promise<void> {
  await setClock(page, MORNING);
  await serveEditions(page, { [TODAY]: makeEdition({ date: TODAY, count: 6, updates }) });
  await page.goto("/");
  await expect(page.getByTestId("card")).toBeVisible();
}

test("criterion_13 tapping the middle of a card shows the back with Why it matters and Read original, tapping again shows the front", async ({ page }) => {
  markPending(test.info().title);
  await openDeck(page);
  const card = page.getByTestId("card");
  await expect(card).toHaveAttribute("data-side", "front");
  await expect(page.getByTestId("card-headline")).toHaveText("Story 1 headline");

  await tapCard(page, "middle");
  await expect(card).toHaveAttribute("data-side", "back");
  await expect(card).toHaveAttribute("data-position", "1");
  const why = page.getByTestId("card-why");
  await expect(why).toBeVisible();
  await expect(why.getByRole("heading", { name: "Why it matters", exact: true })).toBeVisible();
  await expect(card.getByRole("link", { name: "Read original" })).toBeVisible();
  await expect(page.getByTestId("card-headline")).toBeHidden();

  await tapCard(page, "middle");
  await expect(card).toHaveAttribute("data-side", "front");
  await expect(card).toHaveAttribute("data-position", "1");
  await expect(page.getByTestId("card-headline")).toHaveText("Story 1 headline");
  await expect(page.getByTestId("card-why")).toBeHidden();
});

test("criterion_33 a story with the update flag shows the Update label and others do not", async ({ page }) => {
  markPending(test.info().title);
  await openDeck(page, [2]);
  const card = page.getByTestId("card");

  await expect(card).toHaveAttribute("data-position", "1");
  await expect(page.getByTestId("card-headline")).toHaveText("Story 1 headline");
  await expect(page.getByTestId("card-update-label")).toHaveCount(0);

  await swipe(page, "left");
  await expect(card).toHaveAttribute("data-position", "2");
  await expect(page.getByTestId("card-update-label")).toBeVisible();
  await expect(page.getByTestId("card-update-label")).toHaveText("Update");

  await swipe(page, "left");
  await expect(card).toHaveAttribute("data-position", "3");
  await expect(page.getByTestId("card-update-label")).toHaveCount(0);
});

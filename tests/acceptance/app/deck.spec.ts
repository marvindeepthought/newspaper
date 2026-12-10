// T2a: PRD section 12 criteria 11, 12 and 18 (deck, swipes, progress, end card, resume),
// black-box through the H6 contract in app/tests/README.md. Synthetic fixtures only.
import { expect, test, type Page } from "@playwright/test";
import { makeEdition, serveEditions, setClock, swipe } from "../../../app/tests/helpers";
import { markPending } from "../../../app/tests/pending";

const TODAY = "2026-12-11";
const MORNING = "2026-12-11T07:30:00+05:30";

async function openDeck(page: Page, count: number): Promise<void> {
  await setClock(page, MORNING);
  await serveEditions(page, { [TODAY]: makeEdition({ date: TODAY, count }) });
  await page.goto("/");
  await expect(page.getByTestId("card")).toBeVisible();
}

async function expectCard(page: Page, position: number, total: number): Promise<void> {
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", String(position));
  await expect(page.getByTestId("card")).toHaveAttribute("data-story-id", position.toString(16).padStart(16, "0"));
  await expect(page.getByTestId("progress")).toHaveText(`${position} of ${total}`);
}

test("criterion_11 a 6-card edition at 7:30 IST shows 1 of 6, five swipes left reach 6 of 6, one more shows the end card", async ({ page }) => {
  markPending(test.info().title);
  await openDeck(page, 6);
  await expectCard(page, 1, 6);
  await expect(page.getByTestId("card-headline")).toHaveText("Story 1 headline");

  for (let n = 2; n <= 6; n++) {
    await swipe(page, "left");
    await expectCard(page, n, 6);
  }
  await expect(page.getByTestId("card-headline")).toHaveText("Story 6 headline");

  await swipe(page, "left");
  const end = page.getByTestId("end-card");
  await expect(end).toBeVisible();
  await expect(end.getByText("That's today's edition. Next one at 7 AM.", { exact: true })).toBeVisible();
  await expect(page.getByTestId("end-card-count")).toHaveText("6 of 6");
  await expect(page.getByTestId("card")).toHaveCount(0);
});

test("criterion_12 swipe right on card 1 stays on card 1, and from card 3 goes back to card 2", async ({ page }) => {
  markPending(test.info().title);
  await openDeck(page, 6);
  await expectCard(page, 1, 6);

  await swipe(page, "right");
  await expectCard(page, 1, 6);

  await swipe(page, "left");
  await expectCard(page, 2, 6);
  await swipe(page, "left");
  await expectCard(page, 3, 6);

  await swipe(page, "right");
  await expectCard(page, 2, 6);
});

test("criterion_18 reopening the same day after reaching card 4 shows card 4", async ({ page }) => {
  markPending(test.info().title);
  await openDeck(page, 6);
  await expectCard(page, 1, 6);
  for (let n = 2; n <= 4; n++) {
    await swipe(page, "left");
    await expectCard(page, n, 6);
  }

  // Same context keeps IndexedDB; same IST day (contract: reopen = page.reload()).
  await page.reload();
  await expect(page.getByTestId("card")).toBeVisible();
  await expectCard(page, 4, 6);
  await expect(page.getByTestId("card-headline")).toHaveText("Story 4 headline");
});

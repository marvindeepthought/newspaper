// T2a: PRD section 12 criteria 17 and 30 (save, Saved list, Clear all, Undo, Read original
// from a card and from Saved), black-box through the H6 contract in app/tests/README.md.
// Synthetic fixtures only; the example.com/example.org source links are answered locally,
// so nothing reaches the network.
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { makeEdition, readEvents, serveEditions, setClock, swipe, tapCard } from "../../../app/tests/helpers";
import { markPending } from "../../../app/tests/pending";

const TODAY = "2026-12-11";
const MORNING = "2026-12-11T07:30:00+05:30";
const id = (n: number) => n.toString(16).padStart(16, "0");

async function openDeck(page: Page, context: BrowserContext): Promise<void> {
  await context.route(/^https:\/\/example\.(com|org)\//, (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>source</title>" }),
  );
  await setClock(page, MORNING);
  await serveEditions(page, { [TODAY]: makeEdition({ date: TODAY, count: 6 }) });
  await page.goto("/");
  await expect(page.getByTestId("card")).toBeVisible();
}

async function openSaved(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Saved" }).click();
  await expect(page.getByTestId("screen-saved")).toBeVisible();
}

test("criterion_17 card 2 saved survives a reload and is listed in Saved; Clear all and confirm shows the empty state", async ({ page, context }) => {
  markPending(test.info().title);
  await openDeck(page, context);
  await swipe(page, "left");
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", "2");
  const save = page.getByRole("button", { name: "Save", exact: true });
  await expect(save).toHaveAttribute("aria-pressed", "false");
  await save.click();
  await expect(save).toHaveAttribute("aria-pressed", "true");

  await page.reload();
  await expect(page.getByTestId("card")).toBeVisible();
  await openSaved(page);
  const items = page.getByTestId("saved-item");
  await expect(items).toHaveCount(1);
  await expect(items.first()).toHaveAttribute("data-story-id", id(2));
  await expect(items.first().getByTestId("saved-item-headline")).toHaveText("Story 2 headline");

  await page.getByRole("button", { name: "Clear all" }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Clear all" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByTestId("saved-item")).toHaveCount(0);
  await expect(page.getByTestId("saved-empty")).toHaveText("Nothing saved. Tap the bookmark on a card to keep it.");
});

test("criterion_30 Undo within 5 seconds restores a removed saved item; Read original from a card and from Saved opens the link and logs where it came from", async ({ page, context }) => {
  markPending(test.info().title);
  await openDeck(page, context);

  // Remove, then Undo within the 5-second window. Assert the Save control first (expect
  // timeout, as criterion_17 does) so a missing control fails fast, not at the test timeout.
  const save = page.getByRole("button", { name: "Save", exact: true });
  await expect(save).toHaveAttribute("aria-pressed", "false");
  await save.click();
  await expect(save).toHaveAttribute("aria-pressed", "true");
  await openSaved(page);
  await expect(page.getByTestId("saved-item")).toHaveCount(1);
  await page.getByTestId("saved-item").first().getByRole("button", { name: "Remove" }).click();
  await expect(page.getByTestId("saved-item")).toHaveCount(0);
  await page.clock.runFor(3000);
  await page.getByRole("button", { name: "Undo" }).click();
  const items = page.getByTestId("saved-item");
  await expect(items).toHaveCount(1);
  await expect(items.first()).toHaveAttribute("data-story-id", id(1));
  await expect(items.first().getByTestId("saved-item-headline")).toHaveText("Story 1 headline");

  // Read original from the card: back to the deck, flip, follow the link.
  await page.getByRole("button", { name: "Back" }).click();
  await expect(page.getByTestId("screen-deck")).toBeVisible();
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", "1");
  if ((await page.getByTestId("card").getAttribute("data-side")) !== "back") await tapCard(page, "middle");
  await expect(page.getByTestId("card")).toHaveAttribute("data-side", "back");
  const cardLink = page.getByTestId("card").getByRole("link", { name: "Read original" });
  await expect(cardLink).toHaveAttribute("href", "https://example.com/story-1");
  const fromCard = page.waitForEvent("popup");
  await cardLink.click();
  const cardPopup = await fromCard;
  await expect(cardPopup).toHaveURL("https://example.com/story-1");
  await cardPopup.close();

  // Read original from Saved: expand the item, follow the link.
  await openSaved(page);
  const item = page.getByTestId("saved-item").first();
  await item.getByTestId("saved-item-headline").click();
  await expect(item.getByTestId("saved-item-summary")).toBeVisible();
  const savedLink = item.getByRole("link", { name: "Read original" });
  await expect(savedLink).toHaveAttribute("href", "https://example.com/story-1");
  const fromSaved = page.waitForEvent("popup");
  await savedLink.click();
  const savedPopup = await fromSaved;
  await expect(savedPopup).toHaveURL("https://example.com/story-1");
  await savedPopup.close();

  await expect
    .poll(async () =>
      (await readEvents(page))
        .filter((e) => e.name === "read_original")
        .map((e) => {
          const f = e.fields as Record<string, unknown>;
          return { story_id: f.story_id, from: f.from };
        }),
    )
    .toEqual([
      { story_id: id(1), from: "card" },
      { story_id: id(1), from: "saved_list" },
    ]);
});

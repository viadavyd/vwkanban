import { expect, test } from "@playwright/test";
import {
  ADMIN,
  cardView,
  expectSelected,
  mode,
  ORIGIN,
  row,
  seedBoard,
  settled,
  STATE,
} from "./helpers";

// `U` on the board: who changed what, newest first; Enter opens the card.
test.use({ storageState: STATE });

test("history: U lists changes, j k move, Enter opens the card, Esc closes", async ({
  page,
  request,
}) => {
  const board = await seedBoard(request, `history ${Date.now()}`, ["alpha", "beta"]);
  const [alpha, beta] = board.cards.map((c) => c.number);
  const kid = crypto.randomUUID();
  const r = await request.post(`/api/boards/${board.id}/ops`, {
    headers: { Origin: ORIGIN },
    data: {
      client_id: crypto.randomUUID(),
      op: {
        op_id: crypto.randomUUID(),
        kind: "card.create",
        base_seq: 0,
        data: { id: kid, parent_id: board.cards[0].id, title: "kid" },
      },
    },
  });
  expect(r.ok(), await r.text()).toBe(true);

  await page.goto(`/b/${board.id}`);
  await settled(page);
  await expectSelected(page, "alpha");
  await page.keyboard.type("/alpha");
  await page.keyboard.press("Enter");
  await page.keyboard.type("jd"); // select beta, delete it
  await settled(page);
  await page.keyboard.type("sa");
  const prompt = page.getByRole("dialog", { name: "New column name" });
  await expect(prompt.getByRole("textbox")).toBeFocused();
  await page.keyboard.type("Review");
  await page.keyboard.press("Enter");
  await settled(page);

  // A pending count is dropped first.
  await page.keyboard.type("3U");
  const dialog = page.getByRole("dialog", { name: "Activity history" });
  const items = dialog.getByRole("option");
  const selected = dialog.locator('[aria-selected="true"]');
  const pending = page.getByTestId("pending");
  await expect(items.locator(".what")).toHaveText([
    `${ADMIN} added column "Review"`,
    `${ADMIN} deleted #${beta} "beta"`,
    `${ADMIN} added child #${alpha + 2} "kid"`,
    `${ADMIN} added #${beta} "beta"`,
    `${ADMIN} added #${alpha} "alpha"`,
  ]);
  await expect(items.first().locator("time")).toHaveAttribute("title", /\d/);
  await expect(pending).toHaveText(/^\/alpha/); // the search is kept
  await expect(page.locator("[data-card].match")).toHaveCount(1);

  // No card, then a deleted one: it says so and stays.
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("status")).toHaveText("this change has no card to open");
  await page.keyboard.press("j");
  await expect(selected).toContainText("deleted");
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("status")).toHaveText(`#${beta} was deleted`);
  await page.keyboard.type("jk");
  await expect(selected).toContainText("deleted");

  // Esc closes only the list.
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(mode(page)).toHaveText("-- BOARD --");
  await expect(pending).toHaveText(/^\/alpha/);

  // Enter on a child's change opens its parent, in card mode.
  await page.keyboard.press("U");
  await expect(items).toHaveCount(5);
  await page.keyboard.type("jj");
  await page.keyboard.press("Enter");
  await expect(dialog).toHaveCount(0);
  await expect(cardView(page)).toBeVisible();
  await expect(row(page, `child:${kid}`)).toContainText("kid");
  await page.keyboard.press("Escape");
  await expect(cardView(page)).toHaveCount(0);
  await expectSelected(page, "alpha");
});

test("history: older changes load while scrolling", async ({ page, request }) => {
  const titles = Array.from({ length: 60 }, (_, i) => `c${i}`);
  const board = await seedBoard(request, `history pages ${Date.now()}`, titles);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await page.keyboard.press("U");
  const items = page.getByRole("dialog", { name: "Activity history" }).getByRole("option");
  await expect(items).toHaveCount(50);
  for (let i = 0; i < 49; i++) await page.keyboard.press("j");
  await expect(items).toHaveCount(60);
  await expect(items.nth(49)).toHaveAttribute("aria-selected", "true"); // it didn't jump
  for (let i = 0; i < 15; i++) await page.keyboard.press("j");
  await expect(items.last()).toHaveAttribute("aria-selected", "true");
  await expect(items.last()).toContainText('"c0"');
  await expect(items.last()).toBeInViewport();
});

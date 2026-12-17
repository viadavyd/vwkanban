import { expect, test, type Page } from "@playwright/test";
import {
  card,
  cardView,
  expectTitles,
  field,
  mode,
  newCard,
  row,
  seedBoard,
  serverCard,
  settled,
  stallable,
  STATE,
  unsent,
} from "./helpers";

// Leaving a board must not drop work (design §3.4). Changes the server hasn't answered are
// kept in the browser (offline-queue.spec.ts); if they can't be, or a card has a draft,
// leaving asks first. `stallable` holds the ops back, like a stalled network.

test.use({ storageState: STATE });

const confirm = (page: Page) => page.getByRole("alertdialog");

/** Call before opening the board: the browser's storage is full, so the offline queue can't
 * keep the changes. */
const fullStorage = (page: Page) =>
  page.addInitScript(() => {
    Storage.prototype.setItem = () => {
      throw new Error("QuotaExceededError");
    };
  });

/** Opens the board from the dashboard, so the browser's Back has somewhere to go. */
async function openFromDashboard(page: Page, title: string) {
  await page.goto("/");
  const tile = page.getByRole("option").filter({ hasText: title });
  await tile.dblclick();
  await settled(page);
}

test("Esc with changes that can't be kept asks first; n stays, y leaves", async ({
  page,
  request,
}) => {
  const { id } = await seedBoard(request, `Unsaved esc ${Date.now()}`, ["alpha"]);
  const net = await stallable(page);
  await fullStorage(page);
  await page.goto(`/b/${id}`);
  await settled(page);
  net.hold();
  await page.keyboard.press("Space");
  await unsent(page, 1);

  await page.keyboard.press("Escape");
  await expect(confirm(page)).toContainText("1 change isn't saved yet");
  await page.keyboard.press("n");
  await expect(confirm(page)).toHaveCount(0);
  await expect(mode(page)).toHaveText("-- BOARD --");
  await unsent(page, 1);

  await page.keyboard.press("Escape");
  await expect(confirm(page)).toBeVisible();
  await page.keyboard.press("y");
  await expect(mode(page)).toHaveText("-- DASHBOARD --");
});

test("leaving finishes by itself once the changes are saved", async ({ page, request }) => {
  const { id, cards } = await seedBoard(request, `Unsaved drain ${Date.now()}`, ["alpha"]);
  const net = await stallable(page);
  await fullStorage(page);
  await page.goto(`/b/${id}`);
  await settled(page);
  net.hold();
  await page.keyboard.press("Space");
  await unsent(page, 1);
  await page.keyboard.press("Escape");
  await expect(confirm(page)).toBeVisible();

  net.release();
  await expect(mode(page)).toHaveText("-- DASHBOARD --");
  expect((await serverCard(request, id, cards[0].id)).is_done).toBe(true);
});

test("the browser's Back asks too, and keeps an open draft", async ({ page, request }) => {
  const title = `Unsaved back ${Date.now()}`;
  const { id } = await seedBoard(request, title, ["alpha"]);
  await openFromDashboard(page, title);
  await page.keyboard.press("i");
  await page.keyboard.press("a");
  await expect(field(page)).toHaveAttribute("data-ready", "true");
  await page.keyboard.type(" draft");

  await page.evaluate(() => history.back());
  await expect(confirm(page)).toContainText("The open card has unsaved text");
  await expect(page).toHaveURL(new RegExp(`/b/${id}$`));
  await page.keyboard.press("n");
  await expect(confirm(page)).toHaveCount(0);

  // The editor has the focus again, still in INSERT: go on typing and save.
  await page.keyboard.type(" more");
  await page.keyboard.press("Enter");
  await expect(row(page, "title")).toContainText("alpha draft more");
  await page.keyboard.press("Escape");
  await expect(cardView(page)).toHaveCount(0);
  await settled(page);
  await expect(card(page, "alpha draft more")).toBeVisible();

  // Nothing unsaved: Back just goes back.
  await page.evaluate(() => history.back());
  await expect(mode(page)).toHaveText("-- DASHBOARD --");
});

test("closing the tab warns only while something would be lost", async ({ page, request }) => {
  const { id } = await seedBoard(request, `Unsaved close ${Date.now()}`, ["alpha"]);
  const net = await stallable(page);
  await fullStorage(page);
  await page.goto(`/b/${id}`);
  await settled(page);
  const blocked = () =>
    page.evaluate(() => !window.dispatchEvent(new Event("beforeunload", { cancelable: true })));

  expect(await blocked()).toBe(false);
  net.hold();
  await page.keyboard.press("Space");
  await unsent(page, 1);
  expect(await blocked()).toBe(true);
  net.release();
  await settled(page);
  expect(await blocked()).toBe(false);

  // An open vim draft counts too.
  await page.keyboard.press("i");
  await page.keyboard.press("a");
  await expect(field(page)).toHaveAttribute("data-ready", "true");
  expect(await blocked()).toBe(false);
  await page.keyboard.type("x");
  expect(await blocked()).toBe(true);
});

test("Esc right after a change on a live board leaves without a key", async ({ page, request }) => {
  const { id } = await seedBoard(request, `Unsaved live ${Date.now()}`, ["alpha"]);
  await page.goto(`/b/${id}`);
  await settled(page);
  await newCard(page, "beta");
  await page.keyboard.press("Escape");
  await expect(mode(page)).toHaveText("-- DASHBOARD --");
  await page.goto(`/b/${id}`);
  await settled(page);
  await expectTitles(page, "Todo", ["alpha", "beta"]);
});

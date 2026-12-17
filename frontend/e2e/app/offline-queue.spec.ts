import { expect, test, type Page } from "@playwright/test";
import {
  BOB,
  BOB_STATE,
  card,
  expectTitles,
  mode,
  newCard,
  ORIGIN,
  seedBoard,
  serverCard,
  settled,
  stallable,
  STATE,
  unsent,
} from "./helpers";

// Changes the server hasn't answered are kept in the browser, and sent when the same user
// opens the board again (design §3.4). `stallable` holds the ops back, like a stalled
// network: the server never sees them from that page.

test.use({ storageState: STATE });

const message = (page: Page) => page.locator("main .message");

/** Closes the tab like a user does: the page gets its `pagehide` (page.close() alone may
 * skip it). Fails if the page asks first. */
async function closeTab(page: Page) {
  page.on("dialog", (d) => {
    throw new Error(`the page asked: ${d.type()}`);
  });
  await page.goto("about:blank");
  await page.close();
}

test("changes survive closing the tab, and a second user gets them", async ({
  page,
  context,
  browser,
}) => {
  const { id, cards } = await seedBoard(
    context.request,
    `Offline close ${Date.now()}`,
    ["alpha"],
    BOB,
  );
  const bob = await (await browser.newContext({ storageState: BOB_STATE })).newPage();
  await bob.goto(`/b/${id}`);
  await settled(bob);

  const net = await stallable(page);
  await page.goto(`/b/${id}`);
  await settled(page);
  net.hold();
  await page.keyboard.press("Space");
  await newCard(page, "beta");
  await unsent(page, 2);
  await closeTab(page);
  expect((await serverCard(context.request, id, cards[0].id)).is_done).toBe(false);

  const again = await context.newPage();
  await again.goto(`/b/${id}`);
  await expect(message(again)).toHaveText("sending 2 saved changes");
  await settled(again);
  await expectTitles(again, "Todo", ["alpha", "beta"]);
  await expectTitles(bob, "Todo", ["alpha", "beta"]);
  await expect(card(bob, "alpha").getByRole("checkbox")).toHaveAttribute("aria-checked", "true");
  expect((await serverCard(context.request, id, cards[0].id)).is_done).toBe(true);

  // They were sent once and for all.
  await again.reload();
  await settled(again);
  await expect(message(again)).toHaveText("");
  await expectTitles(again, "Todo", ["alpha", "beta"]);
  await bob.context().close();
});

test("Esc leaves without asking and says what is kept", async ({ page, request }) => {
  const { id, cards } = await seedBoard(request, `Offline esc ${Date.now()}`, ["alpha"]);
  const net = await stallable(page);
  await page.goto(`/b/${id}`);
  await settled(page);
  net.hold();
  await page.keyboard.press("Space");
  await unsent(page, 1);
  await page.keyboard.press("Escape");
  await expect(mode(page)).toHaveText("-- DASHBOARD --");
  await expect(message(page)).toHaveText(
    "1 change is kept in this browser; it is sent when you open the board again",
  );

  net.release(); // (what was held belongs to the closed connection)
  await page.keyboard.press("Enter");
  await settled(page);
  await expect(card(page, "alpha").getByRole("checkbox")).toHaveAttribute("aria-checked", "true");
  expect((await serverCard(request, id, cards[0].id)).is_done).toBe(true);
});

test("a change refused after reopening goes to the register", async ({
  page,
  context,
  playwright,
  baseURL,
}) => {
  const { id, cards } = await seedBoard(
    context.request,
    `Offline refused ${Date.now()}`,
    ["alpha"],
    BOB,
  );
  const net = await stallable(page);
  await page.goto(`/b/${id}`);
  await settled(page);
  net.hold();
  await page.keyboard.press("i");
  await page.keyboard.press("a");
  await expect(mode(page)).toHaveText("-- INSERT --");
  await page.keyboard.type(" mine");
  await page.keyboard.press("Enter");
  await expect(mode(page)).toHaveText("-- CARD --");
  await page.keyboard.press("Escape");
  await unsent(page, 1);
  await closeTab(page);

  const bob = await playwright.request.newContext({ baseURL, storageState: BOB_STATE });
  const r = await bob.post(`/api/boards/${id}/ops`, {
    headers: { Origin: ORIGIN },
    data: {
      client_id: crypto.randomUUID(),
      op: {
        op_id: crypto.randomUUID(),
        kind: "card.update",
        base_seq: 1_000_000,
        data: { id: cards[0].id, fields: { title: "bob's" } },
      },
    },
  });
  expect(r.ok(), await r.text()).toBe(true);
  await bob.dispose();

  const again = await context.newPage();
  await again.goto(`/b/${id}`);
  await expect(message(again)).toContainText("your text is in the register (p pastes it)");
  await settled(again);
  await expectTitles(again, "Todo", ["bob's"]);
  await again.keyboard.press("p");
  await settled(again);
  await expectTitles(again, "Todo", ["bob's", "alpha mine"]);
});

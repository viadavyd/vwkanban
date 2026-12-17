import { expect, test, type Browser, type Page } from "@playwright/test";
import {
  BOB,
  BOB_STATE,
  card,
  cardView,
  expectTitles,
  field,
  mode,
  newCard,
  row,
  seedBoard,
  settled,
  STATE,
} from "./helpers";

// The viewer role: the owner (the admin) switches BOB between editor and viewer with `r` in
// the members overlay while BOB has the board open. Keyboard only; nothing sleeps.

const VIEW_ONLY = "you can only view this board";
const message = (page: Page) => page.locator("main .message");
const viewOnly = (page: Page) => page.getByTestId("view-only");
const members = (page: Page) => page.getByRole("dialog", { name: "Members" });

async function twoUsers(browser: Browser) {
  const a = await browser.newContext({ storageState: STATE });
  const b = await browser.newContext({ storageState: BOB_STATE });
  return {
    pa: await a.newPage(),
    pb: await b.newPage(),
    request: a.request,
    close: () => a.close().then(() => b.close()),
  };
}

/** The owner opens the members overlay and selects BOB. */
async function selectBob(page: Page) {
  await page.keyboard.press("M");
  await expect(members(page).getByRole("option")).toHaveCount(2);
  const bob = members(page).locator(`[data-member="${BOB}"]`);
  if ((await bob.getAttribute("aria-selected")) !== "true") await page.keyboard.press("j");
  await expect(bob).toHaveAttribute("aria-selected", "true");
  return bob;
}

test("a member made a viewer can read but not change, until made an editor again", async ({
  browser,
}) => {
  const { pa, pb, request, close } = await twoUsers(browser);
  try {
    const board = await seedBoard(request, `Viewer ${Date.now()}`, ["alpha", "beta"], BOB);
    await pa.goto(`/b/${board.id}`);
    await pb.goto(`/b/${board.id}`);
    await settled(pa);
    await settled(pb);
    await expect(viewOnly(pb)).toHaveCount(0);

    const bob = await selectBob(pa);
    await pa.keyboard.press("r");
    await expect(bob).toContainText("viewer");
    await expect(members(pa).getByRole("status")).toHaveText(`${BOB} can now only view this board`);
    await expect(message(pb)).toHaveText("you can now only view this board");
    await expect(viewOnly(pb)).toBeVisible();

    // Every changing key is refused before anything opens or moves.
    for (const key of [
      "a",
      "A",
      "Space",
      "d",
      "x",
      "p",
      "P",
      "u",
      "Control+r",
      "s",
      "H",
      "L",
      "I",
    ]) {
      await pb.keyboard.press("j"); // clears the message
      await expect(message(pb)).toHaveText("");
      await pb.keyboard.press(key);
      await expect(message(pb)).toHaveText(VIEW_ONLY);
      await expect(mode(pb)).toHaveText("-- BOARD --");
    }
    await expectTitles(pb, "Todo", ["alpha", "beta"]);
    await card(pb, "alpha").getByRole("checkbox").click();
    await expect(message(pb)).toHaveText(VIEW_ONLY);
    await expect(card(pb, "alpha").getByRole("checkbox")).toHaveAttribute("aria-checked", "false");

    // A card opens to read, not to edit.
    await pb.keyboard.press("i");
    await expect(cardView(pb)).toBeVisible();
    for (const key of ["i", "a", "o", "O", "Space", "J", "K", "d", "u"]) {
      await pb.keyboard.press("j");
      await expect(pb.getByTestId("card-message")).toHaveText("");
      await pb.keyboard.press(key);
      await expect(pb.getByTestId("card-message")).toHaveText(VIEW_ONLY);
      await expect(field(pb)).toHaveCount(0);
    }
    await pb.keyboard.press("Escape");
    await expect(cardView(pb)).toHaveCount(0);

    // A viewer can't change roles, and is still one after a reload.
    await selectBob(pb);
    await pb.keyboard.press("r");
    await expect(members(pb).getByRole("status")).toHaveText(
      "only the board owner can change roles",
    );
    await pb.reload();
    await settled(pb);
    await expect(viewOnly(pb)).toBeVisible();

    await pa.keyboard.press("r");
    await expect(bob).toContainText("editor");
    await expect(message(pb)).toHaveText("you can now edit this board");
    await expect(viewOnly(pb)).toHaveCount(0);
    await newCard(pb, "gamma");
    await settled(pb);
    await pa.keyboard.press("Escape");
    await expect(card(pa, "gamma")).toBeVisible();
  } finally {
    await close();
  }
});

test("made a viewer while typing: the text goes to the register", async ({ browser }) => {
  const { pa, pb, request, close } = await twoUsers(browser);
  try {
    const board = await seedBoard(request, `Viewer draft ${Date.now()}`, ["alpha"], BOB);
    await pa.goto(`/b/${board.id}`);
    await pb.goto(`/b/${board.id}`);
    await settled(pa);
    await settled(pb);

    await pb.keyboard.press("i");
    for (let i = 0; i < 3; i++) await pb.keyboard.press("j"); // title, tags, due, description
    await pb.keyboard.press("a");
    await expect(mode(pb)).toHaveText("-- INSERT --");
    await pb.keyboard.type("my notes");

    await selectBob(pa);
    await pa.keyboard.press("r");
    await expect(viewOnly(pb)).toBeVisible();
    await pb.keyboard.type(" go on"); // the field is left alone
    await pb.keyboard.press("Escape");
    await expect(mode(pb)).toHaveText("-- NORMAL --");
    await pb.keyboard.press("Escape");
    await expect(row(pb, "description")).toContainText("my notes go on");
    await expect(row(pb, "description").getByTestId("choice")).toHaveText(VIEW_ONLY);
    await pb.keyboard.press("Escape");
    await expect(cardView(pb)).toHaveCount(0);
    await expect(message(pb)).toContainText("in the register");

    // Once an editor again, `p` pastes it.
    await pa.keyboard.press("r");
    await expect(viewOnly(pb)).toHaveCount(0);
    await pb.keyboard.press("p");
    await settled(pb);
    await expectTitles(pb, "Todo", ["alpha", "alpha"]);
    await pb.keyboard.press("i");
    await expect(row(pb, "description")).toHaveText("my notes go on");
  } finally {
    await close();
  }
});

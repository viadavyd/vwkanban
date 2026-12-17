import { expect, test, type Page } from "@playwright/test";
import { card, cardView, field, mode, seedBoard, serverCard, settled, STATE } from "./helpers";

// vim's `"+` register in a card's fields. The Clipboard API exists only on https and
// localhost, so most tests put a fake in its place (or take it away) to run the same
// anywhere. The "vim:" tests also run in Firefox.
test.use({ storageState: STATE });

type Fake = { text: string; refuse: boolean; hold: boolean; release: () => void };
declare global {
  interface Window {
    clip: Fake;
  }
}

/** navigator.clipboard = a fake (`window.clip`) that can refuse, or wait for `release()`. */
const fakeClipboard = (page: Page) =>
  page.addInitScript(() => {
    const clip: Fake = { text: "", refuse: false, hold: false, release: () => {} };
    window.clip = clip;
    const answer = async () => {
      if (clip.hold) await new Promise<void>((r) => (clip.release = r));
      if (clip.refuse) throw new DOMException("no", "NotAllowedError");
    };
    Object.defineProperty(navigator, "clipboard", {
      value: {
        readText: () => answer().then(() => clip.text),
        writeText: (t: string) => answer().then(() => void (clip.text = t)),
      },
    });
  });

const setClip = (page: Page, set: Partial<Fake>) =>
  page.evaluate((s) => void Object.assign(window.clip, s), set);
const clipText = (page: Page) => page.evaluate(() => window.clip.text);
const lines = (page: Page) => field(page).locator(".cm-line");
const notice = (page: Page) => page.getByTestId("card-message");

/** A new card, open, with `text` typed into its description (vim NORMAL, on line 1). */
async function describeCard(page: Page, name: string, text: string[]) {
  const board = await seedBoard(page.request, `${name} ${Date.now()}`, ["one"]);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await expect(card(page, "one")).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("i");
  await expect(cardView(page)).toBeVisible();
  await page.keyboard.type("jjj"); // title, tags, date, description
  await expect(cardView(page).locator('[data-row="description"]')).toHaveAttribute(
    "aria-current",
    "true",
  );
  await page.keyboard.press("a");
  await expect(field(page)).toHaveAttribute("data-ready", "true");
  for (const [i, line] of text.entries()) {
    if (i) await page.keyboard.press("Enter");
    await page.keyboard.type(line);
  }
  await page.keyboard.press("Escape");
  await expect(mode(page)).toHaveText("-- NORMAL --");
  await page.keyboard.type("gg0");
  return { board, id: board.cards[0].id };
}

test('vim: "+ copies, cuts and pastes through the system clipboard', async ({ page }) => {
  await fakeClipboard(page);
  const { board, id } = await describeCard(page, "Clipboard", ["one two", "three"]);

  await page.keyboard.type('"+yw');
  await expect.poll(() => clipText(page)).toBe("one ");
  await page.keyboard.type('"+dd');
  await expect.poll(() => clipText(page)).toBe("one two\n");
  await expect(lines(page)).toHaveText(["three"]);
  await page.keyboard.type('"+p'); // our own whole line: below
  await expect(lines(page)).toHaveText(["three", "one two"]);

  // From another app: the clipboard wins over what we copied last.
  await setClip(page, { text: "from\r\noutside" });
  await page.keyboard.type('gg0"+P');
  await expect(lines(page)).toHaveText(["from", "outsidethree", "one two"]);
  await setClip(page, { text: "X" });
  await page.keyboard.type('gg0"*2P'); // `"*` is the same; counts work
  await expect(lines(page).first()).toHaveText("XXfrom");
  await page.keyboard.press("A");
  await expect(mode(page)).toHaveText("-- INSERT --");
  await page.keyboard.press("Control+r");
  await page.keyboard.type("+!");
  await expect(lines(page).first()).toHaveText("XXfromX!");

  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await expect(mode(page)).toHaveText("-- CARD --");
  await settled(page);
  const saved = await serverCard(page.request, board.id, id);
  expect(saved.description).toBe("XXfromX!\noutsidethree\none two");
});

test('vim: keys typed while "+p waits are used after it; Esc gives up on it', async ({ page }) => {
  await fakeClipboard(page);
  await describeCard(page, "Clipboard wait", ["abc"]);
  await setClip(page, { text: "X", hold: true });
  await page.keyboard.type('"+pixy');
  await expect(notice(page)).toContainText("waiting for the browser's clipboard");
  await expect(lines(page)).toHaveText(["abc"]);
  await page.evaluate(() => window.clip.release());
  await expect(lines(page)).toHaveText(["axyXbc"]);
  await expect(notice(page)).toHaveText("");
  await page.keyboard.press("Escape");
  await expect(mode(page)).toHaveText("-- NORMAL --");

  await page.keyboard.type('"+p');
  await page.keyboard.press("Escape"); // one level: the field stays
  await page.evaluate(() => window.clip.release());
  await page.keyboard.type("x"); // the cursor is on the y
  await expect(lines(page)).toHaveText(["axXbc"]);
});

test('vim: a refused "+p says what to do instead, and changes nothing', async ({ page }) => {
  await fakeClipboard(page);
  await describeCard(page, "Clipboard refused", ["abc"]);
  await setClip(page, { text: "X", refuse: true });
  await page.keyboard.type('"+p');
  await expect(notice(page)).toContainText("Ctrl+V in INSERT");
  await expect(lines(page)).toHaveText(["abc"]);
});

test("without https, copying works and Ctrl+V pastes it", async ({ page }) => {
  await page.addInitScript(() =>
    Object.defineProperty(navigator, "clipboard", { value: undefined }),
  );
  await describeCard(page, "Clipboard http", ["one two"]);
  await page.keyboard.type('"+yw');
  await page.keyboard.type('"+p');
  await expect(notice(page)).toContainText("without https");
  await expect(lines(page)).toHaveText(["one two"]);
  await page.keyboard.press("A");
  await page.keyboard.press("Control+v"); // the browser's real clipboard
  await expect(lines(page)).toHaveText(["one twoone "]);
});

test("with the browser's real Clipboard API; a title stays on one line", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await describeCard(page, "Clipboard real", ["two"]);
  test.skip(!(await page.evaluate(() => isSecureContext)), "needs https or localhost");
  await page.keyboard.type('"+yy');
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe("two\n");
  await page.keyboard.press("Escape");
  await expect(mode(page)).toHaveText("-- CARD --");
  await page.keyboard.type("kkki");
  await expect(mode(page)).toHaveText("-- NORMAL --");
  await page.keyboard.type('$"+p');
  await expect(lines(page)).toHaveText(["onetwo"]);
});

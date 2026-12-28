import { expect, test, type Page } from "@playwright/test";
import {
  card,
  cardView,
  field,
  mode,
  newCard,
  row,
  seedBoard,
  serverCard,
  settled,
  STATE,
} from "./helpers";

// M5 card mode, keyboard only: the vim fields, the Esc ladder (plan §6), tags and due
// date, children, and the lazy editor chunk. Waits are web-first assertions and
// settled(page) (the sync dot); nothing sleeps. The "vim" tests also run in Firefox.
test.use({ storageState: STATE });

const EDITOR_CHUNK = /\/assets\/vim-[\w-]+\.js$/;

async function open(page: Page, title: string) {
  await expect(card(page, title)).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("i");
  await expect(cardView(page)).toBeVisible();
  await expect(mode(page)).toHaveText("-- CARD --");
}

/** j/k to a row of the card view (title, tags, date, description, child:<id>, add). */
async function to(page: Page, key: string) {
  const rows = cardView(page).locator("[data-row]");
  for (let i = 0; i < 20; i++) {
    const [at, want] = await rows.evaluateAll(
      (els, k) => [
        els.findIndex((e) => e.getAttribute("aria-current") === "true"),
        els.findIndex((e) => (e as HTMLElement).dataset.row === k),
      ],
      key,
    );
    if (want < 0) throw new Error(`no row ${key}`);
    if (at === want) return;
    await page.keyboard.press(want > at ? "j" : "k");
  }
  throw new Error(`can't reach row ${key}`);
}

async function editor(page: Page, vimMode: "NORMAL" | "INSERT") {
  await expect(field(page)).toHaveAttribute("data-ready", "true");
  await expect(mode(page)).toHaveText(`-- ${vimMode} --`);
}

test("vim: the Esc ladder, Esc and Ctrl+C, one level per press", async ({ page }) => {
  const board = await seedBoard(page.request, `M5 ladder ${Date.now()}`, ["ladder"]);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await open(page, "ladder");
  await to(page, "description");

  for (const back of ["Escape", "Control+c"]) {
    await page.keyboard.press("i");
    await editor(page, "NORMAL");
    // INSERT → NORMAL, staying in the field.
    await page.keyboard.press("i");
    await expect(mode(page)).toHaveText("-- INSERT --");
    await page.keyboard.type(back === "Escape" ? "esc " : "ctrl-c ");
    await page.keyboard.press(back);
    await expect(mode(page)).toHaveText("-- NORMAL --");
    await expect(field(page)).toBeVisible();
    // VISUAL → NORMAL.
    await page.keyboard.press("v");
    await expect(mode(page)).toHaveText("-- VISUAL --");
    await page.keyboard.press(back);
    await expect(mode(page)).toHaveText("-- NORMAL --");
    await expect(field(page)).toBeVisible();
    // A pending operator is cancelled; the field stays (and nothing was deleted).
    await page.keyboard.press("d");
    await page.keyboard.press(back);
    await expect(field(page)).toBeVisible();
    await page.keyboard.press("j");
    await expect(field(page)).toBeVisible();
    // Plain NORMAL: back to the card, and the field is saved.
    await page.keyboard.press(back);
    await expect(field(page)).toHaveCount(0);
    await expect(mode(page)).toHaveText("-- CARD --");
    await settled(page);
  }
  const saved = await serverCard(page.request, board.id, board.cards[0].id);
  expect(saved.description).toBe("ctrl-c esc ");

  // CARD → BOARD → DASHBOARD.
  await page.keyboard.press("Control+c");
  await expect(cardView(page)).toHaveCount(0);
  await expect(mode(page)).toHaveText("-- BOARD --");
  await page.keyboard.press("Escape");
  await expect(mode(page)).toHaveText("-- DASHBOARD --");
});

test("vim: ciw, dd, u and :w in the description", async ({ page }) => {
  const board = await seedBoard(page.request, `M5 vim ${Date.now()}`, ["edit me"]);
  const id = board.cards[0].id;
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await open(page, "edit me");
  await to(page, "description");
  await page.keyboard.press("a"); // INSERT at the end
  await editor(page, "INSERT");
  await page.keyboard.type("one two");
  await page.keyboard.press("Enter");
  await page.keyboard.type("three");
  await page.keyboard.press("Escape");
  await expect(mode(page)).toHaveText("-- NORMAL --");

  await page.keyboard.type("gg");
  await page.keyboard.type("ciwuno");
  await page.keyboard.press("Escape");
  await page.keyboard.type("jdd");
  await page.keyboard.type(":w");
  await page.keyboard.press("Enter");
  await settled(page);
  expect((await serverCard(page.request, board.id, id)).description).toBe("uno two");
  await expect(field(page)).toBeVisible(); // :w stays in the field

  await page.keyboard.press("u"); // vim's undo: the line comes back
  await page.keyboard.press("Escape"); // NORMAL → leave and save
  await expect(mode(page)).toHaveText("-- CARD --");
  await settled(page);
  expect((await serverCard(page.request, board.id, id)).description).toBe("uno two\nthree");
  await expect(row(page, "description")).toHaveText("uno two\nthree");
});

test("vim: Esc in the : prompt closes the prompt, not the field", async ({ page }) => {
  const board = await seedBoard(page.request, `Vim prompt ${Date.now()}`, ["prompt"]);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await open(page, "prompt");
  await to(page, "description");
  await page.keyboard.press("i");
  await editor(page, "NORMAL");
  await page.keyboard.press(":");
  const prompt = field(page).locator(".cm-vim-panel input");
  await expect(prompt).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(prompt).toHaveCount(0);
  await expect(field(page)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(mode(page)).toHaveText("-- CARD --");
});

test("vim: a title stays on one line; Enter in INSERT saves and leaves", async ({ page }) => {
  const board = await seedBoard(page.request, `Vim title ${Date.now()}`, ["one"]);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await open(page, "one");
  await page.keyboard.press("i");
  await editor(page, "NORMAL");
  const lines = field(page).locator(".cm-line");
  for (const key of ["o", "O"]) {
    await page.keyboard.press(key);
    await page.keyboard.press("Escape");
    await expect(mode(page)).toHaveText("-- NORMAL --");
    await expect(lines).toHaveCount(1);
  }
  await page.keyboard.press("A");
  await expect(mode(page)).toHaveText("-- INSERT --");
  await page.keyboard.type(" more");
  await page.keyboard.press("Enter");
  await expect(mode(page)).toHaveText("-- CARD --");
  await settled(page);
  const saved = await serverCard(page.request, board.id, board.cards[0].id);
  expect(saved.title).toBe("one more");
});

// Chromium only (no "vim:" in the name): Firefox hides a synthetic paste's clipboard data.
test("a multi-line paste into a title is joined with spaces", async ({ page }) => {
  const board = await seedBoard(page.request, `Title paste ${Date.now()}`, ["one"]);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await open(page, "one");
  await page.keyboard.press("a");
  await editor(page, "INSERT");
  await field(page)
    .locator(".cm-content")
    .evaluate((el) => {
      const clipboardData = new DataTransfer();
      clipboardData.setData("text/plain", " a\nb\nc");
      el.dispatchEvent(
        new ClipboardEvent("paste", { clipboardData, bubbles: true, cancelable: true }),
      );
    });
  await expect(field(page).locator(".cm-line")).toHaveCount(1);
  await page.keyboard.press("Enter");
  await expect(mode(page)).toHaveText("-- CARD --");
  await settled(page);
  const saved = await serverCard(page.request, board.id, board.cards[0].id);
  expect(saved.title).toBe("one a b c");
});

test("tags and due date: saved, shown on the tile; a bad date stays a draft", async ({ page }) => {
  const board = await seedBoard(page.request, `M5 fields ${Date.now()}`, ["fields"]);
  const id = board.cards[0].id;
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await open(page, "fields");

  await to(page, "tags");
  await page.keyboard.press("a");
  await editor(page, "INSERT");
  await page.keyboard.type("ui, bug ui");
  await page.keyboard.press("Enter"); // single line: save and leave
  await expect(mode(page)).toHaveText("-- CARD --");
  await to(page, "date");
  await page.keyboard.press("a");
  await page.keyboard.type("2026-12-24");
  await page.keyboard.press("Enter");
  await settled(page);
  let saved = await serverCard(page.request, board.id, id);
  expect(saved.tags).toEqual(["ui", "bug"]);
  expect(saved.date).toBe("2026-12-24");
  await expect(row(page, "tags").locator(".tag")).toHaveText(["ui", "bug"]);

  // Not a date: not sent; the draft stays on its row with the reason.
  await page.keyboard.press("a");
  await page.keyboard.type("x");
  await page.keyboard.press("Enter");
  await expect(row(page, "date").getByTestId("choice")).toContainText("YYYY-MM-DD");
  await expect(row(page, "date")).toContainText("2026-12-24x");
  await settled(page);
  expect((await serverCard(page.request, board.id, id)).date).toBe("2026-12-24");
  // Fix it from the draft: `i`, drop the x.
  await page.keyboard.press("i");
  await editor(page, "NORMAL");
  await page.keyboard.type("$x");
  await page.keyboard.press("Escape");
  await expect(row(page, "date").getByTestId("choice")).toHaveCount(0);

  // An optional time on the due date: `YYYY-MM-DD HH:MM`.
  await page.keyboard.press("a");
  await page.keyboard.type(" 14:30");
  await page.keyboard.press("Enter");
  await settled(page);
  expect((await serverCard(page.request, board.id, id)).date).toBe("2026-12-24 14:30");
  await expect(row(page, "date")).toContainText("2026-12-24 14:30");

  await page.keyboard.press("Escape");
  await expect(card(page, "fields").getByTestId("card-meta")).toHaveText(/due 12-24 14:30/);
  await expect(card(page, "fields").locator(".tag")).toHaveText(["ui", "bug"]);
});

test("children: [add child], o, O, Space, d and u", async ({ page }) => {
  const board = await seedBoard(page.request, `M5 children ${Date.now()}`, ["parent"]);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await open(page, "parent");
  const kids = cardView(page).getByTestId("child-title");

  await to(page, "add");
  await page.keyboard.press("i");
  await editor(page, "INSERT");
  await page.keyboard.type("two");
  await page.keyboard.press("Enter");
  await expect(mode(page)).toHaveText("-- CARD --");
  await page.keyboard.press("O"); // above "two"
  await page.keyboard.type("one");
  await page.keyboard.press("Enter");
  await page.keyboard.press("j"); // on "two"
  await page.keyboard.press("o"); // below "two"
  await page.keyboard.type("three");
  await page.keyboard.press("Enter");
  await settled(page);
  await expect(kids).toHaveText(["one", "two", "three"]);

  await page.keyboard.press("Space"); // the row is "three"
  await settled(page);
  const meta = card(page, "parent").getByTestId("card-meta");
  await expect(meta).toHaveText(/☐ 1\/3/);
  await page.keyboard.press("k");
  await page.keyboard.press("d"); // "two"
  await settled(page);
  await expect(kids).toHaveText(["one", "three"]);
  await expect(meta).toHaveText(/☐ 1\/2/);
  await page.keyboard.press("u");
  await settled(page);
  await expect(kids).toHaveText(["one", "two", "three"]);

  // J / K move the child with the cursor on it, and stop at the ends.
  await to(page, "title");
  for (let i = 0; i < 4; i++) await page.keyboard.press("j"); // on "one"
  await page.keyboard.press("J");
  await page.keyboard.press("J");
  await page.keyboard.press("J"); // already last
  await expect(kids).toHaveText(["two", "three", "one"]);
  await page.keyboard.press("K");
  await settled(page);
  await expect(kids).toHaveText(["two", "one", "three"]);
  await page.keyboard.press("u");
  await page.keyboard.press("u");
  await page.keyboard.press("u");
  await settled(page);
  await expect(kids).toHaveText(["one", "two", "three"]);

  // A child's title is a vim field too; `d` on the title row does nothing.
  await to(page, "title");
  await page.keyboard.press("d");
  await expect(cardView(page)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(meta).toHaveText(/☐ 1\/3/);
});

test("the editor chunk is fetched on the first card open only", async ({ page }) => {
  const chunks: string[] = [];
  page.on("request", (r) => {
    if (EDITOR_CHUNK.test(new URL(r.url()).pathname)) chunks.push(r.url());
  });
  const board = await seedBoard(page.request, `M5 lazy ${Date.now()}`, ["lazy"]);
  await page.goto("/");
  await expect(mode(page)).toHaveText("-- DASHBOARD --");
  await page.goto(`/b/${board.id}`);
  await settled(page);
  expect(chunks).toEqual([]);

  await open(page, "lazy");
  await expect.poll(() => chunks.length).toBe(1);
  await page.keyboard.press("Escape");
  await newCard(page, "second"); // a/A: the chunk is already there
  await open(page, "second");
  await page.keyboard.press("Escape");
  expect(chunks.length).toBe(1);
});

test("card mode: Ctrl+r redoes on this card only", async ({ page }) => {
  const board = await seedBoard(page.request, `card redo ${Date.now()}`, ["one", "two"]);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  const check = (title: string) => card(page, title).getByRole("checkbox");
  await open(page, "one");
  await page.keyboard.press("Space"); // the title row: the card itself
  await settled(page);
  await page.keyboard.press("u");
  await settled(page);
  await expect(check("one")).toHaveAttribute("aria-checked", "false");
  await page.keyboard.press("Escape");

  // The undone change was on "one": nothing to redo on "two".
  await page.keyboard.press("j");
  await open(page, "two");
  await page.keyboard.press("Control+r");
  await expect(cardView(page)).toContainText("nothing to redo on this card");
  await page.keyboard.press("Escape");

  await page.keyboard.press("k");
  await open(page, "one");
  await page.keyboard.press("Control+r");
  await settled(page);
  await expect(check("one")).toHaveAttribute("aria-checked", "true");
  await expect(cardView(page)).toBeVisible();
});

test("vim: :wq and :x save and leave, :q guards the text, :q! drops it", async ({ page }) => {
  const board = await seedBoard(page.request, `Vim quit ${Date.now()}`, ["quit"]);
  const saved = () => serverCard(page.request, board.id, board.cards[0].id);
  const ex = async (command: string) => {
    await page.keyboard.press("Escape"); // INSERT → NORMAL
    await expect(mode(page)).toHaveText("-- NORMAL --");
    await page.keyboard.type(command);
    await page.keyboard.press("Enter");
  };
  const left = async () => {
    await expect(field(page)).toHaveCount(0);
    await expect(mode(page)).toHaveText("-- CARD --");
    await settled(page);
  };
  const append = async (text: string) => {
    await page.keyboard.press("a");
    await editor(page, "INSERT");
    await page.keyboard.type(text);
  };
  const message = page.getByTestId("card-message");
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await open(page, "quit");
  await to(page, "description");

  await append("one");
  await ex(":wq");
  await left();
  expect((await saved()).description).toBe("one");

  await append(" two");
  await ex(":x");
  await left();
  expect((await saved()).description).toBe("one two");

  // Unsaved: `:q` stays, `:q!` goes back to the last save.
  await append(" three");
  await ex(":q");
  await expect(message).toContainText(":q! drops them");
  await expect(field(page)).toBeVisible();
  await page.keyboard.type(":w");
  await page.keyboard.press("Enter");
  await settled(page);
  await page.keyboard.type("A four");
  await ex(":q!");
  await left();
  await expect(page.getByTestId("card-description")).toHaveText("one two three");
  expect((await saved()).description).toBe("one two three");

  // Nothing unsaved: `:q` leaves, and the next key is the card's.
  await page.keyboard.press("i");
  await editor(page, "NORMAL");
  await page.keyboard.type(":q");
  await page.keyboard.press("Enter");
  await page.keyboard.press("k");
  await expect(row(page, "date")).toHaveAttribute("aria-current", "true");
  await left();

  // What can't be saved stays in the field, with the reason.
  await append("soon");
  await ex(":wq");
  await expect(message).toContainText("the due date is");
  await expect(field(page)).toBeVisible();
  await page.keyboard.type(":q!");
  await page.keyboard.press("Enter");
  await left();
  await expect(page.getByTestId("card-date")).toHaveText("no due date");

  // A new child: `:q!` makes none, `:wq` makes it.
  const children = cardView(page).locator('[data-row^="child:"]');
  for (const [command, count] of [
    [":q!", 0],
    [":wq", 1],
  ] as const) {
    await page.keyboard.press("o");
    await editor(page, "INSERT");
    await page.keyboard.type("kid");
    await ex(command);
    await left();
    await expect(children).toHaveCount(count);
  }
});

/** Where a row's text starts on the screen (shown or in the editor), and the card's box. */
async function place(page: Page, key: string) {
  return row(page, key).evaluate((el) => {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node = walker.nextNode();
    while (node && (!node.textContent?.trim() || node.parentElement?.closest(".num,.box,.label")))
      node = walker.nextNode();
    const range = document.createRange();
    range.selectNodeContents(node!);
    const text = range.getClientRects()[0];
    const box = el.closest('[data-testid="card-view"]')!.getBoundingClientRect();
    return { x: text.x, y: text.y, top: box.y, height: box.height };
  });
}

test("vim: the text stays in its place when a row is edited", async ({ page }) => {
  const long = "a long title that takes more than one line of the card, however wide it is here";
  const board = await seedBoard(page.request, `Place ${Date.now()}`, [long]);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await open(page, long);

  for (const [key, text] of [
    ["date", "2026-12-24"],
    ["description", "one line of text"],
  ]) {
    await to(page, key);
    await page.keyboard.press("a");
    await editor(page, "INSERT");
    await page.keyboard.type(text);
    await page.keyboard.press("Escape");
    await expect(mode(page)).toHaveText("-- NORMAL --");
    await page.keyboard.press("Escape");
    await expect(field(page)).toHaveCount(0);
  }
  await settled(page);

  for (const key of ["title", "date", "description"]) {
    await to(page, key);
    const before = await place(page, key);
    await page.keyboard.press("i");
    await editor(page, "NORMAL");
    const after = await place(page, key);
    for (const k of ["x", "y", "top", "height"] as const)
      expect(Math.abs(after[k] - before[k]), `${key}: ${k}`).toBeLessThanOrEqual(1);
    await page.keyboard.press("Escape");
    await expect(field(page)).toHaveCount(0);
  }
});

test("the overlays fit a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 780 });
  const board = await seedBoard(page.request, `Phone ${Date.now()}`, ["small"]);
  const dialog = page.getByRole("dialog");
  const fits = async (keys: string[]) => {
    for (const key of keys) {
      await page.keyboard.press(key);
      await expect(dialog).toBeVisible();
      const box = (await dialog.boundingBox())!;
      expect(box.x, key).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width, key).toBeLessThanOrEqual(390);
      expect(box.y + box.height, key).toBeLessThanOrEqual(780);
      await page.keyboard.press("Escape");
      await expect(dialog).toHaveCount(0);
    }
  };
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await fits(["i", "?", "M", "U"]);
  await page.goto("/");
  await expect(page.locator("[data-tile]").first()).toBeVisible();
  await fits(["a", "T", "P"]);
});

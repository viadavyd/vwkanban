import { expect, test } from "@playwright/test";
import { card, column, expectSelected, mode, seedBoard, settled, STATE } from "./helpers";

// `/`, n and N on the board: every card stays, matches are highlighted, the selection jumps.
test.use({ storageState: STATE });

test("search: / highlights while typing, Enter n N jump, Esc clears one level", async ({
  page,
  request,
}) => {
  const titles = ["alpha", "Foo one", "beta", "foo two", "gamma", "a foo three"];
  const board = await seedBoard(request, `search ${Date.now()}`, titles);
  await page.goto(`/b/${board.id}`);
  await settled(page);
  await expectSelected(page, "alpha");
  const type = (keys: string) => page.keyboard.type(keys);
  const line = page.getByRole("textbox", { name: "Search cards" });
  const pending = page.getByTestId("pending");
  const found = page.locator("[data-card].match .title");
  const foos = ["Foo one", "foo two", "a foo three"];

  // While typing: highlighted, nothing hidden, the selection stays.
  await type("/");
  await expect(line).toBeFocused();
  await expect(line).toHaveValue("");
  await type("foo");
  await expect(found).toHaveText(foos);
  await expect(page.locator("[data-card]")).toHaveCount(titles.length);
  await expectSelected(page, "alpha");
  await page.keyboard.press("Enter");
  await expect(line).toHaveCount(0);
  await expectSelected(page, "Foo one");
  await expect(pending).toHaveText("/foo 1/3");

  // n and N wrap, and take a count.
  await type("n");
  await expectSelected(page, "foo two");
  await type("nn");
  await expectSelected(page, "Foo one");
  await type("N");
  await expectSelected(page, "a foo three");
  await type("2n");
  await expectSelected(page, "foo two");
  await type("k");
  await expect(pending).toHaveText("/foo -/3");
  await type("N");
  await expectSelected(page, "Foo one");

  // Esc in the line restores the previous search.
  await type("/gam");
  await expect(found).toHaveText(["gamma"]);
  await page.keyboard.press("Escape");
  await expect(line).toHaveCount(0);
  await expect(found).toHaveText(foos);
  await expectSelected(page, "Foo one");

  // A click on a card keeps the line open and typing.
  await type("/be");
  await card(page, "gamma").click();
  await expect(line).toBeFocused();
  await type("ta");
  await expect(line).toHaveValue("beta");
  await page.keyboard.press("Escape");
  await expectSelected(page, "gamma");

  // Across columns: from the empty last column it wraps to the first match.
  await type("2l");
  await expect(column(page, "Done")).toHaveClass(/current/);
  await type("n");
  await expectSelected(page, "Foo one");

  // Esc clears a count, then the mark, then the search, then leaves the board.
  await type("x3");
  await expect(pending).toHaveText("3…");
  await page.keyboard.press("Escape");
  await expect(pending).toHaveText(/^x: #\d+$/);
  await page.keyboard.press("Escape");
  await expect(pending).toHaveText("/foo 1/3");
  await page.keyboard.press("Escape");
  await expect(pending).toHaveCount(0);
  await expect(found).toHaveCount(0);
  await expect(mode(page)).toHaveText("-- BOARD --");

  // By number; no match keeps the selection and says so; an empty search clears it.
  await type(`/#${board.cards[4].number}`);
  await page.keyboard.press("Enter");
  await expectSelected(page, "gamma");
  await type("/nowhere");
  await page.keyboard.press("Enter");
  await expect(page.getByText("no match: nowhere")).toBeVisible();
  await expectSelected(page, "gamma");
  await type("/");
  await page.keyboard.press("Enter");
  await expect(pending).toHaveCount(0);

  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(/\/$/);
});

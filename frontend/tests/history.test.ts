import { describe as suite, expect, it } from "vitest";
import type { Card, HistoryEntry } from "../src/lib/api/boards";
import { describe, historyTarget } from "../src/lib/history";

const entry = (kind: string, over: Partial<HistoryEntry> = {}): HistoryEntry => ({
  seq: 1,
  created_at: "2026-12-17T10:00:00Z",
  actor: "alice",
  kind,
  card_id: null,
  number: null,
  title: null,
  parent_id: null,
  is_done: null,
  children: 0,
  fields: [],
  column_id: null,
  column: null,
  imported: null,
  columns_created: null,
  updated: null,
  removed: null,
  ...over,
});
const onCard = (kind: string, over: Partial<HistoryEntry> = {}) =>
  entry(kind, { card_id: "c", number: 12, title: "Fix it", ...over });

suite("describe", () => {
  const update = (fields: string[], over: Partial<HistoryEntry> = {}) =>
    describe(onCard("card.update", { fields, ...over }));

  it("says what happened to a card", () => {
    expect(describe(onCard("card.create"))).toBe('added #12 "Fix it"');
    expect(describe(onCard("card.create", { children: 2 }))).toBe(
      'added #12 "Fix it" with 2 children',
    );
    expect(describe(onCard("card.create", { parent_id: "p" }))).toBe('added child #12 "Fix it"');
    expect(describe(onCard("card.move", { column: "Doing" }))).toBe(
      'moved #12 "Fix it", now in Doing',
    );
    expect(describe(onCard("card.move"))).toBe('moved #12 "Fix it"'); // the column is gone
    expect(describe(onCard("card.delete", { children: 1 }))).toBe(
      'deleted #12 "Fix it" with 1 child',
    );
    expect(describe(onCard("card.restore"))).toBe('restored #12 "Fix it"');
  });

  it("names the fields an update wrote, and nothing it doesn't know", () => {
    expect(update(["title"])).toBe('edited the title of #12 "Fix it"');
    expect(update(["title", "tags", "date"])).toBe(
      'edited the title, tags and due date of #12 "Fix it"',
    );
    expect(update([])).toBe('edited #12 "Fix it"');
    expect(update(["is_done"], { is_done: true })).toBe('marked #12 "Fix it" done');
    expect(update(["is_done"], { is_done: false })).toBe('marked #12 "Fix it" not done');
    expect(update(["title", "is_done"], { is_done: true })).toBe(
      'edited the title of #12 "Fix it" and marked it done',
    );
    expect(describe(entry("card.delete", { card_id: "c" }))).toBe("deleted a card"); // purged
  });

  it("says what happened to a column", () => {
    const column = "Review";
    expect(describe(entry("status.create", { column }))).toBe('added column "Review"');
    expect(describe(entry("status.update", { column, fields: ["name"] }))).toBe(
      'renamed a column to "Review"',
    );
    expect(describe(entry("status.update", { column, fields: ["color"] }))).toBe(
      'recoloured column "Review"',
    );
    expect(describe(entry("status.update", { column, fields: ["name", "color"] }))).toBe(
      'renamed a column to "Review" and recoloured it',
    );
    expect(describe(entry("status.move", { column }))).toBe('moved column "Review"');
    expect(describe(entry("status.delete"))).toBe("deleted a column");
  });

  it("counts an import, and survives an unknown kind", () => {
    expect(describe(entry("board.import", { imported: 1, columns_created: 0 }))).toBe(
      "imported 1 card",
    );
    expect(describe(entry("board.import", { imported: 12, columns_created: 2 }))).toBe(
      "imported 12 cards and 2 new columns",
    );
    expect(
      describe(entry("board.import", { imported: 1, updated: 3, removed: 1, columns_created: 0 })),
    ).toBe("synced the board from a CSV: 1 new, 3 updated, 1 deleted card");
    expect(describe(entry("card.archive"))).toBe("changed the board");
  });
});

suite("historyTarget", () => {
  const live = new Map(
    [
      { id: "c", parent_card_id: null },
      { id: "kid", parent_card_id: "c" },
      { id: "orphan", parent_card_id: "gone" },
    ].map((c) => [c.id, c as Card]),
  );
  const target = (e: HistoryEntry) => historyTarget(e, (id) => live.get(id));

  it("opens the card, or a child's parent", () => {
    expect(target(onCard("card.update"))).toEqual({ id: "c" });
    expect(target(onCard("card.update", { card_id: "kid", parent_id: "c" }))).toEqual({ id: "c" });
  });

  it("says why there is nothing to open", () => {
    const deleted = { message: "#12 was deleted" };
    expect(target(onCard("card.update", { card_id: "x" }))).toEqual(deleted);
    expect(target(onCard("card.update", { card_id: "orphan" }))).toEqual(deleted);
    expect(target(entry("card.delete", { card_id: "x" }))).toEqual({
      message: "that card was deleted",
    });
    expect(target(entry("status.move", { column_id: "s" }))).toEqual({
      message: "this change has no card to open",
    });
  });
});

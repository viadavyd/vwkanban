import { describe, expect, it } from "vitest";
import { CHANGES, refuses, roleNews } from "../src/lib/keys/access";
import { bindingsFor, type Action } from "../src/lib/keys/keymap";

/** What a viewer may do: everything that isn't in CHANGES. */
const READS: Record<"board" | "card", Action[]> = {
  board: [
    ...(["left", "down", "up", "right", "first", "last", "count", "goPrefix"] as const),
    ...(["search", "nextMatch", "previousMatch", "open", "copy"] as const),
    ...(["members", "history", "exportCsv", "help", "back"] as const),
  ],
  card: ["down", "up", "help", "back"],
};

describe("a viewer's keys", () => {
  it("every action of each screen either reads or changes the board", () => {
    const bound = {
      board: [...bindingsFor("board"), ...bindingsFor("count"), ...bindingsFor("go")],
      card: bindingsFor("card"),
    };
    for (const screen of ["board", "card"] as const) {
      const actions = [...new Set(bound[screen].map((b) => b.action))];
      expect([...READS[screen], ...CHANGES[screen]].sort(), screen).toEqual(actions.sort());
    }
  });

  it("refuses changes to a viewer only", () => {
    expect(refuses(true, "board", "create")).toBe(true);
    expect(refuses(true, "board", "copy")).toBe(false);
    expect(refuses(true, "card", "edit")).toBe(true);
    expect(refuses(false, "board", "create")).toBe(false);
    expect(refuses(false, "card", "edit")).toBe(false);
  });

  it("tells a role change only when it changes what they can do", () => {
    expect(roleNews("editor", "viewer")).toBe("you can now only view this board");
    expect(roleNews("viewer", "editor")).toBe("you can now edit this board");
    expect(roleNews("viewer", "owner")).toBe("you can now edit this board");
    expect(roleNews("editor", "owner")).toBeNull();
    expect(roleNews("viewer", "viewer")).toBeNull();
  });
});

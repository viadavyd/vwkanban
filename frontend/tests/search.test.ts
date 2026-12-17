import { describe, expect, it } from "vitest";
import { findMatches, searchLabel, stepMatch, type Match } from "../src/lib/keys/search";
import { card } from "./fixtures";

const columns = [
  [
    card("c1", "a0", { title: "Fix the Login page", tags: ["Bug", "ui"] }),
    card("c2", "a1", { title: "Write docs", description: "How to log in\nand out" }),
  ],
  [],
  [
    card("c12", "a0", { title: "Release 12", tags: ["bugfix"] }),
    card("c3", "a1", { title: "Parent" }),
  ],
];
const kids = new Map([["c3", [card("k9", "a0", { title: "Ship the Logo", description: "bug" })]]]);
const find = (q: string) => findMatches(q, columns, kids).map((m) => m.id);

describe("findMatches", () => {
  it("finds text in titles, descriptions, tags and child titles, in board order", () => {
    expect(find("log")).toEqual(["c1", "c2", "c3"]);
    expect(find("LOGIN")).toEqual(["c1"]);
    expect(find("bug")).toEqual(["c1", "c12"]); // not a child's description
    expect(find("nowhere")).toEqual([]);
    expect(findMatches("parent", columns, kids)).toEqual([{ id: "c3", col: 2, row: 1 }]);
  });

  it("needs every word, in any field", () => {
    expect(find("page bug")).toEqual(["c1"]);
    expect(find("  parent   logo ")).toEqual(["c3"]);
    expect(find("docs bug")).toEqual([]);
  });

  it("matches #tag exactly and #12 as the card number only", () => {
    expect(find("#bug")).toEqual(["c1"]);
    expect(find("#BUGFIX")).toEqual(["c12"]);
    expect(find("#bu")).toEqual([]);
    expect(find("#12")).toEqual(["c12"]);
    expect(find("#1")).toEqual(["c1"]);
    expect(find("#bug login")).toEqual(["c1"]);
    expect(find("#9")).toEqual([]); // a child's number
  });

  it("finds nothing for a blank query, nor #0 for cards without a number yet", () => {
    expect(find("")).toEqual([]);
    expect(find("  ")).toEqual([]);
    expect(findMatches("#0", [[card("x", "", { number: 0 })]], new Map())).toEqual([]);
  });

  it("takes special characters literally", () => {
    const cards = [card("a", "a0", { title: "a.b (c) #" }), card("b", "a1", { title: "axb" })];
    const ids = (q: string) => findMatches(q, [cards], new Map()).map((m) => m.id);
    expect(ids("a.b")).toEqual(["a"]);
    expect(ids("(c)")).toEqual(["a"]);
    expect(ids("#")).toEqual(["a"]);
  });

  it("sees a changed card", () => {
    const before = card("a", "a0", { title: "old" });
    expect(findMatches("old", [[before]], new Map())).toHaveLength(1);
    expect(findMatches("old", [[{ ...before, title: "new" }]], new Map())).toEqual([]);
  });
});

describe("stepMatch", () => {
  const matches: Match[] = [
    { id: "a", col: 0, row: 1 },
    { id: "b", col: 0, row: 4 },
    { id: "c", col: 2, row: 0 },
  ];
  const step = (col: number, row: number, dir: "next" | "previous", times?: number) =>
    stepMatch(matches, { col, row }, dir, times)?.id;

  it("goes to the match after or before the selection, wrapping", () => {
    expect(step(0, 0, "next")).toBe("a");
    expect(step(0, 1, "next")).toBe("b");
    expect(step(0, 9, "next")).toBe("c");
    expect(step(2, 0, "next")).toBe("a");
    expect(step(2, 0, "previous")).toBe("b");
    expect(step(0, 2, "previous")).toBe("a");
    expect(step(0, 1, "previous")).toBe("c");
  });

  it("starts from an empty column too", () => {
    expect(step(1, -1, "next")).toBe("c");
    expect(step(1, -1, "previous")).toBe("b");
  });

  it("repeats by the count, wrapping", () => {
    expect(step(0, 0, "next", 3)).toBe("c");
    expect(step(0, 1, "next", 3)).toBe("a");
    expect(step(0, 1, "previous", 2)).toBe("b");
    expect(step(0, 1, "previous", 9999)).toBe("a");
  });

  it("stays on the only match, and has nowhere to go without one", () => {
    expect(stepMatch([matches[0]], { col: 0, row: 1 }, "next")?.id).toBe("a");
    expect(stepMatch([matches[0]], { col: 0, row: 1 }, "previous")?.id).toBe("a");
    expect(stepMatch([], { col: 0, row: 1 }, "next")).toBeUndefined();
  });

  it("labels the query with the position of the selection", () => {
    expect(searchLabel("foo", matches, "b")).toBe("/foo 2/3");
    expect(searchLabel("foo", matches, null)).toBe("/foo -/3");
    expect(searchLabel("foo", [], "b")).toBe("/foo -/0");
    expect(searchLabel("x".repeat(99), matches, "a")).toBe(`/${"x".repeat(23)}… 1/3`);
  });
});

import { describe, expect, it } from "vitest";
import {
  gather,
  pasteOp,
  rescue,
  rescuedHint,
  snapshot,
  type Register,
} from "../src/lib/sync/register";
import { setDone, updateCard } from "../src/lib/sync/ops";
import { card, TODO } from "./fixtures";

describe("register", () => {
  const parent = card("c1", "a0", { title: "P", tags: ["ui"], date: "2026-12-01", is_done: true });
  const kids = [
    card("k1", "a0", { status_id: null, parent_card_id: "c1", title: "one" }),
    card("k2", "a1", { status_id: null, parent_card_id: "c1", title: "two", is_done: true }),
  ];

  it("snapshots content without identity", () => {
    const snap = snapshot(parent, kids);
    expect(snap).toEqual({
      title: "P",
      description: "",
      tags: ["ui"],
      date: "2026-12-01",
      is_done: true,
      children: [
        { title: "one", description: "", tags: [], date: null, is_done: false },
        { title: "two", description: "", tags: [], date: null, is_done: true },
      ],
    });
    snap.tags.push("x");
    expect(parent.tags).toEqual(["ui"]); // a copy, not a reference
  });

  it("pastes as a new card with new ids for it and its children, every time", () => {
    const snap = snapshot(parent, kids);
    const a = pasteOp(3, snap, TODO.id, { after_id: "c9" });
    const b = pasteOp(3, snap, TODO.id);
    if (a.kind !== "card.create" || b.kind !== "card.create") throw new Error(a.kind);
    expect(a.data).toMatchObject({ status_id: TODO.id, after_id: "c9", title: "P", is_done: true });
    expect(b.data.after_id).toBeUndefined();
    const all = [
      a.data.id,
      b.data.id,
      ...a.data.children!.map((c) => c.id),
      ...b.data.children!.map((c) => c.id),
    ];
    expect(new Set(all).size).toBe(6);
    expect(all).not.toContain("c1");
    expect(a.data.children!.map((c) => c.title)).toEqual(["one", "two"]);
  });

  it("pastes above a card with before_id only", () => {
    const op = pasteOp(1, snapshot(parent, []), TODO.id, { before_id: "c9" });
    expect(op.data).toMatchObject({ status_id: TODO.id, before_id: "c9" });
    expect("after_id" in op.data).toBe(false);
  });

  it("sends no children field for a card without children", () => {
    const op = pasteOp(1, snapshot(parent, []), TODO.id);
    expect("children" in op.data).toBe(false);
  });
});

describe("refused text", () => {
  const c1 = card("c1", "a0", { title: "one", tags: ["ui"] });
  const refuse = (reg: Register, title: string, id = "c1") =>
    rescue(reg, updateCard(1, id, { title }), { card: id === "c1" ? c1 : undefined, children: [] });

  it("is a copy of the card with the refused edit; the next refusal joins it", () => {
    const one = refuse(null, "mine");
    expect(one).toMatchObject({ cards: [{ snapshot: { title: "mine", tags: ["ui"] } }] });
    const two = refuse(one, "gone card", "c7");
    expect(two).toMatchObject({
      cards: [{ snapshot: { title: "mine" } }, { snapshot: { title: "gone card" } }],
    });
    expect(one).toMatchObject({ cards: { length: 1 } }); // not changed in place
  });

  it("starts afresh once pasted, and says which copy it replaces", () => {
    const one = refuse({ kind: "copy", snapshot: snapshot(c1, []) }, "mine");
    expect(rescuedHint(one)).toBe(
      'your text is in the register, in place of the copied "one" (p pastes it)',
    );
    if (one?.kind !== "rescued") throw new Error();
    const pasted: Register = { ...one, pasted: true };
    expect(rescuedHint(pasted)).toBe("");
    expect(refuse(pasted, "again")).toMatchObject({ cards: [{ snapshot: { title: "again" } }] });
  });

  it("leaves the register alone for an op without text", () => {
    const copy: Register = { kind: "copy", snapshot: snapshot(c1, []) };
    expect(rescue(copy, setDone(1, "c1", true), { card: c1, children: [] })).toBe(copy);
  });

  it("an unsaved card view joins it too, once", () => {
    const snap = snapshot(c1, []);
    const reg = gather(refuse(null, "mine"), snap);
    expect(reg).toMatchObject({ cards: { length: 2 } });
    expect(gather(reg, { ...snap })).toBe(reg);
  });
});

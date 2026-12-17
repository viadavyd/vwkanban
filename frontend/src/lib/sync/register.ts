// The board register (plan §4.3): one unnamed register per tab. `y` and `d` put a snapshot
// of the card and its children in it (a copy); `x` marks a card to move instead. `p` / `P` paste
// a copy as new cards (new ids; the server assigns numbers) or moves the marked card. The
// system clipboard is not used in the MVP.
//
// Text the server refused goes here too (`rescue`, `gather`). Several refusals gather, each
// as a card of its own, until `p` has pasted them; then the next one starts afresh.

import type { Card } from "../api/boards";
import { uuid7 } from "../ids";
import { createCard, type ChildData, type Neighbours, type Op } from "./ops";

/** A card's content without identity: what a paste recreates. */
export type Snapshot = Required<Omit<ChildData, "id">> & {
  children: Required<Omit<ChildData, "id">>[];
};

/** A card with refused text. */
interface Rescued {
  /** The card and its children it stands for, so that later refusals join it. */
  id?: string;
  kids: string[];
  snapshot: Snapshot;
}

export type Register =
  | { kind: "copy"; snapshot: Snapshot }
  | {
      kind: "rescued";
      cards: Rescued[];
      pasted: boolean;
      /** The title of the copied card that was in the register before */
      replaced?: string;
    }
  | { kind: "move"; id: string }
  | null;

const content = (c: Card) => ({
  title: c.title,
  description: c.description,
  tags: [...c.tags],
  date: c.date,
  is_done: c.is_done,
});

export function snapshot(card: Card, children: readonly Card[]): Snapshot {
  return { ...content(card), children: children.map(content) };
}

/** The op that pastes `snap` into a column, next to a card (or at the end). */
export function pasteOp(seq: number, snap: Snapshot, statusId: string, at: Neighbours = {}): Op {
  const { children, ...card } = snap;
  return createCard(seq, {
    status_id: statusId,
    ...at,
    ...card,
    ...(children.length && { children: children.map((c) => ({ id: uuid7(), ...c })) }),
  });
}

// --- refused text ----------------------------------------------------------------------

type Content = Required<Omit<ChildData, "id">>;

const filled = (d: Omit<ChildData, "id">): Content => ({
  title: d.title,
  description: d.description ?? "",
  tags: [...(d.tags ?? [])],
  date: d.date ?? null,
  is_done: d.is_done ?? false,
});

/** The refused cards `p` hasn't pasted yet. */
const waiting = (reg: Register): Rescued[] =>
  reg?.kind === "rescued" && !reg.pasted ? reg.cards : [];

/** Adds a card view's unsaved card to the register. */
export function gather(reg: Register, snap: Snapshot): Register {
  const cards = waiting(reg);
  const json = JSON.stringify(snap);
  if (cards.some((c) => JSON.stringify(c.snapshot) === json)) return reg;
  return { kind: "rescued", cards: [...cards, { kids: [], snapshot: snap }], pasted: false };
}

/** Adds the text of a refused op to the register: a whole new card, or a copy of the
 * card with the refused edit. Returns `reg` itself if the op has no text. */
export function rescue(
  reg: Register,
  op: Op,
  from: { card?: Card; children: readonly Card[]; title?: string },
): Register {
  const cards = waiting(reg).map((c) => ({
    ...c,
    kids: [...c.kids],
    snapshot: { ...c.snapshot, children: [...c.snapshot.children] },
  }));
  if (op.kind === "card.create") {
    const { id, parent_id, children = [], ...d } = op.data;
    const parent = cards.find((c) => parent_id !== undefined && c.id === parent_id);
    if (parent) {
      parent.kids.push(id);
      parent.snapshot.children.push(filled(d));
    } else {
      cards.push({
        id,
        kids: children.map((c) => c.id),
        snapshot: { ...filled(d), children: children.map(filled) },
      });
    }
  } else if (op.kind === "card.update") {
    const { id, fields } = op.data;
    if (Object.keys(fields).every((f) => f === "is_done")) return reg;
    const same = cards.find((c) => c.id === id);
    const parent = cards.find((c) => c.kids.includes(id));
    if (same) Object.assign(same.snapshot, fields);
    else if (parent) {
      const i = parent.kids.indexOf(id);
      parent.snapshot.children[i] = { ...parent.snapshot.children[i], ...fields };
    } else {
      const old = from.card
        ? snapshot(from.card, from.children)
        : { ...filled({ title: from.title ?? "(a deleted card)" }), children: [] };
      cards.push({
        id,
        kids: from.card ? from.children.map((c) => c.id) : [],
        snapshot: { ...old, ...fields },
      });
    }
  } else return reg;
  const replaced =
    reg?.kind === "copy" ? reg.snapshot.title : reg?.kind === "rescued" ? reg.replaced : undefined;
  return { kind: "rescued", cards, pasted: false, ...(replaced !== undefined && { replaced }) };
}

/** Where the refused text is, to follow the reason in a message; "" if there is none. */
export function rescuedHint(reg: Register): string {
  const n = waiting(reg).length;
  if (!n) return "";
  const what = n === 1 ? "p pastes it" : `p pastes ${n} cards`;
  const replaced = reg?.kind === "rescued" ? reg.replaced : undefined;
  const instead = replaced === undefined ? "" : `, in place of the copied "${replaced}"`;
  return `your text is in the register${instead} (${what})`;
}

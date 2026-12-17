// Search on the board (plan §4.3): `/` sets a query, every matching card is highlighted
// and n / N jump between the matches in board order: columns left to right, cards top to
// bottom, wrapping around.
//
// The words of a query must all match, ignoring case: `#12` is card number 12, `#bug` the
// tag "bug" exactly, anything else text in the title, the description, a tag or a child's
// title.

import type { Card } from "../api/boards";
import type { Cursor } from "./board";

export interface Match extends Cursor {
  id: string;
}

// Lower-cased once per card: a changed card is a new object, an unchanged one is reused.
const texts = new WeakMap<Card, { title: string; all: string; tags: string[] }>();

function textOf(card: Card) {
  let t = texts.get(card);
  if (!t) {
    const title = card.title.toLowerCase();
    const tags = card.tags.map((x) => x.toLowerCase());
    // A word has no spaces, so it never matches across two fields.
    t = { title, tags, all: [title, card.description.toLowerCase(), ...tags].join("\n") };
    texts.set(card, t);
  }
  return t;
}

type Test = (card: Card, kids: readonly Card[]) => boolean;

function wordTest(word: string): Test {
  if (/^#\d+$/.test(word)) {
    const n = Number(word.slice(1));
    return (card) => n > 0 && card.number === n; // 0: not numbered yet
  }
  if (word.length > 1 && word.startsWith("#")) {
    const tag = word.slice(1);
    return (card) => textOf(card).tags.includes(tag);
  }
  return (card, kids) =>
    textOf(card).all.includes(word) || kids.some((k) => textOf(k).title.includes(word));
}

/** The matching cards in board order; none for a blank query. `columns` are the cards of
 * each column, `kids` the children by parent id. */
export function findMatches(
  query: string,
  columns: readonly (readonly Card[])[],
  kids: ReadonlyMap<string, readonly Card[]>,
): Match[] {
  const tests = query.toLowerCase().split(/\s+/).filter(Boolean).map(wordTest);
  if (!tests.length) return [];
  return columns.flatMap((cards, col) =>
    cards.flatMap((card, row) =>
      tests.every((t) => t(card, kids.get(card.id) ?? [])) ? [{ id: card.id, col, row }] : [],
    ),
  );
}

/** The match `times` steps after (n) or before (N) the cursor, wrapping; undefined if
 * there is none. The cursor need not be on a match. */
export function stepMatch(
  matches: readonly Match[],
  at: Cursor,
  dir: "next" | "previous",
  times = 1,
): Match | undefined {
  const len = matches.length;
  if (!len) return undefined;
  const order = (m: Match) => m.col - at.col || m.row - at.row;
  if (dir === "next") {
    const after = matches.findIndex((m) => order(m) > 0);
    return matches[((after < 0 ? 0 : after) + times - 1) % len];
  }
  const before = matches.filter((m) => order(m) < 0).length; // 0: wraps to the last one
  return matches[(((before - times) % len) + len) % len];
}

const SHOWN_MAX = 24;

/** The search in the top bar: `/foo 2/5`, or `/foo -/5` when the selection isn't a match. */
export function searchLabel(
  query: string,
  matches: readonly Match[],
  selectedId: string | null,
): string {
  const i = matches.findIndex((m) => m.id === selectedId);
  const q = query.length > SHOWN_MAX ? `${query.slice(0, SHOWN_MAX - 1)}…` : query;
  return `/${q} ${i < 0 ? "-" : i + 1}/${matches.length}`;
}

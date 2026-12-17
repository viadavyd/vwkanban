// Board selection (plan §4.3): h/l move between columns (empty ones too) and keep the row,
// clamped to the column; j/k move within a column and stop at its ends. A count repeats a
// movement (3j) or picks a card (5G).

import type { Direction } from "./grid";

export interface Cursor {
  col: number;
  /** -1 = the column is empty */
  row: number;
}

export function clampRow(row: number, length: number): number {
  return length === 0 ? -1 : Math.min(Math.max(row, 0), length - 1);
}

const COUNT_MAX = 9999;

/** A pending count (0 = none) after one more digit key. */
export function addDigit(count: number, digit: string): number {
  return Math.min(count * 10 + Number(digit), COUNT_MAX);
}

/** The row `gg` (`end` = "first") or `G` ("last") goes to; with a count, both go to that
 * card (1 = the first), or the last one if there are fewer. */
export function jumpRow(length: number, end: "first" | "last", count = 0): number {
  return clampRow(count ? count - 1 : end === "first" ? 0 : length - 1, length);
}

/** `lengths[i]` = number of cards in column i. `want` = the row h/l try to keep. `times` =
 * the count. */
export function moveCursor(
  lengths: number[],
  cur: Cursor,
  dir: Direction,
  want = cur.row,
  times = 1,
): Cursor {
  if (lengths.length === 0) return { col: -1, row: -1 };
  const col = Math.min(Math.max(cur.col, 0), lengths.length - 1);
  switch (dir) {
    case "left":
    case "right": {
      const next = Math.min(
        Math.max(col + (dir === "left" ? -times : times), 0),
        lengths.length - 1,
      );
      return { col: next, row: clampRow(want, lengths[next]) };
    }
    case "up":
    case "down": {
      const row = clampRow(cur.row + (dir === "up" ? -times : times), lengths[col]);
      return { col, row };
    }
  }
}

/** Where the selection goes after the card at `row` is deleted: the next card, else the
 * previous one, else none. `length` is the column's length before the delete. */
export function rowAfterDelete(row: number, length: number): number {
  return clampRow(row, length - 1);
}

/** H/L: where column `i` goes, as the neighbour it passes, or null at the edge. */
export function columnMove(
  ids: readonly string[],
  i: number,
  dir: "left" | "right",
): { to: number; after_id?: string; before_id?: string } | null {
  if (i < 0 || i >= ids.length) return null;
  if (dir === "left") return i === 0 ? null : { to: i - 1, before_id: ids[i - 1] };
  return i === ids.length - 1 ? null : { to: i + 1, after_id: ids[i + 1] };
}

export const COLUMN_NAME_MAX = 40;

/** An error for a column name, or null if it is fine. Names are unique per board,
 * case-insensitively (the server checks too). `self` = the column being renamed. */
export function columnNameError(
  name: string,
  columns: readonly { id: string; name: string }[],
  self?: string,
): string | null {
  const n = name.trim();
  if (!n) return "a name is required";
  if (n.length > COLUMN_NAME_MAX) return `at most ${COLUMN_NAME_MAX} characters`;
  const clash = columns.find((c) => c.id !== self && c.name.toLowerCase() === n.toLowerCase());
  return clash ? `a column named "${clash.name}" already exists` : null;
}

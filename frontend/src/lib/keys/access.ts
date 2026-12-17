// What a viewer (a read-only member) may do. Each screen asks `refuses` once, before it
// runs an action, so nothing opens or changes first. The server refuses their writes anyway.

import type { Role } from "../api/boards";
import type { Action } from "./keymap";

export const VIEW_ONLY = "you can only view this board";

/** The actions that change the board, per screen. A new one goes in here (or in the list
 * of reading actions in tests/access.test.ts, which fails until it is in one of them). */
export const CHANGES: Record<"board" | "card", ReadonlySet<Action>> = {
  // `columnPrefix` covers every column command; `mark` and the pastes are moves.
  board: new Set<Action>([
    "create",
    "createAbove",
    "toggleDone",
    "delete",
    "mark",
    "paste",
    "pasteAbove",
    "undo",
    "redo",
    "columnPrefix",
    "columnLeft",
    "columnRight",
    "importCsv",
  ]),
  card: new Set<Action>([
    "edit",
    "append",
    "openBelow",
    "openAbove",
    "toggleDone",
    "childDown",
    "childUp",
    "delete",
    "undo",
    "redo",
  ]),
};

export const refuses = (viewOnly: boolean, screen: "board" | "card", action: Action) =>
  viewOnly && CHANGES[screen].has(action);

/** What to tell a user whose role changed; null if they can do the same as before. */
export function roleNews(before: Role, now: Role): string | null {
  if ((before === "viewer") === (now === "viewer")) return null;
  return now === "viewer" ? "you can now only view this board" : "you can now edit this board";
}

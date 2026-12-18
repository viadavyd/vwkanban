// The activity history's text (plan §4.4 `U`): one sentence per event, saying only what
// the log tells, and the card that Enter opens.

import type { Card, HistoryEntry } from "./api/boards";

const FIELD_NAMES: Record<string, string> = {
  title: "title",
  description: "description",
  tags: "tags",
  date: "due date",
};

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "a", "a and b", "a, b and c" */
function list(words: string[]): string {
  return words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words.at(-1)}`;
}

/** `#12 "title"`, `child #13 "title"`; a purged card has neither. */
function cardName(e: HistoryEntry): string {
  if (e.number === null) return "a card";
  return `${e.parent_id ? "child " : ""}#${e.number} "${e.title ?? ""}"`;
}

const columnName = (e: HistoryEntry) => (e.column === null ? "a column" : `column "${e.column}"`);

function updatedCard(e: HistoryEntry): string {
  const done = e.fields.includes("is_done") ? `marked ${e.is_done ? "done" : "not done"}` : "";
  const names = e.fields.filter((f) => f !== "is_done").map((f) => FIELD_NAMES[f] ?? f);
  if (done && !names.length) return `marked ${cardName(e)} ${e.is_done ? "done" : "not done"}`;
  const what = names.length ? `the ${list(names)} of ` : "";
  return `edited ${what}${cardName(e)}${done ? ` and ${done.replace("marked", "marked it")}` : ""}`;
}

function updatedColumn(e: HistoryEntry): string {
  const [name, color] = [e.fields.includes("name"), e.fields.includes("color")];
  if (name) return `renamed a column to "${e.column}"${color ? " and recoloured it" : ""}`;
  return `${color ? "recoloured" : "edited"} ${columnName(e)}`;
}

/** What the actor did, without their name: `moved #12 "title", now in Doing`. */
export function describe(e: HistoryEntry): string {
  const kids = e.children ? ` with ${plural(e.children, "child", "children")}` : "";
  switch (e.kind) {
    case "card.create":
      return `added ${cardName(e)}${kids}`;
    case "card.update":
      return updatedCard(e);
    case "card.move":
      // The log has no "from": it may have moved within its column.
      return `moved ${cardName(e)}${e.column === null ? "" : `, now in ${e.column}`}`;
    case "card.delete":
      return `deleted ${cardName(e)}${kids}`;
    case "card.restore":
      return `restored ${cardName(e)}${kids}`;
    case "status.create":
      return `added ${columnName(e)}`;
    case "status.update":
      return updatedColumn(e);
    case "status.move":
      return `moved ${columnName(e)}`;
    case "status.delete":
      return `deleted ${columnName(e)}`;
    case "board.import": {
      const columns = e.columns_created ? ` and ${plural(e.columns_created, "new column")}` : "";
      if (e.updated != null || e.removed != null)
        return `synced the board from a CSV: ${e.imported ?? 0} new, ${e.updated ?? 0} updated, ${plural(e.removed ?? 0, "deleted card")}${columns}`;
      return `imported ${plural(e.imported ?? 0, "card")}${columns}`;
    }
    default:
      return "changed the board"; // a kind newer than this page
  }
}

/** The card view that shows the changed card (a child's is its parent's), or why there is
 * none. `find` looks a live card up on the board. */
export function historyTarget(
  e: HistoryEntry,
  find: (cardId: string) => Card | undefined | null,
): { id: string } | { message: string } {
  if (!e.card_id) return { message: "this change has no card to open" };
  const card = find(e.card_id);
  const id = card?.parent_card_id ?? card?.id;
  if (!id || !find(id))
    return { message: `${e.number === null ? "that card" : `#${e.number}`} was deleted` };
  return { id };
}

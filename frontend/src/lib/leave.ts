// Leaving a screen that holds unsaved work (plan §3.4: never lose text). The board sets a
// guard; the router asks it when the browser's Back / Forward would leave the board.

/** True if the screen may close now; a string if it may, with a notice for the dashboard.
 * False: it stays, and closes itself later or has asked the user. */
export type MayLeave = boolean | string;
type Guard = () => MayLeave;

let guard: Guard | null = null;

/** Sets the screen's guard; returns a function that removes it. */
export function guardLeave(g: Guard): () => void {
  guard = g;
  return () => {
    if (guard === g) guard = null;
  };
}

export function mayLeave(): MayLeave {
  return guard?.() ?? true;
}

/** The dashboard's notice after leaving with changes that the browser keeps. */
export function keptNotice(ops: number): string {
  return ops === 1
    ? "1 change is kept in this browser; it is sent when you open the board again"
    : `${ops} changes are kept in this browser; they are sent when you open the board again`;
}

/** What leaving would lose, as a question; null if nothing. `ops`: the unanswered changes
 * that could not be kept in the browser. */
export function unsavedQuestion(ops: number, draft: boolean): string | null {
  const parts = [];
  if (ops) parts.push(ops === 1 ? "1 change isn't saved yet." : `${ops} changes aren't saved yet.`);
  if (draft) parts.push("The open card has unsaved text.");
  return parts.length ? `${parts.join(" ")} Leave and lose it?` : null;
}

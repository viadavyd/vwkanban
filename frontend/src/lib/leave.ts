// Leaving a screen that holds unsaved work (plan §3.4: never lose text). The board sets a
// guard; the router asks it when the browser's Back / Forward would leave the board.

/** True if the screen may close now. False: it stays, and the guard has asked the user. */
type Guard = () => boolean;

let guard: Guard | null = null;

/** Sets the screen's guard; returns a function that removes it. */
export function guardLeave(g: Guard): () => void {
  guard = g;
  return () => {
    if (guard === g) guard = null;
  };
}

export function mayLeave(): boolean {
  return guard?.() ?? true;
}

/** What leaving would lose, as a question; null if nothing. */
export function unsavedQuestion(ops: number, draft: boolean): string | null {
  const parts = [];
  if (ops) parts.push(ops === 1 ? "1 change isn't saved yet." : `${ops} changes aren't saved yet.`);
  if (draft) parts.push("The open card has unsaved text.");
  return parts.length ? `${parts.join(" ")} Leave and lose it?` : null;
}

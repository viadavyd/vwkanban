// The system clipboard behind vim's `"+` register (`"*` is the same one). No CodeMirror
// imports: vim.ts wires it to the editor. The async Clipboard API exists only on https and
// localhost, and this app is often served over plain http. There, copying falls back to the
// old `copy` command; reading has no fallback (only the browser's own paste may do it).

/** What a vim register holds. */
export interface Clip {
  text: string;
  linewise: boolean;
  blockwise: boolean;
}

export interface ClipboardEnv {
  /** navigator.clipboard, where the page may use it */
  api: Partial<Pick<Clipboard, "readText" | "writeText">> | undefined;
  /** The old way to copy, during a key press. False if the browser refused. */
  legacyCopy: (text: string) => boolean;
}

const PASTE_HINT = "Ctrl+V in INSERT pastes";
export const NO_READ = `this page can't read the clipboard without https; ${PASTE_HINT}`;
export const READ_REFUSED = `the browser didn't allow reading the clipboard; ${PASTE_HINT}`;
export const EMPTY = "there is no text in the clipboard";
export const WRITE_FAILED = "couldn't copy to the system clipboard; p in a field still pastes it";
export const WAITING = "waiting for the browser's clipboard… (Esc cancels)";

/** `document.execCommand("copy")`, with our text in place of the selection. */
function legacyCopy(text: string): boolean {
  let copied = false;
  const oncopy = (e: ClipboardEvent) => {
    e.preventDefault();
    e.stopImmediatePropagation(); // CodeMirror would put its selection there
    e.clipboardData?.setData("text/plain", text);
    copied = !!e.clipboardData;
  };
  document.addEventListener("copy", oncopy, { capture: true });
  try {
    return document.execCommand("copy") && copied;
  } catch {
    return false;
  } finally {
    document.removeEventListener("copy", oncopy, { capture: true });
  }
}

const browserEnv = (): ClipboardEnv => ({ api: navigator.clipboard, legacyCopy });

/** Copies; false if neither way worked. Without the API it copies at once, while the
 * browser still sees the key press. */
export async function writeClipboard(text: string, env = browserEnv()): Promise<boolean> {
  if (env.api?.writeText) {
    try {
      await env.api.writeText(text);
      return true;
    } catch {
      // refused: try the old way
    }
  }
  return env.legacyCopy(text);
}

/** The clipboard's text, or why there is none to paste. */
export async function readClipboard(
  env: Pick<ClipboardEnv, "api"> = browserEnv(),
): Promise<{ text: string } | { error: string }> {
  if (!env.api?.readText) return { error: NO_READ };
  try {
    const text = (await env.api.readText()).replace(/\r\n?/g, "\n");
    return text ? { text } : { error: EMPTY };
  } catch {
    return { error: READ_REFUSED };
  }
}

/** Clipboard text as a register. What we copied ourselves keeps its shape (`last`); text
 * from elsewhere is whole lines if it ends with a line break, as in vim. A single-line
 * field has no lines to paste. */
export function toClip(text: string, last: Clip | null, singleLine: boolean): Clip {
  if (singleLine) return { text: text.replace(/\n+$/, ""), linewise: false, blockwise: false };
  if (last?.text === text) return last;
  return { text, linewise: text.endsWith("\n"), blockwise: false };
}

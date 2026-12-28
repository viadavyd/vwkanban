// The single source of truth for keys (plan §4.3). The dispatcher, the help overlay and
// the uniqueness test all read KEYMAP; no other file binds keys.
//
// Modes stack: a screen mode (dashboard, board) with overlays on top (help, prompt,
// confirm). Esc / Ctrl+C always go back exactly one level; the dashboard is the top level.
// `column` is the board's `s` prefix (plan §4.3: no timeout, Esc cancels).
// `go` is its `g` prefix (gg) and `count` a pending count (3j, 5G); in these two any key
// they don't bind cancels them and then does what it does on the board (dispatch.ts).
// `search` is its `/` line (a text input, like `prompt`).
// `members` is the board's `M` overlay (list; the owner adds, removes and switches roles).
// `history` is its `U` overlay (a read-only list; Enter opens the changed card).
// `password` is the dashboard's `P` overlay (three inputs; Tab moves between them).
// `tokens` is its `T` overlay (tokens for AI agents: list, create, revoke, copy).
// `card` is the card view (a field cursor over the card's rows); `field` is a CodeMirror
// vim editor on one row. In `field` the dispatcher binds nothing but the way back:
// Esc / Ctrl+C leave only from plain vim NORMAL (plan §4.2); everything else is vim's.

export type Mode =
  | "dashboard"
  | "board"
  | "count"
  | "go"
  | "column"
  | "search"
  | "members"
  | "history"
  | "password"
  | "tokens"
  | "card"
  | "field"
  | "help"
  | "prompt"
  | "confirm";

export type Action =
  | "left"
  | "down"
  | "up"
  | "right"
  | "count"
  | "goPrefix"
  | "first"
  | "last"
  | "open"
  | "edit"
  | "append"
  | "openBelow"
  | "openAbove"
  | "create"
  | "createAbove"
  | "toggleDone"
  | "copy"
  | "paste"
  | "pasteAbove"
  | "mark"
  | "undo"
  | "redo"
  | "columnPrefix"
  | "search"
  | "nextMatch"
  | "previousMatch"
  | "members"
  | "history"
  | "exportCsv"
  | "importCsv"
  | "columnLeft"
  | "columnRight"
  | "cycleColor"
  | "childDown"
  | "childUp"
  | "rename"
  | "toggleRole"
  | "delete"
  | "logout"
  | "password"
  | "tokens"
  | "help"
  | "back"
  | "submit"
  | "yes"
  | "no";

export interface Binding {
  mode: Mode;
  /** Key names as produced by keyName(): "j", "Q", "?", "Enter", "Esc", "C-c". */
  keys: readonly string[];
  action: Action;
  help: string;
}

export const MODE_LABEL: Record<Mode, string> = {
  dashboard: "Dashboard",
  board: "Board",
  count: "Counts (n = a number)",
  go: "Jumps (after g)",
  column: "Columns (after s)",
  search: "Search (after /)",
  members: "Members (after M)",
  history: "Activity history (after U)",
  password: "Change password (after P)",
  tokens: "Agent tokens (after T)",
  card: "Card",
  field: "Field (vim)",
  help: "Help",
  prompt: "Prompt",
  confirm: "Confirm",
};

export const KEYMAP: readonly Binding[] = [
  // Dashboard (top level: no Esc binding, there is nothing to go back to)
  { mode: "dashboard", keys: ["h"], action: "left", help: "select the board to the left" },
  { mode: "dashboard", keys: ["j"], action: "down", help: "select the board below" },
  { mode: "dashboard", keys: ["k"], action: "up", help: "select the board above" },
  { mode: "dashboard", keys: ["l"], action: "right", help: "select the board to the right" },
  { mode: "dashboard", keys: ["Enter"], action: "open", help: "open the selected board" },
  { mode: "dashboard", keys: ["a"], action: "create", help: "create a board" },
  { mode: "dashboard", keys: ["r"], action: "rename", help: "rename the selected board" },
  {
    mode: "dashboard",
    keys: ["d"],
    action: "delete",
    help: "delete the selected board (asks for its title)",
  },
  { mode: "dashboard", keys: ["P"], action: "password", help: "change your password" },
  {
    mode: "dashboard",
    keys: ["T"],
    action: "tokens",
    help: "tokens for AI agents (MCP): create, revoke",
  },
  { mode: "dashboard", keys: ["Q"], action: "logout", help: "log out" },
  { mode: "dashboard", keys: ["?"], action: "help", help: "show this help" },

  // Board
  { mode: "board", keys: ["h"], action: "left", help: "previous column" },
  { mode: "board", keys: ["j"], action: "down", help: "next card in the column" },
  { mode: "board", keys: ["k"], action: "up", help: "previous card in the column" },
  { mode: "board", keys: ["l"], action: "right", help: "next column" },
  { mode: "board", keys: ["G"], action: "last", help: "last card of the column" },
  { mode: "board", keys: ["g"], action: "goPrefix", help: "jump commands (below)" },
  {
    mode: "board",
    keys: ["1", "2", "3", "4", "5", "6", "7", "8", "9"],
    action: "count",
    help: "start a count (below)",
  },
  {
    mode: "board",
    keys: ["/"],
    action: "search",
    help: "search: words in the title, text, tags or children; #tag; #12 = card 12",
  },
  { mode: "board", keys: ["n"], action: "nextMatch", help: "next match of the search" },
  { mode: "board", keys: ["N"], action: "previousMatch", help: "previous match of the search" },
  { mode: "board", keys: ["i"], action: "open", help: "open the card" },
  { mode: "board", keys: ["a"], action: "create", help: "new card below the selection" },
  { mode: "board", keys: ["A"], action: "createAbove", help: "new card above the selection" },
  {
    mode: "board",
    keys: ["d"],
    action: "delete",
    help: "delete the card (with its children); it goes into the register",
  },
  { mode: "board", keys: ["Space"], action: "toggleDone", help: "toggle done" },
  { mode: "board", keys: ["y"], action: "copy", help: "copy the card (with its children)" },
  { mode: "board", keys: ["x"], action: "mark", help: "mark the card to move (then p or P)" },
  {
    mode: "board",
    keys: ["p"],
    action: "paste",
    help: "paste below: a copy, or move the marked card here",
  },
  {
    mode: "board",
    keys: ["P"],
    action: "pasteAbove",
    help: "paste above: a copy, or move the marked card here",
  },
  { mode: "board", keys: ["u"], action: "undo", help: "undo your last change" },
  { mode: "board", keys: ["C-r"], action: "redo", help: "redo what you just undid" },
  { mode: "board", keys: ["s"], action: "columnPrefix", help: "column commands (below)" },
  { mode: "board", keys: ["H"], action: "columnLeft", help: "move the column left" },
  { mode: "board", keys: ["L"], action: "columnRight", help: "move the column right" },
  { mode: "board", keys: ["M"], action: "members", help: "members of this board" },
  { mode: "board", keys: ["U"], action: "history", help: "activity history: who changed what" },
  { mode: "board", keys: ["E"], action: "exportCsv", help: "export the board as CSV" },
  {
    mode: "board",
    keys: ["I"],
    action: "importCsv",
    help: "import cards from a CSV file (shows what it adds; y to import)",
  },
  {
    mode: "board",
    keys: ["Esc", "C-c"],
    action: "back",
    help: "clear the x-mark, else the search, else back to the dashboard",
  },
  { mode: "board", keys: ["?"], action: "help", help: "show this help" },

  // Counts: a number, then one of these (0 is a digit only here, after another digit)
  {
    mode: "count",
    keys: ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"],
    action: "count",
    help: "next digit of the count",
  },
  { mode: "count", keys: ["h"], action: "left", help: "n columns left" },
  { mode: "count", keys: ["j"], action: "down", help: "n cards down" },
  { mode: "count", keys: ["k"], action: "up", help: "n cards up" },
  { mode: "count", keys: ["l"], action: "right", help: "n columns right" },
  { mode: "count", keys: ["G"], action: "last", help: "nth card of the column (also n g g)" },
  { mode: "count", keys: ["g"], action: "goPrefix", help: "jump commands, with the count" },
  { mode: "count", keys: ["n"], action: "nextMatch", help: "nth next match of the search" },
  { mode: "count", keys: ["N"], action: "previousMatch", help: "nth previous match" },
  { mode: "count", keys: ["Esc", "C-c"], action: "back", help: "cancel" },

  // Jumps: `g` then one of these
  {
    mode: "go",
    keys: ["g"],
    action: "first",
    help: "first card of the column (after a count: the nth)",
  },
  { mode: "go", keys: ["Esc", "C-c"], action: "back", help: "cancel (the count too)" },

  // Column commands: `s` then one of these
  { mode: "column", keys: ["a"], action: "create", help: "new column to the right" },
  { mode: "column", keys: ["r"], action: "rename", help: "rename the column" },
  { mode: "column", keys: ["c"], action: "cycleColor", help: "next column colour" },
  { mode: "column", keys: ["d"], action: "delete", help: "delete the column (only if empty)" },
  { mode: "column", keys: ["Esc", "C-c"], action: "back", help: "cancel" },

  // Search line: `/` on the board. Everything else is typed into it
  {
    mode: "search",
    keys: ["Enter"],
    action: "submit",
    help: "jump to the next match (an empty search clears it)",
  },
  { mode: "search", keys: ["Esc", "C-c"], action: "back", help: "cancel, keep the last search" },

  // Card view: `i` on the board. Rows: title, tags, due date, description, children,
  // [add child]
  { mode: "card", keys: ["j"], action: "down", help: "next row" },
  { mode: "card", keys: ["k"], action: "up", help: "previous row" },
  {
    mode: "card",
    keys: ["i"],
    action: "edit",
    help: "edit the row in vim NORMAL (on [add child]: new child)",
  },
  { mode: "card", keys: ["a"], action: "append", help: "edit the row in vim INSERT, at the end" },
  { mode: "card", keys: ["o"], action: "openBelow", help: "new child below the row" },
  { mode: "card", keys: ["O"], action: "openAbove", help: "new child above the row" },
  {
    mode: "card",
    keys: ["Space"],
    action: "toggleDone",
    help: "toggle done (title row: the card; child row: that child)",
  },
  { mode: "card", keys: ["J"], action: "childDown", help: "move the child on this row down" },
  { mode: "card", keys: ["K"], action: "childUp", help: "move the child on this row up" },
  { mode: "card", keys: ["d"], action: "delete", help: "delete the child on this row" },
  { mode: "card", keys: ["u"], action: "undo", help: "undo your last change to this card" },
  { mode: "card", keys: ["C-r"], action: "redo", help: "redo what you just undid on this card" },
  { mode: "card", keys: ["Esc", "C-c"], action: "back", help: "back to the board" },
  { mode: "card", keys: ["?"], action: "help", help: "show this help" },

  // Field: vim editing (normal, insert, visual) belongs to CodeMirror
  {
    mode: "field",
    keys: ["Esc", "C-c"],
    action: "back",
    help: "in INSERT / VISUAL: back to NORMAL; in NORMAL: save and back to the card",
  },

  // Members overlay: `M` on the board
  { mode: "members", keys: ["j"], action: "down", help: "next member" },
  { mode: "members", keys: ["k"], action: "up", help: "previous member" },
  { mode: "members", keys: ["a"], action: "create", help: "add a member by username (owner)" },
  { mode: "members", keys: ["d"], action: "delete", help: "remove the member (owner)" },
  {
    mode: "members",
    keys: ["r"],
    action: "toggleRole",
    help: "switch the member between editor and viewer, who can only read (owner)",
  },
  { mode: "members", keys: ["Esc", "C-c"], action: "back", help: "close" },

  // Activity history overlay: `U` on the board
  { mode: "history", keys: ["j"], action: "down", help: "older change" },
  { mode: "history", keys: ["k"], action: "up", help: "newer change" },
  {
    mode: "history",
    keys: ["Enter"],
    action: "open",
    help: "open the changed card (a child: its parent)",
  },
  { mode: "history", keys: ["Esc", "C-c"], action: "back", help: "close" },

  // Change password overlay: `P` on the dashboard (Tab / Shift+Tab are the browser's)
  {
    mode: "password",
    keys: ["Enter"],
    action: "submit",
    help: "change the password (Tab: next field); logs out your other devices, revokes your agent tokens",
  },
  { mode: "password", keys: ["Esc", "C-c"], action: "back", help: "cancel" },

  // Agent tokens overlay: `T` on the dashboard
  { mode: "tokens", keys: ["j"], action: "down", help: "next token" },
  { mode: "tokens", keys: ["k"], action: "up", help: "previous token" },
  {
    mode: "tokens",
    keys: ["a"],
    action: "create",
    help: "create a token (asks your password; shown once)",
  },
  {
    mode: "tokens",
    keys: ["y"],
    action: "copy",
    help: "copy the new token's setup command for an agent",
  },
  { mode: "tokens", keys: ["d"], action: "delete", help: "revoke the token" },
  { mode: "tokens", keys: ["Esc", "C-c"], action: "back", help: "close" },

  // Overlays
  { mode: "help", keys: ["Esc", "C-c", "?"], action: "back", help: "close help" },
  { mode: "prompt", keys: ["Enter"], action: "submit", help: "save" },
  { mode: "prompt", keys: ["Esc", "C-c"], action: "back", help: "cancel" },
  { mode: "confirm", keys: ["y"], action: "yes", help: "yes" },
  { mode: "confirm", keys: ["n", "Esc", "C-c"], action: "no", help: "no, cancel" },
];

/** Ex commands in a field (registered with vim's defineEx by lib/editor/vim.ts). */
export interface ExCommand {
  /** Full name and the shortest abbreviation vim accepts: `:write` / `:w`. */
  name: "write" | "wq" | "xit" | "quit" | "edit";
  short: string;
  help: string;
  /** With `!`. */
  bangHelp: string;
}

export const EX_COMMANDS: readonly ExCommand[] = [
  {
    name: "write",
    short: "w",
    help: "save the field and stay in it",
    bangHelp: "save mine over a teammate's newer change",
  },
  {
    name: "wq",
    short: "wq",
    help: "save the field and leave it",
    bangHelp: "save mine over a teammate's newer change and leave",
  },
  {
    name: "xit",
    short: "x",
    help: "the same as :wq",
    bangHelp: "the same as :wq!",
  },
  {
    name: "quit",
    short: "q",
    help: "leave the field (if it has no unsaved changes)",
    bangHelp: "leave the field and drop my unsaved changes",
  },
  {
    name: "edit",
    short: "e",
    help: "reload the field (if it has no unsaved changes)",
    bangHelp: "drop my draft and take the current value",
  },
];

/** vim's keys for the system clipboard, for help (lib/editor/vim.ts makes them work). */
export const CLIPBOARD_KEYS: readonly HelpRow[] = [
  { keys: ['"+y', '"+d'], help: "copy / cut to the system clipboard (then a motion, as y and d)" },
  { keys: ['"+p', '"+P'], help: "paste from the system clipboard (needs https)" },
  { keys: ["Ctrl+R +"], help: "in INSERT: the same (Ctrl+V works too, also without https)" },
];

/** Key typed before a mode's keys (shown in help as "s a"). */
export const PREFIX: Partial<Record<Mode, string>> = { count: "n", go: "g", column: "s" };

/** Screens with a help overlay (`?`). */
export type HelpScreen = "dashboard" | "board" | "card";

/** The sections each screen's help shows: the screen itself, then every mode it can push
 * (its prefix, overlays, prompts and confirms), then help's own keys. Between them the
 * screens show every binding in KEYMAP (tests/keymap.test.ts checks it). */
export const HELP_SECTIONS: Record<HelpScreen, readonly Mode[]> = {
  dashboard: ["dashboard", "password", "tokens", "prompt", "confirm", "help"],
  board: [
    "board",
    "count",
    "go",
    "column",
    "search",
    "members",
    "history",
    "prompt",
    "confirm",
    "help",
  ],
  card: ["card", "field", "help"],
};

/** One help row: the keys as shown ("s a", "Ctrl+C", ":w!") and what they do. */
export interface HelpRow {
  keys: string[];
  help: string;
}

/** How a key reads in help: a prefix mode's keys as "s a" (its Esc / Ctrl+C as is). */
export function helpKey(mode: Mode, key: string): string {
  const prefix = PREFIX[mode];
  return prefix && key !== "Esc" && key !== "C-c"
    ? `${prefix} ${displayKey(key)}`
    : displayKey(key);
}

/** The rows of one help section; the field section adds the ex commands
 * and the clipboard keys. */
export function helpRows(mode: Mode): HelpRow[] {
  const rows = bindingsFor(mode).map((b) => ({
    keys: [...new Set(b.keys.map((k) => helpKey(mode, k)))], // digits read as one key
    help: b.help,
  }));
  if (mode === "field") {
    for (const c of EX_COMMANDS)
      rows.push(
        { keys: [`:${c.short}`], help: c.help },
        { keys: [`:${c.short}!`], help: c.bangHelp },
      );
    rows.push(...CLIPBOARD_KEYS);
  }
  return rows;
}

/** Modes whose keys also work while focus is in a text input (their own inputs). */
export const INPUT_MODES: ReadonlySet<Mode> = new Set(["prompt", "password", "search"]);

export function bindingsFor(mode: Mode): Binding[] {
  return KEYMAP.filter((b) => b.mode === mode);
}

export function lookup(mode: Mode, key: string): Action | undefined {
  return KEYMAP.find((b) => b.mode === mode && b.keys.includes(key))?.action;
}

export interface KeyLike {
  key: string;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
  shiftKey?: boolean;
}

/** A stable name for a keydown, or null for combinations we never bind (Alt, Meta, and
 * Ctrl+Shift, which is the browser's: hard reload, dev tools). */
export function keyName(e: KeyLike): string | null {
  if (e.metaKey || e.altKey) return null;
  if (e.key === "Escape") return e.ctrlKey ? null : "Esc";
  if (e.ctrlKey && e.shiftKey) return null;
  if (e.ctrlKey) return e.key.length === 1 ? `C-${e.key.toLowerCase()}` : null;
  if (e.key === " ") return "Space";
  return e.key; // "j", "Q" (shift is in the character), "?", "Enter"
}

/** How a key is shown in help: "C-c" → "Ctrl+C", any of 1 to 9 → "1-9". */
export function displayKey(key: string): string {
  if (/^[1-9]$/.test(key)) return "1-9";
  return key.startsWith("C-") ? `Ctrl+${key.slice(2).toUpperCase()}` : key;
}

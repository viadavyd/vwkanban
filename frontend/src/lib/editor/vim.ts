// The lazy editor chunk (plan §1.2, §4.1): every CodeMirror / vim import lives here and
// is reached only through load.ts's import(), on the first card open.

import { deleteCharBackward, history, insertNewline } from "@codemirror/commands";
import { EditorState, type Transaction, type TransactionSpec } from "@codemirror/state";
import { EditorView, drawSelection, keymap } from "@codemirror/view";
import { Vim, getCM, vim } from "@replit/codemirror-vim";
import { EX_COMMANDS, type ExCommand } from "../keys/keymap";
import { snapshotVim, type VimSnapshot } from "./bridge";
import {
  readClipboard,
  toClip,
  WAITING,
  WRITE_FAILED,
  writeClipboard,
  type Clip,
} from "./clipboard";

export type VimMode = "normal" | "insert" | "visual";

export interface EditorHooks {
  /** `:w`, `:wq`, `:x`, `:q`, `:e`, each also with `!` */
  onex(command: ExCommand["name"], bang: boolean): void;
  onmode(mode: VimMode): void;
  /** The text changed (the draft). */
  onchange(text: string): void;
  /** `Enter` in INSERT on a single-line field: save and leave. */
  onenter(): void;
  /** Something to tell the user about the clipboard; "" takes it back. */
  onnotice(text: string): void;
  /** A clipboard read is over: the keys typed meanwhile can go on. */
  onread(): void;
}

export interface Editor {
  snapshot(): VimSnapshot;
  text(): string;
  setText(text: string): void;
  focus(): void;
  /** Start in INSERT with the cursor at the end (`a` in card mode). */
  appendMode(): void;
  /** Replays a key typed while the editor was loading (not Esc / Ctrl+C). */
  feed(key: QueuedKey): void;
  /** `"+p` waits for the browser's clipboard: keys must wait too. */
  reading(): boolean;
  /** Gives up on that paste. */
  cancelRead(): void;
  destroy(): void;
}

/** What load-time key replay needs of a keydown. */
export interface QueuedKey {
  key: string;
  ctrlKey: boolean;
  shiftKey: boolean;
}

type CM = NonNullable<ReturnType<typeof getCM>>;
const owners = new WeakMap<object, EditorHooks>();
let exDefined = false;

interface ExParams {
  input?: string;
  argString?: string;
}

/** `:w!` arrives as {input: "w!", argString: "!"}. */
const bangOf = (p: ExParams) =>
  (p.argString ?? "").trimStart().startsWith("!") || /^\s*\w+!/.test(p.input ?? "");

// --- the system clipboard (`"+`, `"*`) ---------------------------------------------------
// vim.js has a `+` register, but it throws without https, ignores refusals, pastes whole
// lines by what it last held itself, and lets keys typed during the (async) read overtake
// the paste. So we take over the three places that use it.

/** The open editor (there is one at a time). */
let active: { cm: CM; hooks: EditorHooks; singleLine: boolean; read: object | null } | null = null;
let lastCopied: Clip | null = null;

const isSystem = (name: string | null | undefined) => name === "+" || name === "*";

/** Reads the clipboard into the `+` register, then runs `put`, unless the read was
 * cancelled or the editor is gone. */
async function fromClipboard(put: () => void): Promise<void> {
  const ed = active;
  if (!ed) return;
  const read = (ed.read = {});
  const mine = () => active === ed && ed.read === read;
  const slow = setTimeout(() => mine() && ed.hooks.onnotice(WAITING), 300);
  const got = await readClipboard();
  clearTimeout(slow);
  if (!mine()) return;
  ed.read = null;
  ed.hooks.onnotice("error" in got ? got.error : "");
  if ("text" in got) {
    const clip = toClip(got.text, lastCopied, ed.singleLine);
    const register = Vim.getRegisterController().getRegister("+");
    register.setText(clip.text, clip.linewise, clip.blockwise);
    ed.cm.operation(put);
  }
  ed.hooks.onread();
}

function copyOut(clip: Clip): void {
  lastCopied = clip;
  const ed = active;
  void writeClipboard(clip.text).then((ok) => {
    if (ed && active === ed) ed.hooks.onnotice(ok ? "" : WRITE_FAILED);
  });
}

type PasteArgs = { registerName?: string | null };
type Paste = (this: unknown, cm: CM, args: PasteArgs, vim: unknown) => void;

function defineClipboard(): void {
  const registers = Vim.getRegisterController();
  Vim.defineRegister("*", registers.getRegister("+"));

  const pushText = registers.pushText.bind(registers);
  registers.pushText = (name, operator, text, linewise, blockwise) => {
    if (!isSystem(name)) return pushText(name, operator, text, linewise, blockwise);
    const clip = {
      text: linewise && !text.endsWith("\n") ? `${text}\n` : text,
      linewise: !!linewise,
      blockwise: !!blockwise,
    };
    for (const r of [registers.getRegister("+"), registers.unnamedRegister]) {
      r.setText(clip.text, clip.linewise, clip.blockwise);
    }
    copyOut(clip);
  };

  // `"` (as in vim.js), always pressed before a `"+p`. It is also where we get hold of
  // vim.js's own `paste`, to wrap it: actions are called on the object that holds them.
  let wrapped = false;
  Vim.defineAction("setRegister", function (this: unknown, _cm, args, vim) {
    vim.inputState.registerName = args.selectedCharacter;
    if (wrapped) return;
    wrapped = true;
    const actions = this as { paste: Paste };
    const paste = actions.paste;
    actions.paste = function (cm, pasteArgs, vimState) {
      if (!isSystem(pasteArgs.registerName)) return paste.call(this, cm, pasteArgs, vimState);
      // By the name `*`, vim.js pastes what the register holds, without reading.
      void fromClipboard(() => paste.call(this, cm, { ...pasteArgs, registerName: "*" }, vimState));
    };
  });

  // Ctrl+R in INSERT
  Vim.defineAction("insertRegister", (cm, args) => {
    const name = args.selectedCharacter;
    const put = () => {
      const text = registers.getRegister(name).toString();
      if (text) cm.replaceSelection(text);
    };
    if (isSystem(name)) void fromClipboard(put);
    else put();
  });
}

function defineEx(): void {
  if (exDefined) return;
  exDefined = true;
  defineClipboard();
  for (const c of EX_COMMANDS) {
    // This overrides vim's built-in :w.
    Vim.defineEx(c.name, c.short, (cm: CM, params: ExParams) => {
      const run = () => owners.get(cm as object)?.onex(c.name, bangOf(params));
      // The others can close the editor: only once vim is done with this command (but
      // before the next key).
      if (c.name === "write" || c.name === "edit") run();
      else queueMicrotask(run);
    });
  }
}

/** Single-line fields: a bare line break (`o`, `O`) is dropped; pasted line breaks become
 * spaces, 1:1, so the selection stays valid. */
const singleLine = EditorState.transactionFilter.of((tr: Transaction) => {
  if (!tr.docChanged || tr.newDoc.lines === 1) return tr;
  const next = tr.newDoc.toString();
  if (next.replace(/\n[ \t]*/g, "") === tr.startState.doc.toString()) return [];
  const spec: TransactionSpec = {
    changes: { from: 0, to: tr.startState.doc.length, insert: next.replace(/\n/g, " ") },
    selection: tr.newSelection,
    effects: tr.effects,
    scrollIntoView: tr.scrollIntoView,
  };
  return spec;
});

const NAMED: Record<string, string> = {
  Escape: "<Esc>",
  Enter: "<CR>",
  Backspace: "<BS>",
  Tab: "<Tab>",
  Delete: "<Del>",
  ArrowLeft: "<Left>",
  ArrowRight: "<Right>",
  ArrowUp: "<Up>",
  ArrowDown: "<Down>",
  " ": "<Space>",
};

function vimKey(k: QueuedKey): string | null {
  if (k.ctrlKey) return k.key.length === 1 ? `<C-${k.key.toLowerCase()}>` : null;
  if (k.key.length === 1 && k.key !== " ") return k.key;
  return NAMED[k.key] ?? null;
}

export function createEditor(
  parent: HTMLElement,
  opts: { doc: string; singleLine: boolean; label: string },
  hooks: EditorHooks,
): Editor {
  defineEx();
  let cm!: CM;
  const view = new EditorView({
    parent,
    state: EditorState.create({
      doc: opts.doc,
      extensions: [
        vim(), // first, so its keymap wins (library docs)
        drawSelection(),
        history(), // vim's u / Ctrl+R use CodeMirror's history
        EditorView.lineWrapping, // a long title wraps, as it does in the card
        opts.singleLine ? singleLine : [],
        // vim passes Enter through in INSERT: on a single-line field it saves and leaves.
        keymap.of([
          {
            key: "Enter",
            run: (v) => {
              if (!snapshot().insertMode) return false;
              if (!opts.singleLine) return insertNewline(v);
              hooks.onenter();
              return true;
            },
          },
        ]),
        EditorView.updateListener.of((u) => {
          if (u.docChanged) hooks.onchange(u.state.doc.toString());
        }),
        EditorView.contentAttributes.of({ "aria-label": opts.label }),
      ],
    }),
  });
  cm = getCM(view)!;
  owners.set(cm as object, hooks);
  const self = { cm, hooks, singleLine: opts.singleLine, read: null as object | null };
  active = self;
  cm.on("vim-mode-change", (e: { mode: string }) => {
    hooks.onmode(
      e.mode === "insert" || e.mode === "replace"
        ? "insert"
        : e.mode === "visual"
          ? "visual"
          : "normal",
    );
  });

  function snapshot(): VimSnapshot {
    const exPrompt = !!view.dom.querySelector(".cm-vim-panel input");
    return snapshotVim((cm as unknown as { state: { vim?: object } }).state.vim, exPrompt);
  }

  return {
    snapshot,
    text: () => view.state.doc.toString(),
    setText(text) {
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } });
    },
    focus: () => view.focus(),
    appendMode() {
      // End of the document, then `a` (vim `A` only goes to the end of the line).
      view.dispatch({ selection: { anchor: Math.max(view.state.doc.length - 1, 0) } });
      Vim.handleKey(cm, view.state.doc.length ? "a" : "i", "user");
    },
    feed(k) {
      const s = snapshot();
      if (s.insertMode && !s.pending && !k.ctrlKey && k.key.length === 1) {
        view.dispatch(view.state.replaceSelection(k.key));
        return;
      }
      if (s.insertMode && k.key === "Enter") {
        if (opts.singleLine) hooks.onenter();
        else insertNewline(view);
        return;
      }
      if (s.insertMode && k.key === "Backspace") {
        deleteCharBackward(view);
        return;
      }
      const name = vimKey(k);
      if (name) Vim.handleKey(cm, name, "user");
    },
    reading: () => self.read !== null,
    cancelRead() {
      self.read = null;
      hooks.onnotice("");
    },
    destroy() {
      if (active === self) active = null;
      view.destroy();
    },
  };
}

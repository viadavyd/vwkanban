<script lang="ts">
  // FIELD mode (plan §4.2): one CodeMirror vim editor on one card row, mounted while the
  // row is being edited. It pushes the `field` mode with the Esc bridge: Esc / Ctrl+C
  // leave only from plain vim NORMAL; INSERT, VISUAL, a pending operator and the `:`
  // prompt keep them for vim. Keys typed while the chunk loads are replayed in order,
  // and so are keys typed while `"+p` waits for the browser's clipboard.
  import { onDestroy, onMount } from "svelte";
  import { tick } from "svelte";
  import { pushMode, redispatch } from "../keys/dispatch";
  import { keyName, lookup, type ExCommand } from "../keys/keymap";
  import { shouldLeaveField } from "./bridge";
  import { loadEditor } from "./load";
  import type { Editor, QueuedKey, VimMode } from "./vim";

  let {
    text,
    singleLine,
    label,
    start,
    onleave,
    onex,
    onmode,
    ondraft,
    onnotice,
  }: {
    /** The draft to start from. */
    text: string;
    singleLine: boolean;
    /** Accessible name of the editor ("Description"). */
    label: string;
    /** vim NORMAL, or INSERT at the end (`a`, new cards and children). */
    start: "normal" | "insert";
    /** Esc / Ctrl+C in NORMAL, or Enter in INSERT on a single-line field. */
    onleave: (text: string) => void;
    onex: (command: ExCommand["name"], bang: boolean, text: string) => void;
    onmode: (mode: VimMode) => void;
    ondraft: (text: string) => void;
    /** A message about the system clipboard; "" takes it back. */
    onnotice: (text: string) => void;
  } = $props();

  let host: HTMLElement;
  let editor = $state.raw<Editor | null>(null);
  let queued: QueuedKey[] = [];
  let left = false;
  let destroyed = false;

  /** Replaces the editor's text (`:e!`). */
  export function setText(next: string) {
    editor?.setText(next);
  }

  /** `:wq` and `:q`: the field gives its keys back; the owner has dealt with the text. */
  export function close() {
    left = true;
    popMode();
  }

  function leave() {
    if (left || !editor) return;
    left = true;
    popMode(); // at once: keys after this one belong to the card
    onleave(editor.text());
  }

  const isBack = (k: QueuedKey) => {
    const name = keyName({ ...k, metaKey: false, altKey: false });
    return !!name && lookup("field", name) === "back";
  };

  /** Keys typed while loading or while `"+p` reads the clipboard, through the same rules as live ones. */
  function replay(ed: Editor) {
    const keys = queued;
    queued = [];
    for (const [i, k] of keys.entries()) {
      if (ed.reading()) {
        queued = keys.slice(i); // the key before was a `"+p`: onread replays the rest
        return;
      }
      if (left) {
        // A replayed Esc left the field: the rest go to the levels below, once the card
        // has caught up.
        const rest = keys.slice(i);
        void tick().then(() => redispatch(rest));
        return;
      }
      if (isBack(k)) {
        if (shouldLeaveField(ed.snapshot())) leave();
        else ed.feed({ key: "Escape", ctrlKey: false, shiftKey: false });
        continue;
      }
      ed.feed(k);
    }
  }

  const popMode = pushMode("field", () => leave(), {
    field: {
      state: () => {
        if (!editor || editor.reading()) return "loading";
        return shouldLeaveField(editor.snapshot()) ? "leave" : "stay";
      },
      queue: (e) => {
        const k = { key: e.key, ctrlKey: e.ctrlKey, shiftKey: e.shiftKey };
        if (editor && isBack(k)) {
          editor.cancelRead(); // one level: the paste is off, the field stays
          replay(editor);
        } else queued.push(k);
      },
    },
  });

  onMount(async () => {
    const { createEditor } = await loadEditor();
    if (destroyed) return;
    const ed = createEditor(
      host,
      { doc: text, singleLine, label },
      {
        onex: (command, bang) => onex(command, bang, ed.text()),
        onmode,
        onchange: ondraft,
        onnotice,
        onread: () => replay(ed),
        onenter: () => {
          ed.feed({ key: "Escape", ctrlKey: false, shiftKey: false }); // back to NORMAL first
          leave();
        },
      },
    );
    editor = ed;
    ed.focus();
    if (start === "insert") ed.appendMode();
    onmode(start === "insert" ? "insert" : "normal");
    replay(ed);
  });

  onDestroy(() => {
    destroyed = true;
    popMode();
    editor?.destroy();
    editor = null;
    (document.activeElement as HTMLElement | null)?.blur?.();
  });
</script>

<div class="field" class:single={singleLine} data-testid="vim-field" data-ready={!!editor}>
  {#if !editor}<div class="loading">{text}</div>{/if}
  <div bind:this={host}></div>
</div>

<style>
  /* The text stays exactly where the row showed it: the frame is an outline (it takes no
     room), and the font, the line height and the wrapping are the row's own. */
  .field {
    outline: 2px solid var(--border);
    outline-offset: 2px;
    min-height: 1.1em;
  }
  .field:not(.single) {
    min-height: 3em; /* as the description in CardView */
  }
  .loading {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  .field :global(.cm-editor) {
    outline: none;
  }
  .field :global(.cm-editor .cm-scroller) {
    font-family: inherit;
    line-height: inherit;
  }
  .field :global(.cm-editor .cm-content),
  .field :global(.cm-editor .cm-line) {
    padding: 0;
  }
  /* CodeMirror's own colours are for a light page only. */
  .field :global(.cm-editor .cm-cursor) {
    border-left-color: var(--text);
  }
  .field :global(.cm-editor .cm-scroller .cm-selectionLayer .cm-selectionBackground),
  .field :global(.cm-editor.cm-focused .cm-scroller .cm-selectionLayer .cm-selectionBackground) {
    background: var(--selection);
  }
  .field :global(.cm-editor.cm-focused .cm-fat-cursor) {
    background: var(--vim-cursor);
  }
  .field :global(.cm-editor:not(.cm-focused) .cm-fat-cursor) {
    outline-color: var(--vim-cursor);
  }
  .field :global(.cm-editor .cm-panels) {
    background: var(--highlight);
    color: var(--text);
  }
  .field :global(.cm-editor .cm-panels input) {
    color: inherit;
  }
</style>

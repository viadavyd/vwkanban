// One capture-phase keydown listener on window (plan §4.2). It looks up (top mode, key)
// in KEYMAP and calls the handler of whoever pushed that mode. Only bound keys are
// prevented, so typing and browser shortcuts work everywhere else.
//
// FIELD mode (a CodeMirror vim editor) is the exception: the listener sees each key before
// CodeMirror does and binds only the way back. Esc / Ctrl+C leave the field only when the
// field says so (plain vim NORMAL, nothing pending, no `:` prompt); otherwise the key goes
// on to vim, which returns to NORMAL. One level per press. While the editor chunk is
// still loading, every key is captured and handed to the field to replay once it is up,
// so keys typed right after `a` are not lost.

import { INPUT_MODES, keyName, lookup, type Action, type Mode } from "./keymap";

/** `key` is the name of the key that was pressed (a count needs to know which digit). */
type Handler = (action: Action, key: string) => void;

/** What a `field` layer tells the dispatcher. */
export interface FieldBridge {
  /** "loading" until the editor is mounted; then whether a back key leaves the field. */
  state(): "loading" | "leave" | "stay";
  /** While loading: a key to replay, in order, once the editor is up. */
  queue(e: KeyboardEvent): void;
}

interface Layer {
  mode: Mode;
  handler: Handler;
  field?: FieldBridge;
  cancel?: () => void;
}

const stack: Layer[] = [];

/** Pushes a mode on top; returns a function that removes it (wherever it is). A `field`
 * mode passes its bridge. With `cancel` (a pending count or `g`), a key the mode doesn't
 * bind calls it and then goes to the mode below. */
export function pushMode(
  mode: Mode,
  handler: Handler,
  opts: { field?: FieldBridge; cancel?: () => void } = {},
): () => void {
  const layer: Layer = { mode, handler, ...opts };
  stack.push(layer);
  return () => {
    const i = stack.indexOf(layer);
    if (i >= 0) stack.splice(i, 1);
  };
}

export function topMode(): Mode | undefined {
  return stack.at(-1)?.mode;
}

function isEditable(t: EventTarget | null): boolean {
  if (!(t instanceof HTMLElement)) return false;
  return t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement || t.isContentEditable;
}

function hasSelection(t: EventTarget | null): boolean {
  if (t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement) {
    return t.selectionStart !== t.selectionEnd;
  }
  return !(window.getSelection()?.isCollapsed ?? true);
}

const MODIFIERS = new Set(["Shift", "Control", "Alt", "Meta", "CapsLock"]);

function stop(e: KeyboardEvent): void {
  e.preventDefault();
  e.stopPropagation();
}

function fieldKey(layer: Layer, field: FieldBridge, e: KeyboardEvent): void {
  const state = field.state();
  if (state === "loading") {
    if (MODIFIERS.has(e.key) || e.metaKey || e.altKey) return;
    stop(e);
    field.queue(e);
    return;
  }
  const key = keyName(e);
  if (!key || lookup(layer.mode, key) !== "back" || state !== "leave") return; // vim's
  stop(e);
  layer.handler("back", key);
}

export function onKeydown(e: KeyboardEvent): void {
  if (e.isComposing) return;
  const layer = stack.at(-1);
  if (!layer) return;
  if (layer.field) return fieldKey(layer, layer.field, e);
  if (isEditable(e.target) && !INPUT_MODES.has(layer.mode)) return;
  const key = keyName(e);
  if (!key) return;
  if (key === "C-c" && hasSelection(e.target)) return; // let the browser copy
  // A copy: a handler may pop its own layer.
  for (const l of [...stack].reverse()) {
    const action = lookup(l.mode, key);
    if (action) {
      stop(e);
      return l.handler(action, key);
    }
    if (!l.cancel || MODIFIERS.has(key)) return; // Shift alone: G is on its way
    l.cancel();
  }
}

/** A key typed while a field was loading, to dispatch again. */
export interface KeyPress {
  key: string;
  ctrlKey: boolean;
  shiftKey: boolean;
}

/** Dispatches keys again, as if typed now: the keys a loading field queued but didn't
 * use because a replayed Esc left it (they belong to the levels below). */
export function redispatch(keys: readonly KeyPress[]): void {
  for (const k of keys) {
    const e = {
      ...k,
      metaKey: false,
      altKey: false,
      isComposing: false,
      target: null,
      preventDefault() {},
      stopPropagation() {},
    };
    onKeydown(e as unknown as KeyboardEvent);
  }
}

/** Installs the listener; returns the uninstall function. */
export function installKeys(): () => void {
  window.addEventListener("keydown", onKeydown, { capture: true });
  return () => window.removeEventListener("keydown", onKeydown, { capture: true });
}

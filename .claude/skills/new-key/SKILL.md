---
name: new-key
description: Add or change a key binding, an action, a mode or an overlay in the VWKanban frontend, keeping keymap.ts the single source of keys, the help overlay complete and Esc one level. Use when the user types /new-key, or when any task adds a keyboard shortcut, a vim-style command, a new screen mode or an overlay.
---

# /new-key <key> <what>

All keys live in `frontend/src/lib/keys/keymap.ts` (design §4.2 modes, §4.3 keymap).
One capture-phase listener in `lib/keys/dispatch.ts` routes a key to the top mode's
handler. **Never add a `keydown` listener anywhere else.**

## 1. Choose the key
- Read design §4.3 and the mode's block in `KEYMAP`. The key must be free in that mode
  (the test rejects a duplicate `(mode, key)`). Prefer the vim meaning of the key.
- Key names are what `keyName()` produces: `"j"`, `"G"`, `"?"`, `"Enter"`, `"Esc"`,
  `"Space"`, `"C-r"` (Ctrl+R).
- A new multi-key sequence (`gg`, counts like `3j`) is a dispatcher change, not just a
  binding: the board has the prefixes `s` and `g` and counts, each a pushed mode (see
  `PREFIX`) with no timeout. Ask the user before adding another prefix.
- If the key choice is not obvious from vim, ask the user.

## 2. Bind it — `keymap.ts`
1. Add the action name to the `Action` union (reuse an existing action when the meaning
   is the same in another mode, e.g. `"undo"`).
2. Add `{ mode, keys: [...], action, help: "lower-case what it does" }` in that mode's
   block of `KEYMAP`. The help text is what users see under `?`.
3. **New mode or overlay:** add it to `Mode`, `MODE_LABEL`, an Esc/`C-c` → `"back"`
   binding, and to `HELP_SECTIONS` for every screen that can open it. Push it with
   `pushMode(mode, handler)` during component init (not in `$effect`), and call the
   returned function to pop it on close.
4. **Ex command** (`:something` in a field): add it to `EX_COMMANDS`.

## 3. Handle it
- A board or card action that changes the board goes into `CHANGES` in `lib/keys/access.ts`,
  so viewers are refused it; any other goes into the reading list of `access.test.ts`.
- Add a `case "<action>":` to the mode's handler: `routes/Board.svelte::onkey` (board),
  `components/CardView.svelte` (card), `routes/Dashboard.svelte` (dashboard), or the
  overlay's component.
- If it changes the board, it sends an op through the store (`store.submit(...)`), so
  undo works. A new kind of change needs the `new-op` skill.
- Text the user typed that can't be saved goes to the register (never lose text).

## 4. Tests
- `frontend/tests/keymap.test.ts` runs by itself: uniqueness, help coverage, Esc from
  every mode. Add an assertion for the new binding next to the similar ones.
- Logic in `lib/keys/*.ts` (e.g. `board.ts` movement) gets a vitest in `frontend/tests/`.
- A visible key gets an e2e step in the matching `frontend/e2e/app/*.spec.ts`; wait with
  `settled(page)` after any key that sends an op, never `waitForTimeout`.

## 5. Verify and document
- `scripts/check.sh frontend`, then `scripts/e2e.sh <spec>`.
- Update the key summary in design §4.3 (and §4.2 for a mode). The help overlay updates
  itself from `KEYMAP`.

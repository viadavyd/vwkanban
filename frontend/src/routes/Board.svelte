<script module lang="ts">
  import type { Register } from "../lib/sync/register";

  // One unnamed register per tab (plan §4.3). A copy outlives the board it came from (it
  // pastes as new cards anywhere); a move mark is cleared when you leave the board.
  let register = $state<Register>(null);
  // Whose it is: another user who logs in to this tab starts with an empty one.
  let registerOwner = "";
</script>

<script lang="ts">
  // Board view per .local/drawing/board.png and plan §4.4: columns of card tiles,
  // keyboard-first (keys in keymap.ts, board mode and its `s` prefix, column mode).
  import CardView, { type NewCard } from "../components/CardView.svelte";
  import Column from "../components/Column.svelte";
  import Confirm from "../components/Confirm.svelte";
  import HelpOverlay from "../components/HelpOverlay.svelte";
  import HistoryOverlay from "../components/HistoryOverlay.svelte";
  import MembersOverlay from "../components/MembersOverlay.svelte";
  import Prompt from "../components/Prompt.svelte";
  import SearchBar from "../components/SearchBar.svelte";
  import TopBar from "../components/TopBar.svelte";
  import type { User } from "../lib/api/auth";
  import {
    CSV_MAX_BYTES,
    exportUrl,
    getBoard,
    importCsv,
    type BoardDetail,
    type HistoryEntry,
    type ImportResult,
    type Role,
    type Status,
  } from "../lib/api/boards";
  import { ApiError } from "../lib/api/client";
  import { loadEditor } from "../lib/editor/load";
  import { historyTarget } from "../lib/history";
  import { uuid7 } from "../lib/ids";
  import { COLOR_NAMES, nextColor } from "../lib/colors";
  import { refuses, roleNews, VIEW_ONLY } from "../lib/keys/access";
  import {
    addDigit,
    clampRow,
    COLUMN_NAME_MAX,
    columnMove,
    columnNameError,
    jumpRow,
    moveCursor,
    rowAfterDelete,
  } from "../lib/keys/board";
  import { pushMode } from "../lib/keys/dispatch";
  import type { Action } from "../lib/keys/keymap";
  import { findMatches, searchLabel, stepMatch } from "../lib/keys/search";
  import { guardLeave, keptNotice, unsavedQuestion, type MayLeave } from "../lib/leave";
  import {
    cardById,
    createStatus,
    deleteCard,
    deleteStatus,
    moveCard,
    moveStatus,
    setDone,
    updateStatus,
    type BoardEvent,
    type BoardView,
    type Op,
  } from "../lib/sync/ops";
  import { BEAT_MS, browserStorage, OpQueue } from "../lib/sync/queue";
  import {
    gather,
    pasteOp,
    rescue,
    rescuedHint,
    snapshot,
    type Snapshot,
  } from "../lib/sync/register";
  import {
    BoardSocket,
    boardSocketUrl,
    type PresenceUser,
    type SyncStatus,
  } from "../lib/sync/socket";
  import { BoardStore, CLIENT_ID, type Refused } from "../lib/sync/store";
  import { type Cursor, cursorsByCard } from "../lib/sync/cursors";

  let {
    id,
    user,
    onback,
    onloggedout,
  }: {
    id: string;
    user: User;
    /** Back to the dashboard; `why` is shown there when the board closed on its own. */
    onback: (why?: string) => void;
    onloggedout: () => void;
  } = $props();

  type Overlay =
    | { kind: "help" }
    | { kind: "members" }
    | { kind: "history" }
    | { kind: "search"; draft: string }
    | { kind: "columnCreate" }
    | { kind: "columnRename"; status: Status }
    | { kind: "columnDelete"; status: Status }
    | { kind: "import"; file: File; preview: ImportResult }
    | { kind: "leave" };

  // svelte-ignore state_referenced_locally (a board is mounted for one user)
  if (registerOwner !== user.id) {
    registerOwner = user.id;
    register = null;
  }

  /** How long leaving waits for changes on their way, before they are left to the queue. */
  const LEAVE_WAIT_MS = 500;

  let title = $state("…");
  let store = $state.raw<BoardStore | null>(null);
  let socket: BoardSocket | null = null;
  let syncStatus = $state<SyncStatus>("connecting");
  let unsaved = $state(0);
  // The unsaved changes are in the browser's storage: leaving doesn't lose them.
  let stored = $state(true);
  // Leaving, once the changes on their way are answered or LEAVE_WAIT_MS is over.
  let leaving = $state(false);
  let unmounted = false;
  let presence = $state<PresenceUser[]>([]);
  // Ours on this board; the server tells us when the owner changes it.
  let role = $state<Role>("editor");
  const viewOnly = $derived(role === "viewer");
  const others = $derived(presence.filter((u) => u.user_id !== user.id));
  // Shared cursors: the cards the others have selected.
  let cursors = $state.raw<Cursor[]>([]);
  const cursorsOn = $derived(cursorsByCard(cursors, user.id));
  // Raw: the view is rebuilt as a whole; unchanged cards keep their identity.
  let view = $state.raw<BoardView | null>(null);
  let overlay = $state<Overlay | null>(null);
  // `s` was pressed: the next key is a column command (column mode).
  let prefix = $state(false);
  // A pending count (0 = none), and `g` pressed, maybe after a count (count and go mode).
  let count = $state(0);
  let go = $state(false);
  const counting = $derived(count > 0);
  // The card open in card mode (i, or a/A for a new one), and who deleted it meanwhile.
  let opened = $state<{ id: string; newCard: NewCard | null; row: number } | null>(null);
  let openDeletedBy = $state<string | null>(null);
  let cardView = $state<CardView>();
  // What had the focus (a vim field) when "leave?" was asked: it gets it back on "no".
  let focusBack: HTMLElement | null = null;
  // The top bar's mode: BOARD, CARD, or vim's NORMAL / INSERT / VISUAL in a field.
  let modeLabel = $state("board");
  let message = $state("");
  // The message is news, not an error (e.g. "imported 12 cards").
  let messageOk = $state(false);
  // `I`: the hidden file picker, and an upload on its way (one at a time).
  let fileInput = $state<HTMLInputElement>();
  let importing = $state(false);

  // Selection: a column and a card in it (by id, so it survives inserts above it).
  // `want` is the row h/l try to keep.
  let selCol = $state(0);
  let selId = $state<string | null>(null);
  let want = $state(0);

  const statuses = $derived(view?.statuses ?? []);
  const current = $derived<Status | undefined>(statuses[selCol]);
  const colCards = $derived(view && current ? (view.columns.get(current.id) ?? []) : []);
  // The selected row; if the card went away (e.g. a resync), fall back to the kept row.
  const selRow = $derived.by(() => {
    const i = selId ? colCards.findIndex((c) => c.id === selId) : -1;
    return i >= 0 ? i : clampRow(want, colCards.length);
  });
  const selectedId = $derived(selRow >= 0 ? (colCards[selRow]?.id ?? null) : null);
  // The search (`/`), kept while the board is open. While the line is open its text is
  // searched, so closing it restores the previous one. The matches change only with the
  // query or the view, not with the selection.
  let search = $state("");
  const query = $derived(overlay?.kind === "search" ? overlay.draft.trim() : search);
  const matches = $derived(
    view && query
      ? findMatches(
          query,
          view.statuses.map((s) => view?.columns.get(s.id) ?? []),
          view.kids,
        )
      : [],
  );
  const matchIds = $derived(new Set(matches.map((m) => m.id)));
  const marked = $derived(register?.kind === "move" ? register : null);
  // Top bar: what's pending in board mode (plan §4.4).
  // The number comes from the view: a card marked before its create is acked gets it then.
  const markedNumber = $derived.by(() => {
    if (!marked || !view) return 0;
    for (const col of view.columns.values()) {
      const c = col.find((x) => x.id === marked.id);
      if (c) return c.number;
    }
    return 0;
  });
  const pending = $derived.by(() => {
    if (prefix) return "s…";
    if (counting || go) return `${count || ""}${go ? "g" : ""}…`;
    if (marked) return `x: #${markedNumber || "…"}`;
    return query ? searchLabel(query, matches, selectedId) : "";
  });

  function fail(e: unknown) {
    if (e instanceof ApiError && e.status === 401) onloggedout();
    else if (e instanceof ApiError && (e.status === 404 || e.status === 422)) {
      onback("that board doesn't exist or isn't shared with you");
    } else message = e instanceof ApiError ? e.message : "Something went wrong";
  }

  async function load(boardId: string) {
    let detail: BoardDetail;
    try {
      detail = await getBoard(boardId);
    } catch (e) {
      if (!unmounted) fail(e);
      return;
    }
    if (unmounted) return; // a store made now would never be closed
    title = detail.board.title;
    role = detail.members.find((m) => m.user_id === user.id)?.role ?? "editor";
    store = new BoardStore(boardId, detail, {
      onchange: (v) => {
        view = v;
        showUnsaved();
      },
      onmessage: complain,
      onloggedout,
      ongone: (why) => onback(why),
      onstatus: (s) => (syncStatus = s),
      onpresence: (users) => (presence = users),
      oncursors: (c) => (cursors = c),
      onrole: roleChanged,
      onremote: remoteChange,
      onreject: rejected,
      onrestored: (n) => note(`sending ${n} saved change${n === 1 ? "" : "s"}`),
      queue: new OpQueue(browserStorage(), user.id, boardId, uuid7()),
      load: () => getBoard(boardId),
      connect: (hooks) => (socket = new BoardSocket(boardSocketUrl(boardId, location), hooks)),
    });
    view = store.view;
    showUnsaved();
  }

  function showUnsaved() {
    unsaved = store?.pendingCount ?? 0;
    stored = store?.stored ?? true;
  }

  /** A teammate's change touched what we hold: clear a mark on a card they deleted, and
   * say so when they moved the selected card (plan §3.5, §9). */
  function remoteChange(ev: BoardEvent) {
    const who = ev.actor.username;
    if (ev.kind === "board.import") {
      note(`${who} imported ${cardCount(ev.data.created ?? 0)}`);
      return;
    }
    if (opened && ev.data.deleted_ids?.includes(opened.id)) openDeletedBy = who;
    if (marked && ev.data.deleted_ids?.includes(marked.id)) {
      message = `#${markedNumber} was deleted by ${who}`;
      register = null;
    } else if (ev.kind === "card.move" && ev.data.card?.id === selectedId) {
      message = `#${ev.data.card.number} was moved by ${who}`;
      selectCard(ev.data.card.id);
    }
  }

  /** Our role, from the server. A viewer keeps no half-done change open, except a typed
   * column name (its prompt refuses it). */
  function roleChanged(now: Role) {
    const news = roleNews(role, now);
    role = now;
    if (!news) return;
    note(news);
    if (now !== "viewer") return;
    prefix = false;
    if (marked) register = null;
    if (overlay?.kind === "columnDelete" || overlay?.kind === "import") overlay = null;
  }

  /** The server refused a change. Its text goes to the register, unless an open card or the
   * card view that sent it takes care of it. */
  function rejected(op: Op, code: string, why: string, refused: Refused) {
    // Don't leave before they see why it failed.
    leaving = false;
    if (overlay?.kind === "leave") stay();
    if (code === "gone" && marked && "id" in op.data && op.data.id === marked.id) register = null;
    if (!refused.restored && !(op.kind === "card.create" && op.data.status_id)) return;
    register = rescue(refused.restored || register?.kind !== "copy" ? register : null, op, refused);
    const hint = rescuedHint(register);
    if (hint) complain(`${why}; ${hint}`);
  }

  function cardsOf(col: number) {
    return view?.columns.get(statuses[col]?.id) ?? [];
  }

  function select(col: number, row: number) {
    selCol = col;
    const cards = cardsOf(col);
    selId = row >= 0 ? (cards[row]?.id ?? null) : null;
  }

  function move(dir: "left" | "down" | "up" | "right", times: number) {
    if (!view) return;
    const lengths = statuses.map((_, i) => cardsOf(i).length);
    const next = moveCursor(lengths, { col: selCol, row: selRow }, dir, want, times);
    if (dir === "up" || dir === "down") want = Math.max(next.row, 0);
    select(next.col, next.row);
  }

  function jump(end: "first" | "last", n: number) {
    const row = jumpRow(colCards.length, end, n);
    want = Math.max(row, 0);
    select(selCol, row);
  }

  /** Selects a card wherever it is; false if it isn't on the board. */
  function selectCard(cardId: string): boolean {
    if (!view) return false;
    const col = statuses.findIndex((_, i) => cardsOf(i).some((c) => c.id === cardId));
    if (col < 0) return false;
    selCol = col;
    selId = cardId;
    want = cardsOf(col).findIndex((c) => c.id === cardId);
    return true;
  }

  /** `n` / `N`, and `Enter` in the search line. */
  function jumpToMatch(dir: "next" | "previous", times = 1) {
    if (!search) {
      message = "nothing to find: / searches";
      return;
    }
    const to = stepMatch(matches, { col: selCol, row: selRow }, dir, times);
    if (to) selectCard(to.id);
    else message = `no match: ${search}`;
  }

  function submitSearch() {
    search = query;
    overlay = null;
    if (search) jumpToMatch("next");
  }

  function selectColumn(statusId: string) {
    const i = statuses.findIndex((s) => s.id === statusId);
    if (i >= 0) selCol = i;
  }

  /** Card mode on the selected card (`i`, double-click). The editor chunk starts loading
   * now: the first card open is what fetches it (plan §7). */
  function openCard(cardId: string | null = selectedId) {
    if (!cardId || !store) return;
    void loadEditor();
    openDeletedBy = null;
    opened = { id: cardId, newCard: null, row: selRow };
  }

  /** `Enter` in the activity history: closes it and opens the changed card. Returns why
   * it can't, and then the list stays open. */
  function openFromHistory(entry: HistoryEntry): string | void {
    const target = historyTarget(entry, (cardId) => (view ? cardById(view, cardId) : undefined));
    if ("message" in target) return target.message;
    overlay = null;
    selectCard(target.id);
    openCard(target.id);
  }

  /** `a` / `A`: a new card below / above the selection, opened in card mode with its
   * title in INSERT. It is created when the title is first saved (plan §4.2). */
  function openNew(above: boolean) {
    if (!current || !store) return;
    void loadEditor();
    const newCard: NewCard = { status_id: current.id };
    let row = 0;
    if (selectedId && above) [newCard.before_id, row] = [selectedId, selRow];
    else if (selectedId) [newCard.after_id, row] = [selectedId, selRow + 1];
    openDeletedBy = null;
    opened = { id: uuid7(), newCard, row };
  }

  function created(cardId: string) {
    if (!opened) return;
    want = opened.row;
    if (!selectCard(cardId)) selId = cardId;
  }

  function closeCard() {
    const id = opened?.id;
    opened = null;
    modeLabel = "board";
    if (id) selectCard(id);
  }

  /** What leaving now would lose: changes the browser couldn't store, or a draft. */
  const lossQuestion = () => unsavedQuestion(stored ? 0 : unsaved, cardView?.hasUnsaved() ?? false);
  const leaveNotice = () => (unsaved ? keptNotice(unsaved) : "");

  /** May the board close now? If it would lose something, asks; the board then closes on
   * `y`, or by itself once everything is saved. Changes on their way on a live connection
   * get a moment to be answered; what isn't stays in the offline queue. */
  function mayClose(): MayLeave {
    if (lossQuestion()) {
      if (overlay?.kind !== "leave") {
        // The focus must leave a vim field, or `y` / `n` would be typed into it.
        focusBack = document.activeElement as HTMLElement | null;
        focusBack?.blur?.();
        overlay = { kind: "leave" };
      }
      return false;
    }
    if (!unsaved) return true;
    if (syncStatus !== "live") return leaveNotice();
    leaving = true;
    return false;
  }

  function stay() {
    overlay = null;
    focusBack?.focus?.();
    focusBack = null;
  }

  function keep(snap: Snapshot, why: string) {
    register = gather(register, snap);
    const n = register?.kind === "rescued" ? register.cards.length : 1;
    complain(n > 1 ? `${why}; ${n} cards in all` : why);
  }

  function toggle(cardId: string) {
    const card = cardsOf(selCol).find((c) => c.id === cardId);
    if (card && store) store.submit(setDone(store.seq, card.id, !card.is_done));
  }

  function copySelected(): boolean {
    const card = colCards[selRow];
    if (!card || !store) return false;
    register = { kind: "copy", snapshot: snapshot(card, store.childrenOf(card.id)) };
    return true;
  }

  function remove() {
    if (!selectedId || !store) return;
    copySelected(); // d = delete and copy (notes.md): `p` pastes it back as a copy
    const row = rowAfterDelete(selRow, colCards.length);
    store.submit(deleteCard(store.seq, selectedId));
    want = Math.max(row, 0);
    select(selCol, row);
  }

  function mark() {
    const card = colCards[selRow];
    if (card) register = { kind: "move", id: card.id };
  }

  function paste(above: boolean) {
    if (!store || !current) return;
    const at = !selectedId ? {} : above ? { before_id: selectedId } : { after_id: selectedId };
    if (!register) {
      message = "nothing to paste: y copies, x marks a card to move";
    } else if (register.kind === "copy") {
      const op = pasteOp(store.seq, register.snapshot, current.id, at);
      store.submit(op);
      selectCard(op.data.id);
    } else if (register.kind === "rescued") {
      const ops = register.cards.map((c) => pasteOp(store!.seq, c.snapshot, current.id, at));
      register = { ...register, pasted: true };
      // Next to one card, each lands closer to it than the last: paste below it backwards.
      for (const op of !selectedId || above ? ops : [...ops].reverse()) store.submit(op);
      selectCard(ops[0].data.id);
    } else {
      const { id: cardId } = register;
      register = null; // the move register is consumed
      if (cardId === selectedId) return; // pasted onto itself: nothing moves
      store.submit(moveCard(store.seq, cardId, current.id, at));
      selectCard(cardId);
    }
  }

  function undo(what: "undo" | "redo") {
    const op = store?.[what]();
    if (!op) {
      message = `nothing to ${what}`;
      return;
    }
    if (op.kind.startsWith("card.")) selectCard(op.data.id);
    else selectColumn(op.data.id);
  }

  function moveColumn(dir: "left" | "right") {
    if (!store || !current) return;
    const to = columnMove(
      statuses.map((s) => s.id),
      selCol,
      dir,
    );
    if (!to) return;
    const { to: col, ...at } = to;
    store.submit(moveStatus(store.seq, current.id, at));
    selCol = col; // the selected card moves with its column
  }

  async function createColumn(name: string): Promise<string | void> {
    if (viewOnly) return VIEW_ONLY;
    const err = columnNameError(name, statuses);
    if (err) return err;
    if (!store) return;
    const color = COLOR_NAMES[statuses.length % COLOR_NAMES.length];
    const op = createStatus(store.seq, name.trim(), color, current ? { after_id: current.id } : {});
    overlay = null;
    store.submit(op);
    selectColumn(op.data.id);
    selId = null;
  }

  async function renameColumn(status: Status, name: string): Promise<string | void> {
    if (viewOnly) return VIEW_ONLY;
    const err = columnNameError(name, statuses, status.id);
    if (err) return err;
    overlay = null;
    if (store && name.trim() !== status.name)
      store.submit(updateStatus(store.seq, status.id, { name: name.trim() }));
  }

  function columnCommand(action: Action) {
    prefix = false;
    if (!store) return;
    if (action === "create") {
      overlay = { kind: "columnCreate" };
      return;
    }
    if (!current) return;
    switch (action) {
      case "rename":
        overlay = { kind: "columnRename", status: current };
        return;
      case "cycleColor":
        store.submit(updateStatus(store.seq, current.id, { color: nextColor(current.color) }));
        return;
      case "delete":
        if (colCards.length) message = `column "${current.name}" is not empty`;
        else overlay = { kind: "columnDelete", status: current };
        return;
    }
  }

  function confirmDeleteColumn(status: Status) {
    overlay = null;
    if (!store) return;
    store.submit(deleteStatus(store.seq, status.id));
    selCol = Math.max(0, Math.min(selCol, statuses.length - 1));
  }

  function complain(text: string) {
    message = text;
    messageOk = false;
  }

  function note(text: string) {
    message = text;
    messageOk = true;
  }

  const cardCount = (n: number) => `${n} card${n === 1 ? "" : "s"}`;

  // --- CSV (plan §3.6, §4.3) ---------------------------------------------------------

  /** `E`: the browser downloads the export (the server names the file). */
  function exportCsv() {
    const a = document.createElement("a");
    a.href = exportUrl(id);
    a.download = "";
    a.click();
  }

  /** `I`: opens the file picker from the keydown (a user gesture, so browsers allow it). */
  function pickCsv() {
    if (!store || !fileInput || importing) return;
    fileInput.value = "";
    fileInput.click();
  }

  /** A file was picked: a dry run shows what the import adds, then `y` imports. */
  async function picked() {
    const file = fileInput?.files?.[0];
    if (!file || !store) return;
    if (file.size > CSV_MAX_BYTES) {
      message = "file is larger than 5 MB";
      return;
    }
    importing = true;
    try {
      const preview = await importCsv(id, file, CLIENT_ID, true);
      if (!preview.created) note("the file has no cards to import");
      else if (opened || overlay) message = "import cancelled: close the open view first";
      else overlay = { kind: "import", file, preview };
    } catch (e) {
      importFailed(e);
    } finally {
      importing = false;
    }
  }

  function previewText(p: ImportResult) {
    const numbers = p.numbers === "kept" ? "keeping their numbers" : "with new numbers";
    return `Import ${cardCount(p.created)} into "${title}", ${numbers}?`;
  }

  function previewDetails(p: ImportResult) {
    const lines = [];
    if (p.statuses_created.length) lines.push(`new columns: ${p.statuses_created.join(", ")}`);
    return [...lines, ...p.warnings];
  }

  async function confirmImport(file: File) {
    overlay = null;
    importing = true;
    try {
      const r = await importCsv(id, file, CLIENT_ID, false);
      note(`imported ${cardCount(r.created)}`);
      // The board.import event makes the store reload the board (plan §3.2).
    } catch (e) {
      importFailed(e);
    } finally {
      importing = false;
    }
  }

  function importFailed(e: unknown) {
    if (e instanceof ApiError && e.status === 401) onloggedout();
    else if (e instanceof ApiError && e.status === 404) {
      onback("that board doesn't exist or isn't shared with you");
    } else message = e instanceof ApiError ? e.message : "Something went wrong";
  }

  function dropPending() {
    count = 0;
    go = false;
  }

  function onkey(action: Action, key: string) {
    if (leaving) return;
    message = "";
    messageOk = false;
    if (action === "count") {
      count = addDigit(count, key);
      return;
    }
    if (action === "goPrefix") {
      go = true; // a count before it stays: 5gg
      return;
    }
    const n = count;
    const wasPending = counting || go;
    dropPending();
    if (refuses(viewOnly, "board", action)) {
      message = VIEW_ONLY;
      return;
    }
    switch (action) {
      case "left":
      case "down":
      case "up":
      case "right":
        return move(action, n || 1);
      case "first":
      case "last":
        return jump(action, n);
      case "search":
        overlay = { kind: "search", draft: "" };
        return;
      case "nextMatch":
        return jumpToMatch("next", n || 1);
      case "previousMatch":
        return jumpToMatch("previous", n || 1);
      case "open":
        return openCard();
      case "create":
        return openNew(false);
      case "createAbove":
        return openNew(true);
      case "toggleDone":
        if (selectedId) toggle(selectedId);
        return;
      case "delete":
        return remove();
      case "copy":
        copySelected();
        return;
      case "mark":
        return mark();
      case "paste":
        return paste(false);
      case "pasteAbove":
        return paste(true);
      case "undo":
      case "redo":
        return undo(action);
      case "columnPrefix":
        prefix = true;
        return;
      case "columnLeft":
      case "columnRight":
        return moveColumn(action === "columnLeft" ? "left" : "right");
      case "back":
        // One level: clear what's pending first (plan §4.2), else to the dashboard.
        if (wasPending) return;
        if (marked) register = null;
        else if (search) search = "";
        else {
          const may = mayClose();
          if (may !== false) onback(may === true ? "" : may);
        }
        return;
      case "help":
        overlay = { kind: "help" };
        return;
      case "members":
        overlay = { kind: "members" };
        return;
      case "history":
        overlay = { kind: "history" };
        return;
      case "exportCsv":
        return exportCsv();
      case "importCsv":
        return pickCsv();
    }
  }

  $effect(() => {
    load(id);
    return () => {
      unmounted = true;
      store?.close();
      if (register?.kind === "move") register = null;
    };
  });

  $effect(() => pushMode("board", onkey));

  $effect(() => guardLeave(mayClose));

  // Asked whether to leave: leave once nothing would be lost.
  $effect(() => {
    if (overlay?.kind === "leave" && !lossQuestion()) onback(leaveNotice());
  });

  // Leaving: go once the changes on their way are answered, or the wait is over.
  $effect(() => {
    if (leaving && (!unsaved || syncStatus !== "live")) leaveNow();
  });
  $effect(() => {
    if (!leaving) return;
    const timer = setTimeout(leaveNow, LEAVE_WAIT_MS);
    return () => clearTimeout(timer);
  });

  function leaveNow() {
    leaving = false;
    if (!lossQuestion()) onback(leaveNotice()); // (else: typed meanwhile, so stay)
  }

  // The offline queue is ours while the page is open, and the next page's once it closes.
  $effect(() => {
    const hide = () => store?.pause();
    const show = (e: PageTransitionEvent) => {
      if (e.persisted) store?.resume();
    };
    const timer = setInterval(() => store?.tick(), BEAT_MS);
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", show);
    return () => {
      clearInterval(timer);
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", show);
    };
  });

  // Closing or reloading the tab: the browser asks (its own text).
  $effect(() => {
    const onunload = (e: BeforeUnloadEvent) => {
      if (lossQuestion()) e.preventDefault();
    };
    window.addEventListener("beforeunload", onunload);
    return () => window.removeEventListener("beforeunload", onunload);
  });

  // Reconnect at once when the network returns; show offline when it goes.
  $effect(() => {
    const online = () => socket?.retryNow();
    const offline = () => socket?.wentOffline();
    window.addEventListener("online", online);
    window.addEventListener("offline", offline);
    return () => {
      window.removeEventListener("online", online);
      window.removeEventListener("offline", offline);
    };
  });

  $effect(() => {
    if (!prefix) return;
    return pushMode("column", (a) => (a === "back" ? (prefix = false) : columnCommand(a)));
  });

  $effect(() => {
    if (counting) return pushMode("count", onkey, { cancel: dropPending });
  });

  $effect(() => {
    if (go) return pushMode("go", onkey, { cancel: dropPending });
  });

  // Show the others what we have selected: the open card, else the board's selection.
  $effect(() => {
    store?.pointAt(opened && !opened.newCard ? opened.id : selectedId);
  });

  // Keep the selection in view (columns scroll on their own; the board scrolls sideways).
  $effect(() => {
    const target = selectedId
      ? document.querySelector(`[data-card="${selectedId}"]`)
      : current && document.querySelector(`[data-column="${current.id}"]`);
    target?.scrollIntoView({ block: "nearest", inline: "nearest" });
  });
</script>

<TopBar
  mode={modeLabel}
  {pending}
  {title}
  username={user.username}
  {viewOnly}
  {others}
  sync={{ status: syncStatus, pending: unsaved }}
/>

<main>
  {#if view}
    {#if statuses.length === 0}
      <p class="empty">
        This board has no columns.
        {#if !viewOnly}Press <kbd>s</kbd> <kbd>a</kbd> to add one.{/if}
      </p>
    {/if}
    <div class="columns">
      {#each statuses as status, i (status.id)}
        <Column
          {status}
          cards={view.columns.get(status.id) ?? []}
          current={i === selCol}
          selectedId={i === selCol ? selectedId : null}
          markedId={marked?.id ?? null}
          cursors={cursorsOn}
          {matchIds}
          children={view.children}
          pending={view.pending}
          onselect={selectCard}
          ontoggle={(cardId) => {
            selectCard(cardId);
            onkey("toggleDone", "");
          }}
          onopen={(cardId) => {
            if (opened || overlay) return;
            selectCard(cardId);
            openCard(cardId);
          }}
        />
      {/each}
    </div>
  {/if}
  <p class="message" class:ok={messageOk} role="status">{message}</p>
  <!-- `I`: hidden, so it never holds focus (keys would go to it, not the board) -->
  <input
    bind:this={fileInput}
    type="file"
    accept=".csv,text/csv"
    hidden
    data-testid="csv-file"
    onchange={picked}
  />
</main>

{#if opened && store && view}
  {#key opened.id}
    <CardView
      bind:this={cardView}
      {store}
      {view}
      {viewOnly}
      cardId={opened.id}
      newCard={opened.newCard}
      deletedBy={openDeletedBy}
      onclose={closeCard}
      oncreated={created}
      onregister={keep}
      onmode={(m) => (modeLabel = m)}
    />
  {/key}
{/if}

{#if overlay?.kind === "help"}
  <HelpOverlay mode="board" onclose={() => (overlay = null)} />
{:else if overlay?.kind === "members"}
  <MembersOverlay boardId={id} {user} onclose={() => (overlay = null)} {onloggedout} />
{:else if overlay?.kind === "history"}
  <HistoryOverlay
    boardId={id}
    onopen={openFromHistory}
    onclose={() => (overlay = null)}
    {onloggedout}
  />
{:else if overlay?.kind === "search"}
  <SearchBar
    bind:value={overlay.draft}
    matches={matches.length}
    onsubmit={submitSearch}
    oncancel={() => (overlay = null)}
  />
{:else if overlay?.kind === "columnCreate"}
  <Prompt
    label="New column name"
    maxlength={COLUMN_NAME_MAX}
    onsubmit={createColumn}
    oncancel={() => (overlay = null)}
  />
{:else if overlay?.kind === "columnRename"}
  {@const status = overlay.status}
  <Prompt
    label="Rename column"
    initial={status.name}
    maxlength={COLUMN_NAME_MAX}
    onsubmit={(v) => renameColumn(status, v)}
    oncancel={() => (overlay = null)}
  />
{:else if overlay?.kind === "columnDelete"}
  {@const status = overlay.status}
  <Confirm
    message={`Delete column "${status.name}"?`}
    onyes={() => confirmDeleteColumn(status)}
    onno={() => (overlay = null)}
  />
{:else if overlay?.kind === "import"}
  {@const { file, preview } = overlay}
  <Confirm
    message={previewText(preview)}
    details={previewDetails(preview)}
    onyes={() => confirmImport(file)}
    onno={() => (overlay = null)}
  />
{:else if overlay?.kind === "leave"}
  <Confirm
    message={lossQuestion() ?? "Saved."}
    onyes={() => onback(stored ? leaveNotice() : "")}
    onno={stay}
  />
{/if}

<style>
  main {
    display: flex;
    flex-direction: column;
    height: calc(100vh - 3.2rem);
    box-sizing: border-box;
    padding: 1rem 1rem 0;
  }
  .columns {
    flex: 1;
    min-height: 0;
    display: flex;
    gap: 1.75rem;
    align-items: flex-start;
    overflow-x: auto;
    padding: 4px 4px 0.5rem;
  }
  .empty {
    color: var(--muted);
  }
  kbd {
    font: inherit;
    border: 1px solid var(--border-soft);
    padding: 0 0.3rem;
  }
  .message {
    min-height: 1.2em;
    margin: 0.3rem 0;
    color: var(--error);
  }
  .message.ok {
    color: var(--ok);
  }
</style>

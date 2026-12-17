// Board store (plan §3.4): confirmed server state plus a queue of pending ops; the view is
// confirmed with pending applied on top, rebuilt after every change.
//
// Transport: the board WebSocket (socket.ts). Pending ops are sent in order as soon as the
// socket is live, several in flight at once; after a reconnect every unanswered op is sent
// again with its op_id (the server dedups). While disconnected, ops queue in memory.
//
// Events are applied strictly in seq order. One past confirmed.seq + 1 is buffered for up
// to GAP_WAIT_MS waiting for the gap to fill, then the store resyncs (re-GETs the board).
// Our own event drops the op from pending; another client's lands in confirmed and the
// pending ops are re-applied on top. A reject drops the op, applies the server's
// `current` and reports the message.
//
// Undo (plan §4.3 `u`): an undoable op pushes its inverse, computed from the view just
// before it. `undo()` queues that inverse with `undo: true`; its `base_seq` is the seq the
// original op got, so the inverse is held back until the original is acked (or dropped if
// the original was rejected).
//
// Redo (`Ctrl+r`) is the same thing one step on: it undoes the undo. `undo()` moves its
// entry to the redo stack with the two ops swapped and `of` = the undo just queued, so the
// redo carries the undo's seq, waits for its ack, and is dropped if the undo was rejected.
// `redo()` moves the entry back the same way, so `u` works again. A new op clears the redos.
//
// `submit()` returns the server's answer for the op (ack or reject), so a card field can
// move its frozen base_seq on its own ack and keep its draft on a reject.

import type { BoardDetail, Card, Role } from "../api/boards";
import { ApiError } from "../api/client";
import { uuid7 } from "../ids";
import {
  applyEvent,
  buildView,
  childrenOf,
  confirmedFrom,
  inverseOf,
  redoOf,
  type BoardEvent,
  type BoardView,
  type Confirmed,
  type Op,
} from "./ops";
import type { PresenceUser, ServerMsg, SocketHooks, SyncStatus } from "./socket";

/** One id per browser tab. */
export const CLIENT_ID = uuid7();

export const UNDO_DEPTH = 50;
/** How long an out-of-order event waits for the gap before a resync (plan §3.4). */
export const GAP_WAIT_MS = 1000;

/** The server's answer to one op. */
export type Answer =
  { ok: true; seq: number } | { ok: false; code: string; message: string; current: Card | null };

interface UndoEntry {
  /** op_id of the op this undoes (on the redo stack: of the undo this redoes) */
  of: string;
  /** What to send for it */
  op: Op;
  /** What takes `op` back again */
  back: Op;
}

/** What the store needs from the socket. */
export interface Transport {
  send(msg: object): boolean;
  close(): void;
}

export interface StoreHooks {
  /** Called with the new view after every change. */
  onchange: (view: BoardView) => void;
  /** A reject or an error worth showing. */
  onmessage: (message: string) => void;
  onloggedout: () => void;
  /** The board is gone or we lost access; the message says which. */
  ongone: (message: string) => void;
  /** Connection status (the top bar's dot). */
  onstatus?: (status: SyncStatus) => void;
  /** Who else has the board open. */
  onpresence?: (users: PresenceUser[]) => void;
  /** Our role on the board: at every welcome, and when the owner changes it. */
  onrole?: (role: Role) => void;
  /** Another client's event (after it was applied). */
  onremote?: (ev: BoardEvent) => void;
  /** An op of ours the server refused (after the store handled it). */
  onreject?: (op: Op, code: string, message: string) => void;
  /** Fetches the board again (resync). */
  load: () => Promise<BoardDetail>;
  /** Opens the board socket; it calls back into `hooks`. */
  connect: (hooks: SocketHooks) => Transport;
  /** setTimeout, injectable for tests. */
  later?: (fn: () => void, ms: number) => void;
}

const GONE_MESSAGES: Record<number, string> = {
  4403: "you are no longer a member of that board",
  4404: "that board was deleted",
};

export class BoardStore {
  private confirmed: Confirmed;
  private pending: Op[] = [];
  /** pending[0..sent) went out on the current connection */
  private sent = 0;
  private live = false;
  private closed = false;
  /** out-of-order events, by seq */
  private buffer = new Map<number, BoardEvent>();
  private gapTimer = false;
  private resyncing = false;
  private resyncAgain = false;
  private undoStack: UndoEntry[] = [];
  /** Undone ops, newest last. Entries only move between the two stacks, so together they
   * never hold more than UNDO_DEPTH. */
  private redoStack: UndoEntry[] = [];
  /** op_ids of redos on their way (a refusal says "redo") */
  private redos = new Set<string>();
  /** op_ids whose seq an undo or redo may still need (on a stack, or queued but unacked) */
  private tracked = new Set<string>();
  /** op_id → seq, for tracked ops the server acked */
  private acked = new Map<string, number>();
  /** op_id → the op_id it undoes, for queued undos and redos */
  private undoOf = new Map<string, string>();
  /** op_id → who waits for its answer */
  private waiters = new Map<string, (a: Answer) => void>();
  private readonly socket: Transport;
  view: BoardView;

  constructor(
    readonly boardId: string,
    detail: BoardDetail,
    private readonly hooks: StoreHooks,
  ) {
    this.confirmed = confirmedFrom(detail.seq, detail.statuses, detail.cards);
    this.view = buildView(this.confirmed, this.pending);
    this.socket = hooks.connect({
      hello: () => ({ client_id: CLIENT_ID, last_seq: this.confirmed.seq }),
      onmessage: (m) => this.received(m),
      onstatus: (s) => this.status(s),
      onfinal: (code) => this.final(code),
    });
  }

  get seq(): number {
    return this.confirmed.seq;
  }

  get pendingCount(): number {
    return this.pending.length;
  }

  get canUndo(): boolean {
    return this.undoStack.length > 0;
  }

  get canRedo(): boolean {
    return this.redoStack.length > 0;
  }

  /** Applies `op` optimistically and queues it for the server. An undoable op can be
   * undone later with `undo()`; it clears the redos. Resolves with the server's answer
   * (never, if the board closes first). */
  submit(op: Op, { undoable = true }: { undoable?: boolean } = {}): Promise<Answer> {
    const answer = this.answerOf(op.op_id);
    const inverse = undoable ? inverseOf(op, this.view) : null;
    if (inverse) {
      for (const e of this.redoStack.splice(0)) this.forget(e);
      this.undoStack.push({ of: op.op_id, op: inverse, back: redoOf(op) });
      this.tracked.add(op.op_id);
      if (this.undoStack.length > UNDO_DEPTH) this.forget(this.undoStack.shift()!);
    }
    this.pending.push(op);
    this.refresh();
    this.pump();
    return answer;
  }

  private answerOf(opId: string): Promise<Answer> {
    return new Promise((resolve) => this.waiters.set(opId, resolve));
  }

  private answer(opId: string, a: Answer): void {
    this.waiters.get(opId)?.(a);
    this.waiters.delete(opId);
  }

  /** Queues the inverse of the newest undoable op; returns the inverse, or null if there
   * is nothing to undo. With `only`, the newest op is undone only if `only(inverse)`
   * holds (card mode: an op on this card). A teammate's newer change makes the server
   * reject it. */
  undo(only?: (inverse: Op) => boolean): Op | null {
    return this.reverse(this.undoStack, this.redoStack, only);
  }

  /** Does the newest undone op again; returns the op it queued, or null if there is nothing
   * to redo. `only` as in `undo()`. */
  redo(only?: (op: Op) => boolean): Op | null {
    return this.reverse(this.redoStack, this.undoStack, only);
  }

  /** Queues the top entry of `from` and puts its opposite on `to`. */
  private reverse(from: UndoEntry[], to: UndoEntry[], only?: (op: Op) => boolean): Op | null {
    const top = from.at(-1);
    if (!top || (only && !only(top.op))) return null;
    from.pop();
    // A fresh op_id: after u, Ctrl+r, u the same inverse goes out again.
    const op: Op = { ...top.op, op_id: uuid7() };
    to.push({ of: op.op_id, op: top.back, back: top.op });
    this.tracked.add(op.op_id);
    this.undoOf.set(op.op_id, top.of);
    if (from === this.redoStack) this.redos.add(op.op_id);
    this.pending.push(op);
    this.refresh();
    this.pump();
    return op;
  }

  /** A card's live children (confirmed), for register snapshots. */
  childrenOf(id: string): Card[] {
    return childrenOf(this.confirmed, id);
  }

  close(): void {
    this.closed = true;
    this.socket.close();
  }

  private forget(entry: UndoEntry): void {
    this.tracked.delete(entry.of);
    this.acked.delete(entry.of);
  }

  private refresh(): void {
    this.view = buildView(this.confirmed, this.pending);
    this.hooks.onchange(this.view);
  }

  private later(fn: () => void, ms: number): void {
    (this.hooks.later ?? ((f, t) => setTimeout(f, t)))(fn, ms);
  }

  // --- sending -------------------------------------------------------------------------

  /** Sends every unsent pending op, in order, while the socket is live. */
  private pump(): void {
    while (this.live && !this.closed && this.sent < this.pending.length) {
      const op = this.withBaseSeq(this.pending[this.sent]);
      if (op === "wait") return; // an undo whose original isn't acked yet
      if (op === null) {
        // An undo (redo) of an op the server rejected: there is nothing to undo, nor to
        // redo after it.
        this.settled(this.pending.splice(this.sent, 1)[0], null);
        this.refresh();
        continue;
      }
      this.pending[this.sent] = op;
      if (!this.socket.send({ t: "op", ...op })) return;
      this.sent += 1;
    }
  }

  /** For a queued undo or redo: the op with `base_seq` = the undone op's seq, "wait" until that op
   * is acked, null if it was rejected. Other ops as they are. */
  private withBaseSeq(op: Op): Op | null | "wait" {
    const of = this.undoOf.get(op.op_id);
    if (of === undefined) return op;
    const seq = this.acked.get(of);
    if (seq !== undefined) return { ...op, base_seq: seq };
    if (this.pending.some((p) => p.op_id === of)) return "wait";
    return null;
  }

  /** Removes an answered op from pending; returns it (undefined if it wasn't there). */
  private take(opId: string): Op | undefined {
    const i = this.pending.findIndex((p) => p.op_id === opId);
    if (i < 0) return undefined;
    const [op] = this.pending.splice(i, 1);
    if (i < this.sent) this.sent -= 1;
    return op;
  }

  /** Bookkeeping once the server answered `op` (seq = null: rejected, or
   * dropped unsent). */
  private settled(op: Op, seq: number | null): void {
    const of = this.undoOf.get(op.op_id);
    if (of !== undefined) {
      // An undo or redo was answered: the seq of what it undid is no longer needed.
      this.undoOf.delete(op.op_id);
      this.tracked.delete(of);
      this.acked.delete(of);
      this.redos.delete(op.op_id);
    }
    if (!this.tracked.has(op.op_id)) return;
    if (seq !== null) return void this.acked.set(op.op_id, seq);
    // Rejected: it never happened, so there is nothing to undo.
    this.tracked.delete(op.op_id);
    const other = (e: UndoEntry) => e.of !== op.op_id;
    this.undoStack = this.undoStack.filter(other);
    this.redoStack = this.redoStack.filter(other);
  }

  // --- receiving -----------------------------------------------------------------------

  private status(s: SyncStatus): void {
    if (s !== "live") {
      this.live = false;
      this.sent = 0; // unanswered ops go out again after the next welcome
    }
    this.hooks.onstatus?.(s);
  }

  private final(code: number): void {
    this.live = false;
    if (code === 4401) return this.hooks.onloggedout();
    const gone = GONE_MESSAGES[code];
    if (gone) return this.hooks.ongone(gone);
    this.hooks.onmessage("the server refused the live connection");
  }

  private received(m: ServerMsg): void {
    if (this.closed) return;
    switch (m.t) {
      case "welcome":
        this.buffer.clear();
        this.live = true;
        this.sent = 0;
        this.hooks.onpresence?.(m.presence);
        this.hooks.onrole?.(m.role);
        if (m.seq < this.confirmed.seq) void this.resync();
        this.pump();
        return;
      case "event":
        return this.event(m);
      case "ack": {
        this.answer(m.op_id, { ok: true, seq: m.seq });
        const op = this.take(m.op_id);
        if (op) {
          // Its event was already folded into confirmed by a resync. (Usually the event
          // comes first and has answered the op.)
          this.settled(op, m.seq);
          this.refresh();
        }
        this.pump(); // an undo may have been waiting for this
        return;
      }
      case "reject": {
        const current = (m.current as Card | null | undefined) ?? null;
        this.answer(m.op_id, { ok: false, code: m.code, message: m.message, current });
        const op = this.take(m.op_id);
        if (!op) return;
        // The server knows only undos; a redo is one to it.
        const redo = this.redos.has(op.op_id);
        const message = redo ? m.message.replace(/^can't undo/, "can't redo") : m.message;
        this.settled(op, null);
        this.reject(op, m.code, message, m.current as Card | null | undefined);
        this.pump();
        return;
      }
      case "presence":
        return this.hooks.onpresence?.(m.users);
      case "role":
        return this.hooks.onrole?.(m.role);
      case "resync":
        return void this.resync();
    }
  }

  private event(ev: BoardEvent): void {
    if (ev.seq <= this.confirmed.seq) return;
    if (ev.kind === "board.import" && ev.client_id !== CLIENT_ID) this.hooks.onremote?.(ev);
    if (ev.seq > this.confirmed.seq + 1) {
      this.buffer.set(ev.seq, ev);
      return this.armGap();
    }
    if (ev.kind === "board.import") {
      this.buffer.set(ev.seq, ev);
      return this.drain();
    }
    this.apply(ev);
    this.drain();
    this.refresh();
    this.pump(); // an undo may have been waiting for this
  }

  private apply(ev: BoardEvent): void {
    applyEvent(this.confirmed, ev);
    const own = this.take(ev.op_id);
    if (own) {
      // The event answers the op: if the connection drops now, the ack never comes.
      this.answer(ev.op_id, { ok: true, seq: ev.seq });
      this.settled(own, ev.seq);
    } else if (ev.client_id !== CLIENT_ID) this.hooks.onremote?.(ev);
  }

  /** Resyncs if the gap is still open after GAP_WAIT_MS. */
  private armGap(): void {
    if (this.gapTimer || !this.buffer.size) return;
    this.gapTimer = true;
    this.later(() => {
      this.gapTimer = false;
      if (this.buffer.size) void this.resync();
    }, GAP_WAIT_MS);
  }

  /** Applies buffered events that are now next in line. A `board.import` is never
   * applied: it says only that the server's state changed wholesale (plan §3.2), so the
   * store resyncs; the fresh load is at or past its seq, so it is dropped then. */
  private drain(): void {
    for (const seq of [...this.buffer.keys()])
      if (seq <= this.confirmed.seq) this.buffer.delete(seq);
    let next: BoardEvent | undefined;
    while ((next = this.buffer.get(this.confirmed.seq + 1))) {
      if (next.kind === "board.import") {
        void this.resync();
        return;
      }
      this.buffer.delete(next.seq);
      this.apply(next);
    }
  }

  private reject(op: Op, code: string, message: string, current: Card | null | undefined): void {
    this.hooks.onmessage(message);
    this.hooks.onreject?.(op, code, message);
    // Not allowed (a viewer): says nothing about the card, so `current` is null but the
    // card is still there. Dropping the op is all.
    if (code === "forbidden") return this.refresh();
    if (op.kind.startsWith("status.")) {
      this.refresh();
      return void this.resync(); // columns are few: reload them rather than patch
    }
    const id = op.data.id;
    if (current) this.confirmed.cards.set(current.id, current);
    else if (op.kind !== "card.create" && op.kind !== "card.restore") {
      this.confirmed.cards.delete(id);
    }
    this.refresh();
    // A create or move into a column that is gone: our columns are stale.
    if (code === "gone" && (op.kind === "card.create" || op.kind === "card.move")) {
      void this.resync();
    }
  }

  /** Replaces confirmed with a fresh load (pending ops stay on top). */
  async resync(): Promise<void> {
    if (this.resyncing) {
      // A load already on its way may predate what asked for this one: load again after.
      this.resyncAgain = true;
      return;
    }
    this.resyncing = true;
    this.resyncAgain = false;
    try {
      const d = await this.hooks.load();
      if (this.closed) return;
      if (d.seq >= this.confirmed.seq) {
        this.confirmed = confirmedFrom(d.seq, d.statuses, d.cards);
      }
      this.drain();
      this.refresh();
      this.pump();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) this.hooks.onloggedout();
      else if (e instanceof ApiError && e.status === 404) this.hooks.ongone(GONE_MESSAGES[4404]);
      else this.hooks.onmessage(e instanceof ApiError ? e.message : "Something went wrong");
    } finally {
      this.resyncing = false;
      if (this.resyncAgain && !this.closed) void this.resync();
      else this.armGap(); // events past the fresh state that still have a gap before them
    }
  }
}

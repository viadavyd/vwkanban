// Board store (plan §3.4): confirmed server state plus a queue of pending ops; the view is
// confirmed with pending applied on top, rebuilt after every change.
//
// Transport: the board WebSocket (socket.ts). Pending ops are sent in order as soon as the
// socket is live, several in flight at once; after a reconnect every unanswered op is sent
// again with its op_id (the server dedups). Sending is paced (SEND_RATE, MAX_IN_FLIGHT): the
// server closes a socket that sends more than 50 ops/s.
//
// Offline queue (queue.ts): pending ops are also kept in the browser until they are
// answered. Opening a board restores what earlier tabs left and sends it. The server tells
// our own writes by client_id, which is new with every page load, so two writes to one
// field from an earlier load would conflict with each other. Hence a restored op waits for
// the ones before it on the same field and then takes their seq as its `base_seq`, and an
// op is stored with the seq of our newest write to its fields.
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
  cardById,
  checkedBy,
  childrenOf,
  confirmedFrom,
  inverseOf,
  redoOf,
  writesOf,
  type BoardEvent,
  type BoardView,
  type Confirmed,
  type Op,
} from "./ops";
import type { OpQueue, QueuedOp } from "./queue";
import { type Cursor, CursorSync } from "./cursors";
import type { PresenceUser, ServerMsg, SocketHooks, SyncStatus } from "./socket";

/** One id per browser tab. */
export const CLIENT_ID = uuid7();

export const UNDO_DEPTH = 50;
/** How long an out-of-order event waits for the gap before a resync (plan §3.4). */
export const GAP_WAIT_MS = 1000;

/** Ops per second we send at most, also the largest burst (the server allows 50). */
export const SEND_RATE = 40;
/** Unanswered ops at a time, so a stalled network can't deliver a larger burst either. */
export const MAX_IN_FLIGHT = 40;
/** The server's `--ws-max-size`: a larger message closes the connection, every time. */
export const MAX_MESSAGE_BYTES = 128 * 1024;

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

/** What a refused op leaves to rescue. */
export interface Refused {
  /** It comes from the offline queue: no open card has its text. */
  restored: boolean;
  /** The op's card as the server has it, if it's still there, and its children. */
  card?: Card;
  children: Card[];
  /** The card's title when the op was made, if known. */
  title?: string;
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
  /** Which card each other tab on the board has selected (shared cursors). */
  oncursors?: (cursors: Cursor[]) => void;
  /** Our role on the board: at every welcome, and when the owner changes it. */
  onrole?: (role: Role) => void;
  /** Another client's event (after it was applied). */
  onremote?: (ev: BoardEvent) => void;
  /** An op of ours the server refused. */
  onreject?: (op: Op, code: string, message: string, refused: Refused) => void;
  /** `n` ops of earlier tabs were restored from the offline queue and are being sent. */
  onrestored?: (n: number) => void;
  /** Fetches the board again (resync). */
  load: () => Promise<BoardDetail>;
  /** Opens the board socket; it calls back into `hooks`. */
  connect: (hooks: SocketHooks) => Transport;
  /** setTimeout, injectable for tests. */
  later?: (fn: () => void, ms: number) => void;
  /** A clock in ms, injectable for tests. */
  now?: () => number;
  /** Keeps pending ops in the browser; without it they live in memory only. */
  queue?: OpQueue;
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
  /** op_ids restored from the offline queue, also once answered (never restored twice) */
  private restored = new Set<string>();
  /** Restored ops made in another tab than an earlier op on the same field */
  private clashes = new Set<string>();
  /** op_id → its card's title, for text edits */
  private titles = new Map<string, string>();
  /** field (writesOf) → the seq of our newest accepted write */
  private ownWrites = new Map<string, number>();
  /** pending changed since it was last stored */
  private unstored = false;
  private tokens = SEND_RATE;
  private tokensAt = 0;
  private paceTimer = false;
  private readonly socket: Transport;
  private readonly cursors: CursorSync;
  view: BoardView;

  constructor(
    readonly boardId: string,
    detail: BoardDetail,
    private readonly hooks: StoreHooks,
  ) {
    this.confirmed = confirmedFrom(detail.seq, detail.statuses, detail.cards);
    const restored = this.adopt();
    this.view = buildView(this.confirmed, this.pending);
    this.cursors = new CursorSync(
      (msg) => this.live && this.socket.send(msg),
      (cursors) => hooks.oncursors?.(cursors),
      (fn, ms) => this.later(fn, ms),
      () => (hooks.now ?? Date.now)(),
    );
    this.socket = hooks.connect({
      hello: () => ({ client_id: CLIENT_ID, last_seq: this.confirmed.seq }),
      onmessage: (m) => this.received(m),
      onstatus: (s) => this.status(s),
      onfinal: (code) => this.final(code),
    });
    if (restored) hooks.onrestored?.(restored);
  }

  get seq(): number {
    return this.confirmed.seq;
  }

  get pendingCount(): number {
    return this.pending.length;
  }

  /** Nothing is lost if the board closes now: no pending ops, or all are in the browser. */
  get stored(): boolean {
    return !this.pending.length || (this.hooks.queue?.safe ?? false);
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
    if (op.kind === "card.update" && op.data.fields.title === undefined) {
      const title = cardById(this.view, op.data.id)?.title;
      if (title) this.titles.set(op.op_id, title);
    }
    const inverse = undoable ? inverseOf(op, this.view) : null;
    if (inverse) {
      for (const e of this.redoStack.splice(0)) this.forget(e);
      this.undoStack.push({ of: op.op_id, op: inverse, back: redoOf(op) });
      this.tracked.add(op.op_id);
      if (this.undoStack.length > UNDO_DEPTH) this.forget(this.undoStack.shift()!);
    }
    this.pending.push(op);
    this.unstored = true;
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
    this.unstored = true;
    this.refresh();
    this.pump();
    return op;
  }

  /** A card's live children (confirmed), for register snapshots. */
  childrenOf(id: string): Card[] {
    return childrenOf(this.confirmed, id);
  }

  /** Our selected card (null: none), shown to the others (shared cursors). */
  pointAt(cardId: string | null): void {
    if (!this.closed) this.cursors.point(cardId);
  }

  close(): void {
    this.closed = true;
    this.socket.close();
    this.hooks.queue?.release();
  }

  /** Every BEAT_MS: keeps our queue ours, and takes over those of tabs that have gone. */
  tick(): void {
    if (this.closed) return;
    const before = this.stored;
    this.hooks.queue?.beat();
    const n = this.adopt();
    if (n || this.stored !== before) this.refresh();
    if (!n) return;
    this.hooks.onrestored?.(n);
    this.pump();
  }

  /** The page goes away (`pagehide`): the next one may take over the queue. */
  pause(): void {
    this.hooks.queue?.release();
  }

  /** The page is back from the back/forward cache: the queue is ours again. */
  resume(): void {
    if (!this.closed) this.hooks.queue?.beat();
  }

  private forget(entry: UndoEntry): void {
    this.tracked.delete(entry.of);
    this.acked.delete(entry.of);
  }

  private refresh(): void {
    if (this.unstored) {
      this.unstored = false;
      this.hooks.queue?.write(this.queued());
    }
    this.view = buildView(this.confirmed, this.pending);
    this.hooks.onchange(this.view);
  }

  private later(fn: () => void, ms: number): void {
    (this.hooks.later ?? ((f, t) => setTimeout(f, t)))(fn, ms);
  }

  // --- the offline queue -----------------------------------------------------------------

  /** Pending as it is stored. */
  private queued(): QueuedOp[] {
    return this.pending.map((op) => {
      const id = op.op_id;
      const of = this.undoOf.get(id);
      const seq = of === undefined ? op.base_seq : this.acked.get(of);
      const clash = this.clashes.has(id);
      const title = this.titles.get(id);
      const base = seq === undefined || clash ? seq : Math.max(seq, this.ownSeq(op));
      return {
        op: base === undefined ? op : { ...op, base_seq: base },
        ...(base === undefined && { of }),
        ...(this.redos.has(id) && { redo: true }),
        ...(clash && { clash }),
        ...(title !== undefined && { title }),
      };
    });
  }

  /** Appends the queues of tabs that are gone to pending; returns how many ops. */
  private adopt(): number {
    let added = 0;
    this.hooks.queue?.adopt((orphans) => {
      for (const items of orphans) {
        const written = new Set(this.pending.flatMap(writesOf));
        const ids = new Set(this.pending.map((p) => p.op_id));
        for (const { op, of, redo, clash, title } of items) {
          const id = op.op_id;
          if (ids.has(id) || this.restored.has(id)) continue;
          if (of !== undefined) {
            if (!ids.has(of)) continue; // damaged: what it undoes isn't known
            this.undoOf.set(id, of);
            this.tracked.add(of);
          }
          ids.add(id);
          this.restored.add(id);
          if (redo) this.redos.add(id);
          const overwritten = of === undefined && this.ownSeq(op) > op.base_seq;
          if (clash || overwritten || checkedBy(op).some((k) => written.has(k))) {
            this.clashes.add(id);
          }
          if (title !== undefined) this.titles.set(id, title);
          this.pending.push(op);
          added += 1;
        }
      }
      return this.queued();
    });
    return added;
  }

  /** The seq of our newest accepted write to a field the server checks for `op`; 0: none. */
  private ownSeq(op: Op): number {
    return Math.max(0, ...checkedBy(op).map((k) => this.ownWrites.get(k) ?? 0));
  }

  /** A restored op with the `base_seq` this page load must send; "wait" while an earlier
   * restored op on the same field is unanswered; null if it would overwrite a newer edit
   * from another of our tabs (the server can't tell: we send both). */
  private rebased(op: Op): Op | null | "wait" {
    const checked = new Set(checkedBy(op));
    if (!checked.size) return op;
    const before = this.pending.slice(0, this.sent);
    if (before.some((p) => this.restored.has(p.op_id) && writesOf(p).some((k) => checked.has(k)))) {
      return "wait";
    }
    const own = this.ownSeq(op);
    if (own <= op.base_seq) return op;
    return this.clashes.has(op.op_id) ? null : { ...op, base_seq: own };
  }

  // --- sending -------------------------------------------------------------------------

  /** Sends every unsent pending op, in order, while the socket is live. */
  private pump(): void {
    while (this.live && !this.closed && this.sent < this.pending.length) {
      if (this.sent >= MAX_IN_FLIGHT) return; // the next answer pumps again
      let op = this.withBaseSeq(this.pending[this.sent]);
      if (op === "wait") return; // an undo whose original isn't acked yet
      if (op === null) {
        // An undo (redo) of an op the server rejected: there is nothing to undo, nor to
        // redo after it.
        this.settled(this.pending.splice(this.sent, 1)[0], null);
        this.unstored = true;
        this.refresh();
        continue;
      }
      if (this.restored.has(op.op_id)) {
        const rebased = this.rebased(op);
        if (rebased === "wait") return;
        if (rebased === null) {
          const what = op.undo ? "can't undo: " : "";
          this.refuse(op, "conflict", `${what}you changed the same text in another tab`);
          continue;
        }
        op = rebased;
      }
      if (tooLarge(op)) {
        this.refuse(op, "validation", "that change is too large to send");
        continue;
      }
      if (!this.mayTransmit()) return;
      this.pending[this.sent] = op;
      if (!this.socket.send({ t: "op", ...op })) return;
      this.sent += 1;
    }
  }

  /** Takes one token of the send rate; if there is none, pumps again when there is. */
  private mayTransmit(): boolean {
    const now = (this.hooks.now ?? Date.now)();
    // (max: the clock may have been set back)
    const since = Math.max(0, now - this.tokensAt);
    this.tokens = Math.min(SEND_RATE, this.tokens + (since * SEND_RATE) / 1000);
    this.tokensAt = now;
    if (this.tokens >= 1) {
      this.tokens -= 1;
      return true;
    }
    if (!this.paceTimer) {
      this.paceTimer = true;
      this.later(() => {
        this.paceTimer = false;
        this.pump();
      }, 100);
    }
    return false;
  }

  /** Refuses an op here, as the server would. */
  private refuse(op: Op, code: string, message: string): void {
    const current = this.confirmed.cards.get(op.data.id) ?? null;
    this.answer(op.op_id, { ok: false, code, message, current });
    this.take(op.op_id);
    this.rejected(op, code, message, current);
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
    this.unstored = true;
    return op;
  }

  /** Bookkeeping once the server answered `op` (seq = null: rejected, or
   * dropped unsent). */
  private settled(op: Op, seq: number | null): void {
    this.titles.delete(op.op_id);
    const clashed = this.clashes.delete(op.op_id);
    if (seq !== null) {
      const written = new Set(writesOf(op));
      for (const k of written) this.ownWrites.set(k, Math.max(seq, this.ownWrites.get(k) ?? 0));
      // The other tab's edit didn't make it but this one did: its later ones follow it.
      if (clashed)
        for (const p of this.pending)
          if (checkedBy(p).some((k) => written.has(k))) this.clashes.delete(p.op_id);
    }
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
      this.cursors.offline();
    }
    this.hooks.onstatus?.(s);
  }

  private final(code: number): void {
    this.live = false;
    if (code === 4404) {
      this.pending = [];
      this.hooks.queue?.drop();
    }
    if (code === 4401) return this.hooks.onloggedout();
    const gone = GONE_MESSAGES[code];
    if (gone) return this.hooks.ongone(gone);
    this.hooks.onmessage("the server refused the live connection");
  }

  private received(m: ServerMsg): void {
    if (this.closed) return;
    switch (m.t) {
      case "welcome":
        if (this.someoneElse(m.user_id)) {
          this.live = false;
          this.socket.close();
          return this.hooks.onloggedout();
        }
        this.buffer.clear();
        this.live = true;
        this.sent = 0;
        this.hooks.onpresence?.(m.presence);
        this.cursors.welcome(m.cursors ?? []);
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
        if (this.alreadyCreated(op, m.code)) {
          this.settled(op, this.confirmed.seq);
          this.refresh();
        } else this.rejected(op, m.code, m.message, m.current as Card | null | undefined);
        this.pump();
        return;
      }
      case "presence":
        return this.hooks.onpresence?.(m.users);
      case "cursor":
        return this.cursors.received(m);
      case "role":
        return this.hooks.onrole?.(m.role);
      case "resync":
        return void this.resync();
    }
  }

  /** Another user logged in to this browser while the tab was disconnected (the socket uses
   * the browser's cookie): our ops must not go out under their name. */
  private someoneElse(userId: string): boolean {
    const me = this.hooks.queue?.userId;
    return me !== undefined && userId !== me;
  }

  /** A restored create whose card is on the board: it was applied so long ago that the
   * server's log has forgotten the op. */
  private alreadyCreated(op: Op, code: string): boolean {
    return (
      code === "validation" &&
      op.kind === "card.create" &&
      this.restored.has(op.op_id) &&
      this.confirmed.cards.has(op.data.id)
    );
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

  /** An op taken from pending was refused. */
  private rejected(op: Op, code: string, why: string, current: Card | null | undefined): void {
    // The server knows only undos; a redo is one to it.
    const message = this.redos.has(op.op_id) ? why.replace(/^can't undo/, "can't redo") : why;
    const card = current ?? this.confirmed.cards.get(op.data.id);
    const refused: Refused = {
      restored: this.restored.has(op.op_id),
      card,
      children: card ? this.childrenOf(card.id) : [],
      title: this.titles.get(op.op_id),
    };
    this.settled(op, null);
    this.hooks.onmessage(message);
    this.hooks.onreject?.(op, code, message, refused);
    // Not allowed (a viewer): says nothing about the card, so `current` is null but the
    // card is still there. Dropping the op is all.
    if (code === "forbidden") return this.refresh();
    this.reject(op, code, current);
  }

  private reject(op: Op, code: string, current: Card | null | undefined): void {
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

/** The message would close the connection, and again after every reconnect. */
function tooLarge(op: Op): boolean {
  const json = JSON.stringify({ t: "op", ...op });
  // (UTF-8 takes at most 3 bytes per UTF-16 unit)
  if (json.length * 3 <= MAX_MESSAGE_BYTES) return false;
  return new TextEncoder().encode(json).length > MAX_MESSAGE_BYTES;
}

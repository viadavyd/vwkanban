// The offline queue (design §3.4): pending ops, kept in localStorage until the server
// answers them, so they survive closing the tab, an ended session and leaving the board.
// localStorage because it is synchronous: a write can't be cut short by the tab closing.
//
// One key per user, board and open board (`vwk:queue:<user>:<board>:<tab>`), so another
// user of the browser never sees these ops, and two tabs never write the same key. A tab
// always writes its whole queue. A queue is adopted (merged into ours, its key removed) once
// its tab is gone: the tab released it on leaving (`at` = 0), or crashed and stopped
// refreshing `at`. Adopting a tab that was only asleep is harmless: it still has its ops
// in memory and writes them again, and the server dedups on op_id.
//
// Nothing here throws. If the storage is missing, full or broken, `safe` is false and the
// ops live in memory only.

import type { Op } from "./ops";

/** A pending op, with what it takes to send it from another page load. */
export interface QueuedOp {
  op: Op;
  /** An undo or redo whose original isn't answered yet: the original's op_id (an earlier
   * op of the same queue). Once it is, `op.base_seq` is final and this is absent. */
  of?: string;
  /** A redo (a refusal says "redo") */
  redo?: boolean;
  /** Made in another tab than an op before it that writes the same field, so it must not
   * overwrite that one. */
  clash?: boolean;
  /** The card's title when a text edit was made, in case the card is gone by then. */
  title?: string;
}

/** The parts of localStorage we use (a fake in tests). */
export type QueueStorage = Pick<Storage, "length" | "key" | "getItem" | "setItem" | "removeItem">;

/** How often an open board refreshes its queue and looks for orphans. */
export const BEAT_MS = 10_000;
/** A queue not refreshed for this long belongs to a crashed tab. Longer than a minute:
 * browsers run the timers of a background tab only once a minute. */
export const STALE_MS = 90_000;

const VERSION = 1;
const KINDS: ReadonlySet<string> = new Set<Op["kind"]>([
  "card.create",
  "card.update",
  "card.delete",
  "card.move",
  "card.restore",
  "status.create",
  "status.update",
  "status.move",
  "status.delete",
]);
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

interface Stored {
  v: number;
  /** Last refresh (ms); 0 = released. */
  at: number;
  items: QueuedOp[];
}

const isObject = (x: unknown): x is Record<string, unknown> =>
  typeof x === "object" && x !== null && !Array.isArray(x);

/** Enough of a check that a damaged entry can't break the view or the connection; the
 * server validates the rest. */
function isQueued(x: unknown): x is QueuedOp {
  if (!isObject(x) || !isObject(x.op) || !isObject(x.op.data)) return false;
  const { op_id, kind, base_seq, data } = x.op;
  return (
    UUID.test(String(op_id)) &&
    KINDS.has(String(kind)) &&
    Number.isSafeInteger(base_seq) &&
    Number(base_seq) >= 0 &&
    typeof data.id === "string" &&
    (kind !== "card.update" || isObject(data.fields))
  );
}

/** A stored queue; "other" if a newer version wrote it, null if it is unreadable. */
function parse(raw: string): Stored | "other" | null {
  try {
    const q: unknown = JSON.parse(raw);
    if (!isObject(q)) return null;
    if (q.v !== VERSION) return "other";
    if (!Array.isArray(q.items)) return null;
    return { v: VERSION, at: Number(q.at) || 0, items: q.items.filter(isQueued) };
  } catch {
    return null;
  }
}

/** localStorage, or null where the browser blocks it. */
export function browserStorage(): QueueStorage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export class OpQueue {
  private readonly prefix: string;
  private readonly key: string;
  private items: readonly QueuedOp[] = [];
  private written = false;
  private ok = true;

  constructor(
    private readonly storage: QueueStorage | null,
    readonly userId: string,
    boardId: string,
    /** Unique per open board */
    tab: string,
    private readonly now: () => number = Date.now,
  ) {
    this.prefix = `vwk:queue:${userId}:${boardId}:`;
    this.key = this.prefix + tab;
  }

  /** Every op given to the last `write` is in the browser's storage. */
  get safe(): boolean {
    return this.ok;
  }

  /** Stores the whole queue. */
  write(items: readonly QueuedOp[]): void {
    this.items = items;
    this.ok = this.put(this.now());
  }

  /** Says that this board is still open (and retries a write that failed). */
  beat(): void {
    if (this.items.length) this.ok = this.put(this.now());
  }

  /** The board or the tab closes: any other may adopt the queue now. */
  release(): void {
    if (this.items.length) this.ok = this.put(0);
  }

  /** Takes over the queues of tabs that are gone. `merge` gets them, oldest first, and
   * returns our whole queue with them in it. Their keys go only once ours is written. */
  adopt(merge: (orphans: QueuedOp[][]) => readonly QueuedOp[]): void {
    const orphans = this.orphans();
    if (!orphans.length) return;
    this.write(merge(orphans.map((o) => o.items)));
    if (this.ok) return orphans.forEach((o) => this.remove(o.key));
    // Full: there may be room once theirs are gone. If not, put them back.
    orphans.forEach((o) => this.remove(o.key));
    this.ok = this.put(this.now());
    if (this.ok) return;
    for (const o of orphans) this.set(o.key, o.raw);
  }

  /** The board was deleted: forgets this user's changes to it, from every tab. */
  drop(): void {
    this.items = [];
    this.ok = true;
    for (const key of this.keys()) this.remove(key);
  }

  private orphans(): { key: string; raw: string; items: QueuedOp[] }[] {
    const found = [];
    for (const key of this.keys()) {
      if (key === this.key) continue;
      const raw = this.get(key);
      if (raw === null) continue;
      const q = parse(raw);
      if (q === "other") continue;
      if (!q?.items.length) this.remove(key);
      // (abs: the clock may have been set back)
      else if (Math.abs(this.now() - q.at) > STALE_MS) found.push({ key, raw, items: q.items });
    }
    // op_ids are UUIDv7: they sort by time.
    return found.sort((a, b) => (a.items[0].op.op_id < b.items[0].op.op_id ? -1 : 1));
  }

  private keys(): string[] {
    const keys: string[] = [];
    try {
      for (let i = 0; i < (this.storage?.length ?? 0); i++) {
        const key = this.storage!.key(i);
        if (key?.startsWith(this.prefix)) keys.push(key);
      }
    } catch {
      // unreadable: nothing to adopt
    }
    return keys;
  }

  private put(at: number): boolean {
    if (!this.items.length) {
      if (this.written) this.remove(this.key);
      this.written = false;
      return true;
    }
    const stored: Stored = { v: VERSION, at, items: [...this.items] };
    if (!this.set(this.key, JSON.stringify(stored))) return false;
    this.written = true;
    return true;
  }

  private get(key: string): string | null {
    try {
      return this.storage?.getItem(key) ?? null;
    } catch {
      return null;
    }
  }

  private set(key: string, value: string): boolean {
    if (!this.storage) return false;
    try {
      this.storage.setItem(key, value);
      return true;
    } catch {
      return false;
    }
  }

  private remove(key: string): void {
    try {
      this.storage?.removeItem(key);
    } catch {
      // it stays: the server dedups its ops if they are sent again
    }
  }
}

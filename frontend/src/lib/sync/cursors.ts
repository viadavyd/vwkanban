// Shared cursors (plan §3.4): which card each other tab on the board has selected. Ours goes
// out as `cursor{card_id}`, at most every CURSOR_EVERY_MS (the newest one wins), and again
// after each welcome; theirs come in the welcome and as `cursor` messages. Nothing is stored.

export interface Cursor {
  client_id: string;
  user_id: string;
  username: string;
  card_id: string;
}

/** A cursor message from the server; `card_id: null` = that tab selects nothing or left. */
export type CursorMsg = Omit<Cursor, "card_id"> & { card_id: string | null };

/** Keeps us well below the server's 50 messages/s with ops being sent at 40/s. */
export const CURSOR_EVERY_MS = 200;

export class CursorSync {
  private mine: string | null = null;
  /** What the server holds for this tab (undefined: not live, nothing sent yet). */
  private sent: string | null | undefined = undefined;
  private lastAt = -Infinity;
  private waiting = false;
  private others = new Map<string, Cursor>();

  constructor(
    private readonly send: (msg: object) => boolean,
    private readonly onchange: (cursors: Cursor[]) => void,
    private readonly later: (fn: () => void, ms: number) => void,
    private readonly now: () => number,
  ) {}

  /** Our tab now has `cardId` selected (null: none). */
  point(cardId: string | null): void {
    this.mine = cardId;
    this.flush();
  }

  /** A (re)connect: a new socket starts with no cursor on the server. */
  welcome(cursors: CursorMsg[]): void {
    this.others = new Map();
    for (const c of cursors) if (c.card_id) this.others.set(c.client_id, cursorOf(c, c.card_id));
    this.sent = null;
    this.emit();
    this.flush();
  }

  received(c: CursorMsg): void {
    if (c.card_id) this.others.set(c.client_id, cursorOf(c, c.card_id));
    else if (!this.others.delete(c.client_id)) return;
    this.emit();
  }

  /** The link dropped: the others' cursors are stale, and ours must go again. */
  offline(): void {
    this.sent = undefined;
    if (this.others.size === 0) return;
    this.others = new Map();
    this.emit();
  }

  private flush(): void {
    if (this.sent === undefined || this.sent === this.mine || this.waiting) return;
    const wait = this.lastAt + CURSOR_EVERY_MS - this.now();
    if (wait > 0) {
      this.waiting = true;
      this.later(() => {
        this.waiting = false;
        this.flush();
      }, wait);
      return;
    }
    if (!this.send({ t: "cursor", card_id: this.mine })) return;
    this.sent = this.mine;
    this.lastAt = this.now();
  }

  private emit(): void {
    this.onchange([...this.others.values()]);
  }
}

function cursorOf(c: CursorMsg, card_id: string): Cursor {
  return { client_id: c.client_id, user_id: c.user_id, username: c.username, card_id };
}

/** Who else is on each card: one entry per user (several tabs on one card count once),
 * never ourselves. */
export function cursorsByCard(
  cursors: Cursor[],
  myUserId: string,
): Map<string, { user_id: string; username: string }[]> {
  const byCard = new Map<string, { user_id: string; username: string }[]>();
  const sorted = [...cursors].sort((a, b) => a.username.localeCompare(b.username));
  for (const c of sorted) {
    if (c.user_id === myUserId) continue;
    const here = byCard.get(c.card_id) ?? [];
    if (!here.some((u) => u.user_id === c.user_id))
      here.push({ user_id: c.user_id, username: c.username });
    byCard.set(c.card_id, here);
  }
  return byCard;
}

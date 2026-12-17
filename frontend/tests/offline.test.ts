// The store with its offline queue, against a small fake of the server that dedups on
// op_id and does the real conflict check (field_meta: newer than base_seq, by another
// client). Every `open()` is a new page load: a new client_id, the same storage.
import { describe, expect, it, vi } from "vitest";
import type { Card } from "../src/lib/api/boards";
import {
  checkedBy,
  createCard,
  createChild,
  moveCard,
  setDone,
  updateCard,
  writesOf,
  type BoardEvent,
  type Op,
} from "../src/lib/sync/ops";
import { OpQueue, STALE_MS } from "../src/lib/sync/queue";
import { rescue, rescuedHint, type Register } from "../src/lib/sync/register";
import type { SocketHooks } from "../src/lib/sync/socket";
import { BoardStore, MAX_IN_FLIGHT, MAX_MESSAGE_BYTES } from "../src/lib/sync/store";
import { FakeStorage } from "./fake-storage";
import { card, detail, DOING, TODO } from "./fixtures";

type Meta = Record<string, { seq: number; client: string }>;

class World {
  readonly storage = new FakeStorage();
  now = 1_000_000;
  seq = 1;
  cards = new Map<string, Card>([["c1", card("c1", "a0", { title: "one" })]]);
  meta: Meta = {};
  columns = new Set([TODO.id, DOING.id]);
  log = new Map<string, BoardEvent>();
  /** every op that arrived, in order (resends too) */
  arrived: Op[] = [];
  /** The server applies ops, but its answers get lost */
  loseAnswers = false;
  /** The user was made a viewer: the server refuses their ops */
  viewer = false;
  tabs = 0;
  timers: { at: number; fn: () => void }[] = [];

  /** Applies an op as `client`. Returns the event, or why not. */
  apply(op: Op, client: string): BoardEvent | string {
    const prior = this.log.get(op.op_id);
    if (prior) return prior;
    if (this.viewer) return "forbidden";
    const id = op.data.id;
    const old = this.cards.get(id);
    if (op.kind === "card.create") {
      if (old) return "validation";
      if (op.data.parent_id ? !this.cards.has(op.data.parent_id) : false) return "gone";
      if (op.data.status_id && !this.columns.has(op.data.status_id)) return "gone";
    } else if (op.kind.startsWith("card.") && !old) return "gone";
    for (const k of checkedBy(op)) {
      const m = this.meta[k];
      if (m && m.seq > op.base_seq && m.client !== client) return "conflict";
    }
    const seq = ++this.seq;
    for (const k of writesOf(op)) this.meta[k] = { seq, client };
    const data: BoardEvent["data"] = {};
    if (op.kind === "card.create") {
      const { status_id = null, parent_id = null, title, description = "" } = op.data;
      data.card = card(id, `b${seq}`, { status_id, parent_card_id: parent_id, title, description });
    } else if (op.kind === "card.update") data.card = { ...old!, ...op.data.fields };
    else if (op.kind === "card.delete") data.deleted_ids = [id];
    else if (op.kind === "card.move") data.card = { ...old!, status_id: op.data.status_id! };
    if (data.card) this.cards.set(id, data.card);
    if (data.deleted_ids) this.cards.delete(id);
    const actor = { id: "u", username: client };
    const ev = { seq, op_id: op.op_id, client_id: client, actor, kind: op.kind, data };
    this.log.set(op.op_id, ev);
    return ev;
  }

  /** `as`: whose session the browser has by now, if not `user`'s. */
  open({ live = true, user = "u", as }: { live?: boolean; user?: string; as?: string } = {}) {
    const tab = `tab${++this.tabs}`;
    let hooks!: SocketHooks;
    let inbox: Op[] = [];
    let up = false;
    const register: { now: Register } = { now: null };
    const seen = {
      onchange: vi.fn(),
      onmessage: vi.fn(),
      onloggedout: vi.fn(),
      ongone: vi.fn(),
      onrestored: vi.fn(),
    };
    const queue = new OpQueue(this.storage, user, "b", tab, () => this.now);
    const store = new BoardStore("b", detail(this.seq, [...this.cards.values()]), {
      ...seen,
      onreject: (op, _code, _why, refused) => {
        if (refused.restored) register.now = rescue(register.now, op, refused);
      },
      load: async () => detail(this.seq, [...this.cards.values()]),
      connect: (h) => {
        hooks = h;
        return {
          send: (msg) => {
            if (!up) return false;
            const { t: _, ...op } = msg as { t: string } & Op;
            inbox.push(op as Op);
            return true;
          },
          close: () => (up = false),
        };
      },
      later: (fn, ms) => void this.timers.push({ at: this.now + ms, fn }),
      now: () => this.now,
      queue,
    });
    const connect = () => {
      up = true;
      hooks.onstatus("live");
      hooks.onmessage({
        t: "welcome",
        seq: this.seq,
        user_id: as ?? user,
        role: this.viewer ? "viewer" : "editor",
        // The first user may have the board open on another device.
        presence: [...new Set([as ?? user, user])].map((id) => ({ user_id: id, username: id })),
      });
    };
    const drop = () => {
      up = false;
      inbox = [];
      hooks.onstatus("reconnecting");
    };
    /** The server handles what has arrived (and what its answers make us send). */
    const run = () => {
      while (inbox.length) {
        const op = inbox.shift()!;
        this.arrived.push(op);
        const known = this.log.has(op.op_id);
        const r = this.apply(op, tab);
        if (this.loseAnswers) continue;
        if (typeof r === "string") {
          const current = r === "forbidden" ? null : (this.cards.get(op.data.id) ?? null);
          hooks.onmessage({ t: "reject", op_id: op.op_id, code: r, message: r, current });
          continue;
        }
        if (!known) hooks.onmessage({ t: "event", ...r });
        hooks.onmessage({ t: "ack", op_id: op.op_id, seq: r.seq });
      }
    };
    if (live) connect();
    return {
      store,
      ...seen,
      register,
      queue,
      connect,
      drop,
      run,
      inbox: () => inbox,
      final: (code: number) => hooks.onfinal(code),
      title: (id = "c1") => [...store.view.columns.values()].flat().find((c) => c.id === id)?.title,
    };
  }

  /** Time passes; due timers run. */
  pass(ms: number) {
    this.now += ms;
    const due = this.timers.filter((t) => t.at <= this.now);
    this.timers = this.timers.filter((t) => t.at > this.now);
    for (const t of due) t.fn();
  }
}

const edit = (title: string, base = 1, id = "c1") => updateCard(base, id, { title });

describe("offline queue: restore", () => {
  it("sends what a closed tab left, in order, with the same op_ids and base_seq", () => {
    const w = new World();
    const a = w.open({ live: false });
    const ops = [
      createCard(1, { status_id: TODO.id, title: "new" }, "n1"),
      setDone(1, "c1", true),
      moveCard(1, "c1", DOING.id),
      edit("uno"),
    ];
    for (const op of ops) void a.store.submit(op);
    expect(a.store.stored).toBe(true);
    a.store.pause(); // the tab closes

    const b = w.open({ live: false });
    expect(b.onrestored).toHaveBeenCalledWith(4);
    expect(b.store.pendingCount).toBe(4);
    expect(b.title()).toBe("uno"); // shown before they are sent
    expect(b.title("n1")).toBe("new");
    b.connect();
    b.run();
    expect(w.arrived).toEqual(ops);
    expect(b.store.pendingCount).toBe(0);
    expect(w.cards.get("c1")).toMatchObject({ title: "uno", is_done: true, status_id: DOING.id });
    expect(w.storage.length).toBe(0);
    expect(b.onmessage).not.toHaveBeenCalled();
    expect(w.open().onrestored).not.toHaveBeenCalled();
  });

  it("gets the stored ack for an op whose answer was lost, and looks right meanwhile", () => {
    const w = new World();
    const a = w.open();
    const create = createCard(1, { status_id: TODO.id, title: "new" }, "n1");
    void a.store.submit(create);
    void a.store.submit(edit("uno"));
    w.loseAnswers = true;
    a.run();
    a.store.pause();
    w.loseAnswers = false;

    const b = w.open();
    const titles = () => b.store.view.columns.get(TODO.id)!.map((c) => c.title);
    expect(b.store.pendingCount).toBe(2);
    expect(titles()).toEqual(["uno", "new"]);
    b.run();
    expect(b.store.pendingCount).toBe(0);
    expect(titles()).toEqual(["uno", "new"]);
    expect(w.seq).toBe(3); // applied once
  });

  it("edits of one field don't conflict with each other, acked or not before the close", () => {
    const w = new World();
    const a = w.open();
    void a.store.submit(edit("1"));
    void a.store.submit(edit("2"));
    void a.store.submit(edit("3"));
    w.loseAnswers = true;
    a.inbox().splice(1); // the connection breaks: only the first one arrives
    a.run();
    w.loseAnswers = false;
    a.store.pause();

    const b = w.open();
    b.run();
    expect(w.cards.get("c1")!.title).toBe("3");
    expect(b.onmessage).not.toHaveBeenCalled();
    expect(b.store.pendingCount).toBe(0);
  });

  it("an edit made before the first one's ack came is stored on top of it", () => {
    const w = new World();
    const a = w.open();
    void a.store.submit(edit("1"));
    a.run();
    a.drop();
    void a.store.submit(edit("2")); // still with the old base_seq 1
    a.store.pause();
    const b = w.open();
    b.run();
    expect(w.cards.get("c1")!.title).toBe("2");
    expect(b.onmessage).not.toHaveBeenCalled();
  });

  it("a queue survives several closes, with changes on top", () => {
    const w = new World();
    for (const t of ["1", "2", "3"]) {
      const s = w.open({ live: false });
      void s.store.submit(edit(t));
      s.store.close();
    }
    const d = w.open();
    expect(d.store.pendingCount).toBe(3);
    d.run();
    expect(w.cards.get("c1")!.title).toBe("3");
    expect(d.onmessage).not.toHaveBeenCalled();
  });
});

describe("offline queue: undo and redo", () => {
  it("restores a queued edit, undo, redo chain", () => {
    const w = new World();
    const a = w.open({ live: false });
    void a.store.submit(edit("uno"));
    a.store.undo();
    a.store.redo();
    a.store.undo();
    a.store.pause();
    const b = w.open();
    expect(b.title()).toBe("one");
    b.run();
    expect(w.arrived.map((o) => [o.base_seq, o.undo ?? false])).toEqual([
      [1, false],
      [2, true],
      [3, true],
      [4, true],
    ]);
    expect(w.cards.get("c1")!.title).toBe("one");
    expect(b.store.pendingCount).toBe(0);
    expect(b.onmessage).not.toHaveBeenCalled();
  });

  it("an undo of edits that were acked before the close still applies", () => {
    const w = new World();
    const a = w.open();
    void a.store.submit(edit("1"));
    void a.store.submit(edit("2"));
    a.run();
    a.store.undo();
    a.run();
    a.drop();
    a.store.undo(); // of "1"; our own later writes are no conflict
    a.store.pause();
    const b = w.open();
    b.run();
    expect(w.cards.get("c1")!.title).toBe("one");
    expect(b.onmessage).not.toHaveBeenCalled();
  });

  it("is refused if a teammate wrote the field since", () => {
    const w = new World();
    const a = w.open();
    void a.store.submit(edit("1"));
    a.run();
    a.drop();
    a.store.undo();
    a.store.pause();
    w.apply(edit("bob's", 2), "bob");
    const b = w.open();
    b.run();
    expect(w.cards.get("c1")!.title).toBe("bob's");
    expect(b.onmessage).toHaveBeenCalledWith("conflict");
  });

  it("drops an undo whose original is refused, and one whose original is missing", () => {
    const w = new World();
    const a = w.open({ live: false });
    void a.store.submit(edit("uno"));
    a.store.undo();
    void a.store.submit(setDone(1, "c1", true));
    a.store.pause();
    w.apply(edit("bob's"), "bob");
    const b = w.open();
    b.run();
    expect(w.arrived.map((o) => o.kind)).toEqual(["card.update", "card.update"]);
    expect(w.arrived.some((o) => o.undo)).toBe(false);
    expect(w.cards.get("c1")).toMatchObject({ title: "bob's", is_done: true });
    expect(b.store.pendingCount).toBe(0);

    const c = w.open({ live: false });
    void c.store.submit(edit("x", w.seq));
    c.store.undo();
    c.store.pause();
    const [key, raw] = [...w.storage.data][0];
    const q = JSON.parse(raw);
    q.items.shift();
    w.storage.data.set(key, JSON.stringify(q));
    const d = w.open();
    expect(d.store.pendingCount).toBe(0);
    expect(w.storage.length).toBe(0);
  });
});

describe("offline queue: refusals", () => {
  it("gathers the text of every refused op, one card each", () => {
    const w = new World();
    w.cards.set("c2", card("c2", "a1", { title: "two" }));
    const a = w.open({ live: false });
    void a.store.submit(edit("my title"));
    void a.store.submit(updateCard(1, "c1", { description: "my text" }));
    void a.store.submit(updateCard(1, "c2", { description: "lost card" }));
    void a.store.submit(createCard(1, { status_id: DOING.id, title: "new" }, "n1"));
    void a.store.submit(updateCard(1, "n1", { description: "new text" }));
    void a.store.submit(createChild(1, "n1", "kid", {}, "k1"));
    void a.store.submit(updateCard(1, "k1", { title: "kid 2" }));
    void a.store.submit(setDone(1, "c2", true));
    a.store.pause();
    w.apply(updateCard(1, "c1", { title: "bob's", description: "bob's" }), "bob");
    w.cards.delete("c2");
    w.columns.delete(DOING.id);

    const b = w.open();
    b.run();
    expect(b.store.pendingCount).toBe(0);
    const reg = b.register.now;
    if (reg?.kind !== "rescued") throw new Error("nothing rescued");
    expect(reg.cards.map((c) => c.snapshot)).toMatchObject([
      { title: "my title", description: "my text", children: [] },
      { title: "two", description: "lost card" },
      { title: "new", description: "new text", children: [{ title: "kid 2" }] },
    ]);
    expect(rescuedHint(reg)).toBe("your text is in the register (p pastes 3 cards)");
  });

  it("made a viewer meanwhile: the text is kept, and the card stays on the board", () => {
    const w = new World();
    const a = w.open({ live: false });
    void a.store.submit(edit("uno"));
    void a.store.submit(createCard(1, { status_id: TODO.id, title: "new" }, "n1"));
    a.store.pause();
    w.viewer = true;
    const b = w.open();
    b.run();
    expect(b.store.pendingCount).toBe(0);
    expect(b.title()).toBe("one");
    const reg = b.register.now;
    const titles = reg?.kind === "rescued" ? reg.cards.map((c) => c.snapshot.title) : [];
    expect(titles).toEqual(["uno", "new"]);
  });

  it("two closed tabs that edited one field: the first wins, the other's text is kept", () => {
    const w = new World();
    const [a, b] = [w.open({ live: false }), w.open({ live: false })];
    void a.store.submit(edit("from a"));
    w.now += 5;
    void b.store.submit({ ...edit("from b"), op_id: "ffffffff-ffff-7fff-bfff-ffffffffffff" });
    a.store.pause();
    b.store.pause();
    const c = w.open();
    expect(c.store.pendingCount).toBe(2);
    c.run();
    expect(w.cards.get("c1")!.title).toBe("from a");
    expect(c.onmessage).toHaveBeenCalledWith("you changed the same text in another tab");
    expect(c.register.now).toMatchObject({ cards: [{ snapshot: { title: "from b" } }] });
    expect(c.store.pendingCount).toBe(0);
  });

  it("refuses an op too large for the connection, instead of reconnecting forever", () => {
    const w = new World();
    const a = w.open();
    const description = "x".repeat(MAX_MESSAGE_BYTES);
    void a.store.submit(createCard(1, { status_id: TODO.id, title: "big", description }, "n1"));
    void a.store.submit(setDone(1, "c1", true));
    a.run();
    expect(a.onmessage).toHaveBeenCalledWith("that change is too large to send");
    expect(w.arrived.map((o) => o.kind)).toEqual(["card.update"]);
    expect(a.store.pendingCount).toBe(0);
  });

  it("a create the server's log has forgotten isn't reported as refused", () => {
    const w = new World();
    const a = w.open();
    void a.store.submit(createCard(1, { status_id: TODO.id, title: "new" }, "n1"));
    w.loseAnswers = true;
    a.run();
    a.store.pause();
    w.loseAnswers = false;
    w.log.clear(); // trimmed
    const b = w.open();
    b.run();
    expect(b.store.pendingCount).toBe(0);
    expect(b.register.now).toBeNull();
    expect(b.onmessage).not.toHaveBeenCalled();
    expect(b.title("n1")).toBe("new");
  });
});

describe("offline queue: a long queue", () => {
  it("drains in order, within the server's rate, on one connection", () => {
    const w = new World();
    const a = w.open({ live: false });
    const ops = Array.from({ length: 200 }, (_, i) => setDone(1, "c1", i % 2 === 0));
    for (const op of ops) void a.store.submit(op);
    a.store.pause();

    const b = w.open();
    expect(b.inbox()).toHaveLength(MAX_IN_FLIGHT);
    // The server's token bucket: 50 ops/s, bursts of 50.
    let tokens = 50;
    let steps = 0;
    while (b.store.pendingCount && steps < 1000) {
      const before = w.arrived.length;
      b.run();
      tokens -= w.arrived.length - before;
      expect(tokens).toBeGreaterThanOrEqual(0);
      w.pass(100);
      tokens = Math.min(50, tokens + 5);
      steps += 1;
    }
    expect(w.arrived).toEqual(ops);
    expect(steps).toBeLessThan(60); // ~4 s for the 160 after the first burst
    expect(w.storage.length).toBe(0);
  });
});

describe("offline queue: tabs, users and the end of a board", () => {
  it("takes over a crashed tab's queue while open; a tab that only slept loses nothing", () => {
    const w = new World();
    const a = w.open({ live: false });
    void a.store.submit(edit("uno"));
    const b = w.open();
    b.store.tick();
    expect(b.store.pendingCount).toBe(0); // a is open
    w.pass(STALE_MS + 1);
    b.store.tick();
    expect(b.onrestored).toHaveBeenCalledWith(1);
    b.run();
    expect(w.cards.get("c1")!.title).toBe("uno");

    void a.store.submit(setDone(1, "c1", true)); // it wakes up
    a.connect();
    a.run();
    expect(a.store.pendingCount).toBe(0);
    expect(w.cards.get("c1")).toMatchObject({ title: "uno", is_done: true });
    expect(a.onmessage).not.toHaveBeenCalled();
    expect(w.storage.length).toBe(0);
  });

  it("another user neither sees nor sends them; the same user does after a new login", () => {
    const w = new World();
    const a = w.open({ user: "alice" });
    a.drop();
    void a.store.submit(edit("alice's"));
    a.final(4401);
    expect(a.onloggedout).toHaveBeenCalled();
    a.store.close();
    const bob = w.open({ user: "bob" });
    bob.run();
    expect(bob.title()).toBe("one");
    expect(w.arrived).toEqual([]);
    bob.store.close();
    w.open({ user: "alice" }).run();
    expect(w.cards.get("c1")!.title).toBe("alice's");
  });

  it("sends nothing when the browser's session is another user's by now", () => {
    const w = new World();
    const a = w.open({ user: "alice", as: "bob", live: false });
    void a.store.submit(edit("alice's"));
    a.connect();
    expect(a.inbox()).toEqual([]);
    expect(a.onloggedout).toHaveBeenCalled();
    expect(w.storage.length).toBe(1);
  });

  it("drops the queue of a deleted board, keeps it when removed from the board", () => {
    const w = new World();
    const a = w.open({ live: false });
    void a.store.submit(edit("uno"));
    a.final(4403);
    a.store.close();
    expect(w.storage.length).toBe(1);
    const b = w.open({ live: false });
    expect(b.store.pendingCount).toBe(1);
    b.final(4404);
    b.store.close();
    expect(w.storage.length).toBe(0);
  });

  it("works as before when the storage is full, and says it isn't stored", () => {
    const w = new World();
    w.storage.full = true;
    const a = w.open({ live: false });
    void a.store.submit(edit("uno"));
    expect(a.store.stored).toBe(false);
    a.onchange.mockClear();
    w.storage.full = false;
    a.store.tick();
    expect(a.store.stored).toBe(true);
    expect(a.onchange).toHaveBeenCalled(); // the board learns that it is
    w.storage.full = true;
    a.connect();
    a.run();
    expect(a.store.stored).toBe(true); // nothing left to store
    expect(w.cards.get("c1")!.title).toBe("uno");
  });
});

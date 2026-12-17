import { describe, expect, it } from "vitest";
import { OpQueue, STALE_MS, type QueuedOp, type QueueStorage } from "../src/lib/sync/queue";
import { setDone } from "../src/lib/sync/ops";
import { uuid7 } from "../src/lib/ids";
import { FakeStorage } from "./fake-storage";

/** A queued op; `at` orders it (op_ids are UUIDv7). */
const item = (at = 1): QueuedOp => ({ op: { ...setDone(1, "c1", true), op_id: uuid7(at) } });

function setup(storage: QueueStorage | null = new FakeStorage()) {
  const clock = { now: 1_000_000 };
  const open = (tab: string, user = "u", board = "b") =>
    new OpQueue(storage, user, board, tab, () => clock.now);
  /** What `queue` adopts; it keeps `own` too. */
  const adopt = (queue: OpQueue, own: QueuedOp[] = []) => {
    let got: QueuedOp[][] = [];
    queue.adopt((lists) => {
      got = lists;
      return [...own, ...lists.flat()];
    });
    return got;
  };
  return { clock, open, adopt };
}

describe("OpQueue", () => {
  it("leaves a queue to the next tab once released, in order, and only once", () => {
    const storage = new FakeStorage();
    const { open, adopt } = setup(storage);
    const a = open("a");
    const items = [item(1), item(2)];
    a.write(items);
    expect(a.safe).toBe(true);
    expect(adopt(open("early"))).toEqual([]); // a is still open

    a.release();
    const b = open("b");
    expect(adopt(b)).toEqual([items]);
    expect([...storage.data.keys()]).toEqual(["vwk:queue:u:b:b"]); // moved
    expect(adopt(open("c"))).toEqual([]);
    b.write([]);
    expect(storage.length).toBe(0);
  });

  it("takes over a crashed tab's queue once it is stale, never one that still beats", () => {
    const { clock, open, adopt } = setup();
    const crashed = open("crashed");
    const alive = open("alive");
    crashed.write([item(1)]);
    alive.write([item(2)]);
    clock.now += STALE_MS;
    alive.beat();
    expect(adopt(open("x"))).toEqual([]);
    clock.now += 1;
    expect(adopt(open("y"))).toHaveLength(1);
  });

  it("a sleeping tab whose queue was adopted writes all its ops again, newer ones too", () => {
    const { clock, open, adopt } = setup();
    const asleep = open("asleep");
    const [one, two] = [item(1), item(2)];
    asleep.write([one]);
    clock.now += STALE_MS + 1;
    adopt(open("thief"));
    asleep.write([one, two]);
    asleep.release();
    expect(adopt(open("next"))).toEqual([[one, two]]);
  });

  it("is ours again after the back/forward cache", () => {
    const { open, adopt } = setup();
    const a = open("a");
    a.write([item()]);
    a.release(); // pagehide
    a.beat(); // pageshow
    expect(adopt(open("b"))).toEqual([]);
  });

  it("adopts several queues oldest first, on top of its own", () => {
    const { open, adopt } = setup();
    const [old, mid, own] = [item(1), item(2), item(3)];
    for (const [tab, i] of [["z", old] as const, ["y", mid] as const]) {
      const q = open(tab);
      q.write([i]);
      q.release();
    }
    const c = open("c");
    c.write([own]);
    expect(adopt(c, [own])).toEqual([[old], [mid]]);
    c.release();
    expect(adopt(open("d"))).toEqual([[own, old, mid]]);
  });

  it("keeps users and boards apart", () => {
    const { open, adopt } = setup();
    const a = open("a", "alice", "b1");
    a.write([item()]);
    a.release();
    expect(adopt(open("x", "bob", "b1"))).toEqual([]);
    expect(adopt(open("x", "alice", "b2"))).toEqual([]);
    expect(adopt(open("x", "alice", "b1"))).toHaveLength(1);
  });

  it("drop() forgets this board's changes from every tab, and nothing else", () => {
    const storage = new FakeStorage();
    const { open } = setup(storage);
    open("a").write([item()]);
    open("a", "bob").write([item()]);
    open("a", "u", "other").write([item()]);
    const b = open("b");
    b.write([item()]);
    b.drop();
    b.release();
    expect([...storage.data.keys()].sort()).toEqual(["vwk:queue:bob:b:a", "vwk:queue:u:other:a"]);
  });

  it("says when it can't store, and retries with the next beat", () => {
    const storage = new FakeStorage();
    const { open } = setup(storage);
    const a = open("a");
    storage.full = true;
    a.write([item()]);
    expect(a.safe).toBe(false);
    storage.full = false;
    a.beat();
    expect(a.safe).toBe(true);
    expect(storage.length).toBe(1);
  });

  it("loses nothing when the storage stays full during an adoption", () => {
    const storage = new FakeStorage();
    const { open, adopt } = setup(storage);
    const a = open("a");
    a.write([item()]);
    a.release();
    const before = new Map(storage.data);
    storage.full = true;
    storage.setItem = (k, v) => {
      if (!before.has(k)) throw new Error("full");
      storage.data.set(k, v);
    };
    const b = open("b");
    expect(adopt(b)).toHaveLength(1);
    expect(b.safe).toBe(false);
    expect(storage.data).toEqual(before);
  });

  it("survives a missing, broken or corrupt storage", () => {
    const boom = () => {
      throw new Error("SecurityError");
    };
    const broken = {
      get length(): number {
        return boom();
      },
      key: boom,
      getItem: boom,
      setItem: boom,
      removeItem: boom,
    };
    for (const s of [null, broken]) {
      const { open, adopt } = setup(s);
      const q = open("a");
      q.write([item()]);
      expect(q.safe).toBe(false);
      expect(adopt(q)).toEqual([]);
      q.beat();
      q.release();
      q.drop();
      q.write([]);
      expect(q.safe).toBe(true); // nothing to lose
    }

    const storage = new FakeStorage();
    const good = item();
    const bad = [
      null,
      {},
      { op: { ...good.op, op_id: "x" } },
      { op: { ...good.op, kind: "nope" } },
      { op: { ...good.op, base_seq: -1 } },
      { op: { ...good.op, data: null } },
      { op: { ...good.op, data: { id: "c1" } } },
    ];
    storage.setItem("vwk:queue:u:b:1", "{not json");
    storage.setItem("vwk:queue:u:b:2", JSON.stringify({ v: 1, at: 0, items: [...bad, good] }));
    storage.setItem("vwk:queue:u:b:3", JSON.stringify({ v: 2, at: 0, items: [good] }));
    const { open, adopt } = setup(storage);
    expect(adopt(open("a"))).toEqual([[good]]);
    expect(storage.data.has("vwk:queue:u:b:3")).toBe(true); // a newer version's: not ours
  });
});

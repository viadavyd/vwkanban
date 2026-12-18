import { describe, expect, it } from "vitest";

import { CURSOR_EVERY_MS, type Cursor, CursorSync, cursorsByCard } from "../src/lib/sync/cursors";

function setup() {
  let up = true;
  let t = 1000;
  const sent: unknown[] = [];
  const timers: { fn: () => void; ms: number }[] = [];
  const seen: Cursor[][] = [];
  const sync = new CursorSync(
    (msg) => up && (sent.push(msg), true),
    (c) => seen.push(c),
    (fn, ms) => void timers.push({ fn, ms }),
    () => t,
  );
  return {
    sync,
    sent,
    timers,
    seen,
    down: () => (up = false),
    up: () => (up = true),
    tick: (ms: number) => (t += ms),
  };
}

const bob = (card_id: string | null, client_id = "tab-b") => ({
  client_id,
  user_id: "bob",
  username: "bob",
  card_id,
});

describe("CursorSync: ours", () => {
  it("sends nothing before the welcome, then the current card", () => {
    const { sync, sent } = setup();
    sync.point("c1");
    expect(sent).toEqual([]);
    sync.welcome([]);
    expect(sent).toEqual([{ t: "cursor", card_id: "c1" }]);
  });

  it("sends a change once, and the newest one after a burst", () => {
    const { sync, sent, timers, tick } = setup();
    sync.welcome([]);
    sync.point("c1");
    sync.point("c1");
    sync.point("c2");
    sync.point("c3");
    expect(sent).toEqual([{ t: "cursor", card_id: "c1" }]);
    expect(timers).toHaveLength(1);
    expect(timers[0].ms).toBe(CURSOR_EVERY_MS);
    tick(CURSOR_EVERY_MS);
    timers[0].fn();
    expect(sent.at(-1)).toEqual({ t: "cursor", card_id: "c3" });
    expect(sent).toHaveLength(2);
  });

  it("goes again after a reconnect, and not at all for no selection", () => {
    const { sync, sent, down, up, tick } = setup();
    sync.welcome([]);
    expect(sent).toEqual([]); // a new socket already means "nothing selected"
    sync.point("c1");
    down();
    sync.offline();
    tick(CURSOR_EVERY_MS);
    up();
    sync.welcome([]);
    expect(sent).toEqual([
      { t: "cursor", card_id: "c1" },
      { t: "cursor", card_id: "c1" },
    ]);
  });
});

describe("CursorSync: theirs", () => {
  it("takes the welcome's, then updates, clears and drops them", () => {
    const { sync, seen } = setup();
    sync.welcome([bob("c1"), bob(null, "tab-x")]);
    expect(seen.at(-1)!.map((c) => c.card_id)).toEqual(["c1"]);
    sync.received(bob("c2"));
    expect(seen.at(-1)).toEqual([
      { client_id: "tab-b", user_id: "bob", username: "bob", card_id: "c2" },
    ]);
    sync.received(bob(null));
    expect(seen.at(-1)).toEqual([]);
    const n = seen.length;
    sync.received(bob(null)); // already gone: no change
    expect(seen).toHaveLength(n);
    sync.received(bob("c3"));
    sync.offline(); // stale once the link is down
    expect(seen.at(-1)).toEqual([]);
  });
});

describe("cursorsByCard", () => {
  it("groups by card, one entry per user, without us", () => {
    const c = (client_id: string, user_id: string, card_id: string): Cursor => ({
      client_id,
      user_id,
      username: user_id,
      card_id,
    });
    const by = cursorsByCard(
      [
        c("1", "carol", "a"),
        c("2", "bob", "a"),
        c("3", "bob", "a"),
        c("4", "me", "a"),
        c("5", "bob", "b"),
      ],
      "me",
    );
    expect(by.get("a")!.map((u) => u.username)).toEqual(["bob", "carol"]);
    expect(by.get("b")!.map((u) => u.username)).toEqual(["bob"]);
  });
});

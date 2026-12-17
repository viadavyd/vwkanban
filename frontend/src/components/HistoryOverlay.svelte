<script lang="ts">
  // Activity history (plan §4.3 `U`): who changed what and when, newest first. Read-only;
  // Enter opens the changed card. Keys come from the "history" mode in keymap.ts. Older
  // pages load as the selection nears the end. Changes made meanwhile show the next time
  // it opens, so nothing moves under the selection.
  import { onDestroy } from "svelte";
  import { getHistory, type HistoryEntry } from "../lib/api/boards";
  import { ApiError } from "../lib/api/client";
  import { describe } from "../lib/history";
  import { pushMode } from "../lib/keys/dispatch";
  import type { Action } from "../lib/keys/keymap";
  import { timeAgo } from "../lib/time";

  let {
    boardId,
    onopen,
    onclose,
    onloggedout,
  }: {
    boardId: string;
    /** Opens the entry's card and closes this; returns why it can't. */
    onopen: (entry: HistoryEntry) => string | void;
    onclose: () => void;
    onloggedout: () => void;
  } = $props();

  /** Rows left below the selection when the next page is fetched. */
  const AHEAD = 15;

  let entries = $state.raw<HistoryEntry[]>([]);
  /** `before` of the next page; null = that was the last one. */
  let next = $state<number | null | undefined>(undefined);
  let loading = $state(false);
  let sel = $state(0);
  let message = $state("");
  let list = $state<HTMLElement>();

  async function loadMore() {
    if (loading || next === null) return;
    loading = true;
    try {
      const page = await getHistory(boardId, next);
      entries = [...entries, ...page.events];
      next = page.next_before;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onloggedout();
      else message = e instanceof ApiError ? e.message : "Something went wrong";
    }
    loading = false;
  }

  function onkey(action: Action) {
    message = "";
    switch (action) {
      case "down":
        sel = Math.min(sel + 1, Math.max(entries.length - 1, 0));
        if (sel >= entries.length - AHEAD) void loadMore();
        return;
      case "up":
        sel = Math.max(sel - 1, 0);
        return;
      case "open":
        if (entries[sel]) message = onopen(entries[sel]) ?? "";
        return;
      case "back":
        return onclose();
    }
  }

  onDestroy(pushMode("history", onkey));

  // svelte-ignore state_referenced_locally (the board doesn't change while this is open)
  void loadMore();

  $effect(() => {
    list?.children[sel]?.scrollIntoView({ block: "nearest" });
  });
</script>

<div class="backdrop">
  <div class="dialog" role="dialog" aria-modal="true" aria-label="Activity history">
    <h2>Activity history</h2>
    <ul role="listbox" aria-label="Changes" bind:this={list}>
      {#each entries as e, i (e.seq)}
        <li role="option" aria-selected={i === sel} data-seq={e.seq}>
          <span class="what"><strong>{e.actor}</strong> {describe(e)}</span>
          <time datetime={e.created_at} title={new Date(e.created_at).toLocaleString()}>
            {timeAgo(e.created_at)}
          </time>
        </li>
      {/each}
    </ul>
    {#if next === null && !entries.length}
      <p class="hint">Nothing has changed on this board yet.</p>
    {/if}
    <p class="message" role="status">{message || (loading ? "loading…" : "")}</p>
    <p class="hint">j/k select · Enter open the card · Esc close</p>
  </div>
</div>

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    background: var(--backdrop);
    display: grid;
    place-items: start center;
    padding-top: 10vh;
  }
  .dialog {
    box-sizing: border-box;
    width: min(46rem, calc(100vw - 2rem));
    max-height: 80vh;
    display: flex;
    flex-direction: column;
    background: var(--surface);
    border: 2px solid var(--border);
    padding: 1rem 1.5rem 1.25rem;
  }
  h2 {
    margin: 0 0 0.75rem;
    font-size: 1.1rem;
  }
  ul {
    flex: 0 1 auto;
    min-height: 0;
    overflow-y: auto;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    justify-content: space-between;
    gap: 1rem;
    padding: 0.3rem 0.5rem;
    border: 2px solid transparent;
  }
  li[aria-selected="true"] {
    border-color: var(--selected);
  }
  .what {
    min-width: 0;
    overflow-wrap: anywhere;
  }
  time {
    color: var(--muted);
    white-space: nowrap;
  }
  .message {
    min-height: 1.2em;
    margin: 0.75rem 0 0;
  }
  .hint {
    margin: 0.25rem 0 0;
    color: var(--muted);
    font-size: 0.85rem;
  }
</style>

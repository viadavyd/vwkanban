<script lang="ts">
  // The search line at the bottom of the board (plan §4.3 `/`), like vim's: the cards stay
  // visible above it and are highlighted while you type. Not Prompt.svelte, whose dialog
  // covers the board. Keys go through the "search" mode of the key dispatcher.
  import { pushMode } from "../lib/keys/dispatch";

  let {
    value = $bindable(),
    matches,
    onsubmit,
    oncancel,
  }: {
    value: string;
    /** How many cards match now. */
    matches: number;
    onsubmit: () => void;
    oncancel: () => void;
  } = $props();

  let input: HTMLInputElement | undefined = $state();

  $effect(() =>
    pushMode("search", (action) => {
      if (action === "submit") onsubmit();
      else if (action === "back") oncancel();
    }),
  );

  $effect(() => input?.focus());
</script>

<div class="bar" role="search">
  <label for="board-search">/</label>
  <!-- A click on the board must not leave the line open without the focus. -->
  <input
    id="board-search"
    bind:this={input}
    bind:value
    onblur={() => queueMicrotask(() => input?.focus())}
    aria-label="Search cards"
    autocomplete="off"
    spellcheck="false"
  />
  <span class="count" role="status">
    {value.trim() ? `${matches} match${matches === 1 ? "" : "es"}` : ""}
  </span>
</div>

<style>
  .bar {
    position: fixed;
    inset: auto 0 0;
    display: flex;
    gap: 0.4rem;
    align-items: center;
    padding: 0.35rem 1rem;
    border-top: 2px solid var(--border);
    background: var(--surface);
  }
  label {
    font-weight: bold;
  }
  input {
    flex: 1;
    min-width: 0;
    font: inherit;
    color: inherit;
    padding: 0.1rem 0.3rem;
    border: 0;
    background: var(--surface);
  }
  input:focus {
    outline: 2px solid var(--focus);
  }
  .count {
    color: var(--muted);
    white-space: nowrap;
  }
</style>

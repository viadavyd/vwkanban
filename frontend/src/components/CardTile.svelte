<script lang="ts">
  // Card tile per board.png / plan §4.4: title line, meta line `#12 · due 11-30 · ☐ 2/3`,
  // tag pills coloured by name, is_done checkbox on the right (done → dimmed title).
  import type { Card } from "../lib/api/boards";
  import { tagColor, tagTextColor } from "../lib/colors";
  import type { ChildCount } from "../lib/sync/ops";

  let {
    card,
    selected,
    marked = false,
    here = [],
    match = false,
    pending = false,
    children,
    onselect,
    ontoggle,
    onopen,
  }: {
    card: Card;
    selected: boolean;
    marked?: boolean;
    /** the others who have this card selected (shared cursors) */
    here?: { user_id: string; username: string }[];
    /** found by the search */
    match?: boolean;
    pending?: boolean;
    children?: ChildCount;
    onselect: (id: string) => void;
    ontoggle: (id: string) => void;
    onopen?: (id: string) => void;
  } = $props();

  const meta = $derived(
    [
      pending ? "#…" : `#${card.number}`,
      card.date ? `due ${card.date.slice(5)}` : "",
      children ? `☐ ${children.done}/${children.total}` : "",
    ].filter(Boolean),
  );
</script>

<!-- Mouse is optional (plan §4.4): click selects, double-click opens, the checkbox toggles. -->
<!-- svelte-ignore a11y_click_events_have_key_events (keys are handled by the dispatcher) -->
<div
  class="tile"
  class:selected
  class:done={card.is_done}
  class:pending
  class:marked
  class:here={here.length > 0}
  style:--here={here.length ? tagColor(here[0].username) : null}
  class:match
  role="option"
  aria-selected={selected}
  tabindex="-1"
  data-card={card.id}
  data-number={card.number}
  onclick={() => onselect(card.id)}
  ondblclick={() => onopen?.(card.id)}
>
  <div class="body">
    {#if here.length}
      <ul class="here" data-testid="cursors" aria-label="Also selected by">
        {#each here as u (u.user_id)}
          <li
            title={`${u.username} has this card selected`}
            style:background={tagColor(u.username)}
            style:color={tagTextColor(u.username)}
          >
            {u.username}
          </li>
        {/each}
      </ul>
    {/if}
    <div class="title">{card.title}</div>
    <div class="meta" data-testid="card-meta">
      {#each meta as part, i (i)}{i ? " " : ""}<span>
          {part}{i < meta.length - 1 ? " ·" : ""}
        </span>{/each}
    </div>
    {#if card.tags.length}
      <div class="tags">
        {#each card.tags as tag, i (i)}
          <span class="tag" style:background={tagColor(tag)} style:color={tagTextColor(tag)}>
            {tag}
          </span>
        {/each}
      </div>
    {/if}
  </div>
  <!-- A span, not an <input>: focus must stay on the page so board keys keep working. -->
  <span
    class="check"
    role="checkbox"
    aria-checked={card.is_done}
    aria-label="done"
    tabindex="-1"
    onclick={(e) => {
      e.stopPropagation();
      onselect(card.id);
      ontoggle(card.id);
    }}
  >
    {card.is_done ? "✓" : ""}
  </span>
</div>

<style>
  .tile {
    display: flex;
    gap: 0.5rem;
    align-items: flex-start;
    background: var(--surface);
    border: 2px solid var(--border);
    padding: 0.45rem 0.55rem;
    cursor: default;
    scroll-margin: 8px; /* room for the outline when j/k scrolls to it */
  }
  .tile.selected {
    outline: 3px solid var(--selected);
    outline-offset: 2px;
  }
  /* Another member's selection: a ring in their colour (ours is drawn outside it). */
  .tile.here {
    box-shadow: 0 0 0 3px var(--here);
  }
  .here {
    display: flex;
    flex-wrap: wrap;
    gap: 0.25rem;
    margin: 0 0 0.25rem;
    padding: 0;
    list-style: none;
    font-size: 0.75em;
  }
  .here li {
    padding: 0 0.4rem;
    font-weight: bold;
  }
  .tile.marked {
    opacity: 0.45;
  }
  /* A wide left edge besides the colour; the padding makes up for it (no text reflows). */
  .tile.match {
    background: var(--match);
    border-left: 8px solid var(--match-edge);
    padding-left: calc(0.55rem - 6px);
  }
  .tile.pending {
    border-style: dashed;
  }
  .body {
    flex: 1;
    min-width: 0;
  }
  .title {
    overflow-wrap: anywhere;
  }
  .done .title {
    color: var(--faint);
    text-decoration: line-through;
  }
  .meta {
    color: var(--muted);
    font-size: 0.85em;
    margin-top: 0.2rem;
  }
  /* A line breaks between the parts, not inside one ("☐" / "1/2"). */
  .meta span {
    white-space: nowrap;
  }
  .tags {
    display: flex;
    flex-wrap: wrap;
    gap: 0.25rem;
    margin-top: 0.3rem;
  }
  .tag {
    border-radius: 999px;
    padding: 0 0.45rem;
    font-size: 0.8em;
  }
  .check {
    flex: none;
    width: 1.1rem;
    height: 1.1rem;
    border: 2px solid var(--border);
    display: grid;
    place-items: center;
    font-size: 0.85em;
    line-height: 1;
  }
</style>

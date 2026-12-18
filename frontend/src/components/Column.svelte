<script lang="ts">
  // A board column per board.png: header boxed in the status colour (name + count), then
  // the cards.
  import type { Card, Status } from "../lib/api/boards";
  import { colorOf } from "../lib/colors";
  import type { ChildCount } from "../lib/sync/ops";
  import CardTile from "./CardTile.svelte";

  let {
    status,
    cards,
    current,
    selectedId,
    markedId = null,
    cursors = new Map(),
    matchIds,
    children,
    pending,
    onselect,
    ontoggle,
    onopen,
  }: {
    status: Status;
    cards: Card[];
    /** this column holds the selection */
    current: boolean;
    selectedId: string | null;
    /** the card marked with x (dimmed until it is moved) */
    markedId?: string | null;
    /** who else has each card selected (shared cursors) */
    cursors?: Map<string, { user_id: string; username: string }[]>;
    /** the cards found by the search */
    matchIds: ReadonlySet<string>;
    children: Map<string, ChildCount>;
    pending: Set<string>;
    onselect: (id: string) => void;
    ontoggle: (id: string) => void;
    /** double-click: open the card */
    onopen: (id: string) => void;
  } = $props();
</script>

<section
  class="column"
  class:current
  aria-label={status.name}
  data-column={status.id}
  data-testid="column"
>
  <header style:border-color={colorOf(status.color)}>
    <span class="name">{status.name}</span>
    <span class="count" data-testid="column-count">{cards.length}</span>
  </header>
  <div class="cards" role="listbox" aria-label={`${status.name} cards`}>
    {#each cards as card (card.id)}
      <CardTile
        {card}
        selected={card.id === selectedId}
        marked={card.id === markedId}
        here={cursors.get(card.id)}
        match={matchIds.has(card.id)}
        pending={pending.has(card.id)}
        children={children.get(card.id)}
        {onselect}
        {ontoggle}
        {onopen}
      />
    {/each}
  </div>
</section>

<style>
  .column {
    flex: none;
    width: 17rem;
    display: flex;
    flex-direction: column;
    border: 3px solid var(--border);
    background: var(--surface);
    max-height: 100%;
    min-height: 0;
  }
  .column.current {
    box-shadow: 0 0 0 3px var(--selected);
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 0.5rem;
    margin: 0.3rem;
    padding: 0.35rem 0.5rem;
    border: 4px solid;
    font-weight: bold;
    font-size: 1.1em;
  }
  .name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .count {
    font-weight: normal;
    color: var(--muted);
  }
  .cards {
    display: flex;
    flex-direction: column;
    gap: 0.5rem;
    padding: 0.4rem 0.55rem 0.8rem;
    overflow-y: auto;
    min-height: 3rem;
  }
</style>

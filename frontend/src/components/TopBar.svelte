<script lang="ts">
  // Top bar (plan §4.4). On a board it also shows who else is on it (initials) and the
  // connection dot: ● live / ◌ reconnecting / ○ offline. `data-state` and `data-pending`
  // (unanswered ops) let tests wait for the board to settle.
  import { tagColor, tagTextColor } from "../lib/colors";
  import type { PresenceUser, SyncStatus } from "../lib/sync/socket";

  let {
    title,
    mode,
    pending = "",
    username,
    viewOnly = false,
    others,
    sync,
  }: {
    title?: string;
    mode: string;
    pending?: string;
    username: string;
    /** We are a viewer of this board: we can't change it. */
    viewOnly?: boolean;
    /** Other users with the board open (a board only). */
    others?: PresenceUser[];
    /** Connection status and unanswered op count (a board only). */
    sync?: { status: SyncStatus; pending: number };
  } = $props();

  const DOT: Record<SyncStatus, [string, string]> = {
    live: ["●", "live"],
    connecting: ["◌", "connecting"],
    reconnecting: ["◌", "reconnecting"],
    offline: ["○", "offline"],
  };
</script>

<header>
  <span class="brand">
    <strong class:short={title}>VWKanban</strong>{#if title}<span class="short">{" / "}</span><span
        data-testid="board-title"
      >
        {title}
      </span>{/if}
  </span>
  <span class="mode">
    <span data-testid="mode">-- {mode.toUpperCase()} --</span>{#if pending}<span
        class="pending"
        data-testid="pending"
      >
        {pending}
      </span>{/if}
  </span>
  {#if viewOnly}<span class="view-only" data-testid="view-only">view only</span>{/if}
  {#if others}
    <ul class="presence" data-testid="presence" aria-label="Also on this board">
      {#each others as u (u.user_id)}
        <li
          title={u.username}
          aria-label={u.username}
          style:background={tagColor(u.username)}
          style:color={tagTextColor(u.username)}
        >
          {u.username[0].toUpperCase()}
        </li>
      {/each}
    </ul>
  {/if}
  {#if sync}
    <span
      class="sync {sync.status}"
      data-testid="sync"
      data-state={sync.status}
      data-pending={sync.pending}
      title={sync.pending ? `${sync.pending} change(s) not saved yet` : ""}
    >
      {DOT[sync.status][0]}
      {DOT[sync.status][1]}
    </span>
  {/if}
  <span class="hint"><kbd>?</kbd><span class="word">{" help"}</span></span>
  <span class="user" data-testid="username">{username}</span>
</header>

<style>
  header {
    display: flex;
    gap: 2rem;
    align-items: center;
    padding: 0.75rem 1rem;
    border-bottom: 2px solid var(--border);
    background: var(--surface);
  }
  .brand {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .mode {
    flex: 1;
    text-align: center;
    white-space: nowrap;
  }
  .pending {
    margin-left: 1rem;
    font-weight: bold;
  }
  .presence {
    display: flex;
    gap: 0.3rem;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .presence li {
    width: 1.6rem;
    height: 1.6rem;
    line-height: 1.6rem;
    text-align: center;
    border: 2px solid var(--border);
    border-radius: 50%;
    font-weight: bold;
  }
  .sync {
    white-space: nowrap;
  }
  .sync.live {
    color: var(--sync-live);
  }
  .sync.reconnecting,
  .sync.connecting {
    color: var(--sync-wait);
  }
  .sync.offline {
    color: var(--error);
  }
  .view-only {
    color: var(--muted);
    white-space: nowrap;
  }
  .hint {
    color: var(--muted);
    white-space: nowrap;
  }
  kbd {
    font: inherit;
    border: 1px solid var(--border-soft);
    padding: 0 0.3rem;
  }
  /* A phone: the board's name, the mode and the sync state come first. */
  @media (max-width: 40rem) {
    header {
      gap: 0.75rem;
    }
    .brand {
      flex: 1;
    }
    .mode {
      flex: none;
    }
    .short,
    .word,
    .user {
      display: none;
    }
  }
</style>

<script lang="ts">
  // Agent tokens (dashboard `T`, design §3.8): personal tokens an AI agent uses to reach
  // the MCP endpoint as you. `a` creates one (its name, then your password) and shows it once, with the
  // command that connects Claude Code; `y` copies that command; `d` revokes (confirmed).
  // Keys come from the "tokens" mode in keymap.ts; the prompt and confirm stack on top.
  import Confirm from "./Confirm.svelte";
  import Prompt from "./Prompt.svelte";
  import {
    createToken,
    listTokens,
    mcpSetupCommand,
    revokeToken,
    type ApiToken,
  } from "../lib/api/auth";
  import { ApiError } from "../lib/api/client";
  import { writeClipboard } from "../lib/editor/clipboard";
  import { pushMode } from "../lib/keys/dispatch";
  import type { Action } from "../lib/keys/keymap";

  let { onclose, onloggedout }: { onclose: () => void; onloggedout: () => void } = $props();

  let tokens = $state<ApiToken[]>([]);
  let loaded = $state(false);
  let sel = $state(0);
  let message = $state("");
  // The token just created: its secret is shown until the overlay closes, never again.
  let fresh = $state<{ id: string; command: string } | null>(null);
  let sub = $state<
    | { kind: "add" }
    | { kind: "password"; name: string }
    | { kind: "revoke"; token: ApiToken }
    | null
  >(null);

  const selected = $derived<ApiToken | undefined>(tokens[sel]);

  function failure(e: unknown): string {
    if (e instanceof ApiError && e.status === 401) {
      onloggedout();
      return "";
    }
    return e instanceof ApiError ? e.message : "Something went wrong";
  }

  function day(iso: string | null): string {
    return iso ? iso.slice(0, 10) : "never";
  }

  async function load() {
    try {
      tokens = await listTokens();
      sel = Math.min(sel, Math.max(tokens.length - 1, 0));
    } catch (e) {
      message = failure(e);
    }
    loaded = true;
  }

  async function named(name: string): Promise<string | void> {
    if (!name.trim()) return "enter a name, e.g. laptop agent";
    sub = { kind: "password", name: name.trim() };
  }

  async function add(name: string, password: string): Promise<string | void> {
    if (!password) return "enter your password";
    try {
      const t = await createToken(name, password);
      sub = null;
      fresh = { id: t.id, command: mcpSetupCommand(location.origin, t.token) };
      await load();
      sel = Math.max(
        tokens.findIndex((x) => x.id === t.id),
        0,
      );
      message = "Copy it now (y): it won't be shown again";
    } catch (e) {
      return failure(e);
    }
  }

  async function revoke(t: ApiToken) {
    sub = null;
    try {
      await revokeToken(t.id);
      message = `${t.name} was revoked`;
      if (fresh?.id === t.id) fresh = null;
    } catch (e) {
      message = failure(e);
    }
    await load();
  }

  async function copy() {
    if (!fresh) {
      message = "a token is shown only when it is created (a)";
      return;
    }
    message = (await writeClipboard(fresh.command))
      ? "Copied; run it where your agent runs"
      : "Couldn't copy: select the command and copy it";
  }

  function onkey(action: Action) {
    message = "";
    switch (action) {
      case "down":
        sel = Math.min(sel + 1, tokens.length - 1);
        return;
      case "up":
        sel = Math.max(sel - 1, 0);
        return;
      case "create":
        sub = { kind: "add" };
        return;
      case "copy":
        void copy();
        return;
      case "delete":
        if (selected) sub = { kind: "revoke", token: selected };
        return;
      case "back":
        return onclose();
    }
  }

  $effect(() => pushMode("tokens", (a) => onkey(a)));

  load();
</script>

<div class="backdrop">
  <div class="dialog" role="dialog" aria-modal="true" aria-label="Agent tokens">
    <h2>Tokens for AI agents</h2>
    <p class="hint">
      An agent with a token can read and change your boards as you, through
      <code>{location.origin}/api/mcp</code>.
    </p>
    {#if fresh}
      <pre class="fresh" data-testid="token-command">{fresh.command}</pre>
    {/if}
    {#if loaded}
      {#if tokens.length === 0}
        <p class="empty">No tokens yet. Press <kbd>a</kbd> to create one.</p>
      {/if}
      <ul role="listbox" aria-label="Tokens">
        {#each tokens as t, i (t.id)}
          <li role="option" aria-selected={i === sel} data-token={t.name}>
            <span class="name">{t.name}</span>
            <span class="meta">made {day(t.created_at)} · used {day(t.last_used_at)}</span>
          </li>
        {/each}
      </ul>
    {/if}
    <p class="message" role="status">{message}</p>
    <p class="hint">j/k select · a create · y copy · d revoke · Esc close</p>
  </div>
</div>

{#if sub?.kind === "add"}
  <Prompt
    label="Token name (what is it for?)"
    maxlength={60}
    onsubmit={named}
    oncancel={() => (sub = null)}
  />
{:else if sub?.kind === "password"}
  {@const name = sub.name}
  <Prompt
    label="Your password"
    secret
    onsubmit={(password) => add(name, password)}
    oncancel={() => (sub = null)}
  />
{:else if sub?.kind === "revoke"}
  {@const t = sub.token}
  <Confirm
    message={`Revoke ${t.name}? Agents using it stop working.`}
    onyes={() => revoke(t)}
    onno={() => (sub = null)}
  />
{/if}

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    background: var(--backdrop);
    display: grid;
    place-items: start center;
    padding-top: 15vh;
  }
  .dialog {
    width: min(36rem, calc(100vw - 2rem));
    box-sizing: border-box;
    background: var(--surface);
    border: 2px solid var(--border);
    padding: 1rem 1.5rem 1.25rem;
  }
  h2 {
    margin: 0 0 0.75rem;
    font-size: 1.1rem;
  }
  .fresh {
    margin: 0.75rem 0;
    padding: 0.5rem 0.6rem;
    border: 2px solid var(--focus);
    white-space: pre-wrap;
    word-break: break-all;
    font-size: 0.85rem;
    user-select: all;
  }
  ul {
    margin: 0.5rem 0 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    justify-content: space-between;
    gap: 1rem;
    padding: 0.35rem 0.5rem;
    border: 2px solid transparent;
  }
  li[aria-selected="true"] {
    border-color: var(--selected);
  }
  .meta,
  .empty {
    color: var(--muted);
  }
  kbd {
    font: inherit;
    border: 1px solid var(--border-soft);
    padding: 0 0.3rem;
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

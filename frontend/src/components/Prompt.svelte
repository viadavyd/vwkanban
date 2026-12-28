<script lang="ts">
  // A plain-input prompt (plan §4.2: prompts are not vim). Enter saves, Esc/Ctrl+C cancels;
  // both go through the "prompt" mode of the key dispatcher.
  import { tick } from "svelte";
  import { pushMode } from "../lib/keys/dispatch";

  let {
    label,
    initial = "",
    maxlength,
    secret = false,
    warning = "",
    verb = "save",
    onsubmit,
    oncancel,
  }: {
    label: string;
    initial?: string;
    maxlength?: number;
    /** A password: not shown, and offered by password managers. */
    secret?: boolean;
    /** What happens on Enter, when it can't be taken back. */
    warning?: string;
    /** What Enter does, for the hint. */
    verb?: string;
    /** Returns an error message to show, or nothing on success. */
    onsubmit: (value: string) => Promise<string | void>;
    oncancel: () => void;
  } = $props();

  // svelte-ignore state_referenced_locally (the initial value is read once)
  let value = $state(initial);
  let error = $state("");
  let busy = $state(false);
  let input: HTMLInputElement | undefined = $state();

  async function submit() {
    if (busy) return;
    busy = true;
    error = (await onsubmit(value)) ?? "";
    busy = false;
    if (!error) return;
    await tick(); // it was disabled until now
    input?.focus();
    input?.select();
  }

  $effect(() =>
    pushMode("prompt", (action) => {
      if (action === "submit") submit();
      else if (action === "back") oncancel();
    }),
  );

  $effect(() => {
    input?.focus();
    input?.select();
  });
</script>

<div class="backdrop">
  <div class="dialog" role="dialog" aria-modal="true" aria-label={label}>
    {#if warning}<p class="warning">{warning}</p>{/if}
    <label>
      <span>{label}</span>
      <input
        bind:this={input}
        bind:value
        {maxlength}
        type={secret ? "password" : "text"}
        autocomplete={secret ? "current-password" : "off"}
        disabled={busy}
        spellcheck="false"
      />
    </label>
    <p class="error" role="alert">{error}</p>
    <p class="hint">Enter {verb} · Esc cancel</p>
  </div>
</div>

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    background: var(--backdrop);
    display: grid;
    place-items: start center;
    padding-top: 20vh;
  }
  .dialog {
    width: min(28rem, calc(100vw - 2rem));
    box-sizing: border-box;
    background: var(--surface);
    border: 2px solid var(--border);
    padding: 1.25rem 1.5rem;
  }
  label {
    display: flex;
    flex-direction: column;
    gap: 0.4rem;
  }
  input {
    font: inherit;
    padding: 0.5rem 0.6rem;
    border: 2px solid var(--border);
    background: var(--surface);
  }
  input:focus {
    outline: 3px solid var(--focus);
    outline-offset: 1px;
  }
  .warning {
    margin: 0 0 0.75rem;
    overflow-wrap: anywhere;
  }
  .error {
    min-height: 1.2em;
    margin: 0.5rem 0 0;
    color: var(--error);
    font-size: 0.9rem;
  }
  .hint {
    margin: 0.25rem 0 0;
    color: var(--muted);
    font-size: 0.85rem;
  }
</style>

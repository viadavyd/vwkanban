<script lang="ts">
  // Change password (dashboard `P`): three plain inputs. Tab moves between them (the
  // browser's own), Enter saves, Esc/Ctrl+C cancels, through the "password" mode.
  import { pushMode } from "../lib/keys/dispatch";
  import { checkPasswordForm } from "../lib/password";

  let {
    onsubmit,
    oncancel,
  }: {
    /** Returns an error message to show, or nothing on success. */
    onsubmit: (current: string, next: string) => Promise<string | void>;
    oncancel: () => void;
  } = $props();

  let current = $state("");
  let next = $state("");
  let repeat = $state("");
  let error = $state("");
  let busy = $state(false);
  let currentInput: HTMLInputElement | undefined = $state();
  let nextInput: HTMLInputElement | undefined = $state();
  let repeatInput: HTMLInputElement | undefined = $state();

  async function submit() {
    if (busy) return;
    const wrong = checkPasswordForm(current, next, repeat);
    if (wrong) {
      error = wrong.message;
      const input = { current: currentInput, next: nextInput, repeat: repeatInput }[wrong.field];
      input?.focus();
      input?.select();
      return;
    }
    busy = true;
    error = (await onsubmit(current, next)) ?? "";
    busy = false;
    if (error) {
      currentInput?.focus();
      currentInput?.select();
    }
  }

  $effect(() =>
    pushMode("password", (action) => {
      if (action === "submit") submit();
      else if (action === "back") oncancel();
    }),
  );

  $effect(() => currentInput?.focus());
</script>

<div class="backdrop">
  <div class="dialog" role="dialog" aria-modal="true" aria-label="Change password">
    <h2>Change password</h2>
    <label>
      <span>Current password</span>
      <input
        bind:this={currentInput}
        bind:value={current}
        type="password"
        autocomplete="current-password"
        readonly={busy}
      />
    </label>
    <label>
      <span>New password</span>
      <input
        bind:this={nextInput}
        bind:value={next}
        type="password"
        autocomplete="new-password"
        readonly={busy}
      />
    </label>
    <label>
      <span>Repeat new password</span>
      <input
        bind:this={repeatInput}
        bind:value={repeat}
        type="password"
        autocomplete="new-password"
        readonly={busy}
      />
    </label>
    <p class="error" role="alert">{error}</p>
    <p class="hint">Your other devices will be logged out and your agent tokens revoked.</p>
    <p class="hint">Tab next field · Enter save · Esc cancel</p>
  </div>
</div>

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
    width: min(28rem, calc(100vw - 2rem));
    box-sizing: border-box;
    background: var(--surface);
    border: 2px solid var(--border);
    padding: 1.25rem 1.5rem;
  }
  h2 {
    margin: 0 0 0.75rem;
    font-size: 1.1rem;
  }
  label {
    display: flex;
    flex-direction: column;
    gap: 0.4rem;
    margin-bottom: 0.75rem;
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

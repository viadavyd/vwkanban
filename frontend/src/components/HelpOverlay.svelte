<script lang="ts">
  // Rendered from keymap.ts (HELP_SECTIONS, helpRows), so help can't drift from the
  // real bindings.
  import { pushMode } from "../lib/keys/dispatch";
  import { HELP_SECTIONS, helpRows, MODE_LABEL, type HelpScreen } from "../lib/keys/keymap";

  let { mode, onclose }: { mode: HelpScreen; onclose: () => void } = $props();

  $effect(() => pushMode("help", () => onclose()));
</script>

<div class="backdrop">
  <div class="dialog" role="dialog" aria-modal="true" aria-label="Help">
    {#each HELP_SECTIONS[mode] as m (m)}
      <section data-help-section={m}>
        <h2>{MODE_LABEL[m]}</h2>
        <table>
          <tbody>
            {#each helpRows(m) as row (row.keys.join(" "))}
              <tr data-help-row>
                <td class="keys">
                  {#each row.keys as k, i (k)}{#if i > 0}
                      /
                    {/if}<kbd>{k}</kbd>{/each}
                </td>
                <td class="what">{row.help}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </section>
    {/each}
  </div>
</div>

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    background: var(--backdrop);
    display: grid;
    place-items: center;
    padding: 1rem;
  }
  .dialog {
    width: min(32rem, 100%);
    box-sizing: border-box;
    max-height: calc(100vh - 2rem);
    overflow: auto;
    background: var(--surface);
    border: 2px solid var(--border);
    padding: 1rem 1.5rem 1.5rem;
  }
  h2 {
    font-size: 1rem;
    margin: 0.75rem 0 0.5rem;
  }
  table {
    border-collapse: collapse;
    width: 100%;
  }
  td {
    padding: 0.2rem 0;
    vertical-align: top;
  }
  .keys {
    padding-right: 1.5rem;
    white-space: nowrap;
  }
  kbd {
    font: inherit;
    border: 1px solid var(--border-soft);
    padding: 0 0.3rem;
  }
</style>

<!-- The theme's text field: label above, the input, then the error (or the hint) the input is described by. -->
<script lang="ts">
  import type { HTMLInputAttributes } from "svelte/elements";

  type Props = HTMLInputAttributes & { label: string; hint?: string; error?: string };
  let { label, hint, error, ...rest }: Props = $props();
  const id = $props.id();
</script>

<div class="ui-field">
  <label class="ui-label" for={id}>{label}</label>
  <input {id} class="ui-input" aria-invalid={error ? true : undefined}
    aria-describedby={error || hint ? `${id}-note` : undefined} {...rest} />
  {#if error}
    <span id="{id}-note" class="ui-field__error">{error}</span>
  {:else if hint}
    <span id="{id}-note" class="ui-field__hint">{hint}</span>
  {/if}
</div>

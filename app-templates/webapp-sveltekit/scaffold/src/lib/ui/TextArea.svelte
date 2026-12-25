<!-- A multi-line field from the theme's `ui-field` and `ui-textarea` classes, shaped like TextField. -->
<script lang="ts">
  import type { HTMLTextareaAttributes } from "svelte/elements";

  type Props = HTMLTextareaAttributes & { label: string; hint?: string; error?: string };
  let { label, hint, error, ...rest }: Props = $props();
  const id = $props.id();
</script>

<div class="ui-field">
  <label class="ui-label" for={id}>{label}</label>
  <textarea {id} class="ui-textarea" aria-invalid={error ? true : undefined}
    aria-describedby={error || hint ? `${id}-note` : undefined} {...rest}></textarea>
  {#if error}
    <span id="{id}-note" class="ui-field__error">{error}</span>
  {:else if hint}
    <span id="{id}-note" class="ui-field__hint">{hint}</span>
  {/if}
</div>

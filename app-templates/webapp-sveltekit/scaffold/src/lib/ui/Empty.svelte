<!-- The theme's empty state: a title, a line of explanation and at most one action. -->
<script lang="ts">
  import type { Snippet } from "svelte";

  let { title, children, action }: { title: string; children?: Snippet; action?: Snippet } = $props();
</script>

<div class="ui-empty">
  <div class="ui-empty__title">{title}</div>
  {@render children?.()}
  {@render action?.()}
</div>

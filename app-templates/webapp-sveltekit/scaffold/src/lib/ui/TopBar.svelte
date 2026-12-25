<script lang="ts">
  import type { Snippet } from "svelte";

  let { brand, children }: { brand: string; children?: Snippet } = $props();
</script>

<header class="ui-topbar">
  <span class="ui-topbar__brand">{brand}</span>
  <div class="ui-topbar__actions">{@render children?.()}</div>
</header>

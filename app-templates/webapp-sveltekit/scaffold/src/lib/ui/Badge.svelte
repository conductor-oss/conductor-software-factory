<script lang="ts">
  import type { Snippet } from "svelte";

  let { tone, children }: { tone?: "primary" | "success" | "warning" | "danger"; children: Snippet } = $props();
</script>

<span class={tone ? `ui-badge ui-badge--${tone}` : "ui-badge"}>{@render children()}</span>

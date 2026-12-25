<!-- The theme's button (`ui-button` and its variants, sizes and loading state from components.css). -->
<script lang="ts">
  import type { Snippet } from "svelte";
  import type { HTMLButtonAttributes } from "svelte/elements";

  type Props = HTMLButtonAttributes & {
    variant?: "default" | "primary" | "secondary" | "ghost" | "danger";
    size?: "sm" | "md" | "lg";
    loading?: boolean;
    children: Snippet;
  };
  let { variant = "default", size = "md", loading = false, class: extra = "", children, ...rest }: Props = $props();
  const classes = $derived(
    ["ui-button", variant !== "default" && `ui-button--${variant}`, size !== "md" && `ui-button--${size}`,
      loading && "ui-button--loading", extra].filter(Boolean).join(" "),
  );
</script>

<button class={classes} aria-busy={loading || undefined} {...rest}>{@render children()}</button>

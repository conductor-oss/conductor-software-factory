<!-- The app shell: top bar, side nav, content. Light and dark come from the theme's tokens (the system setting, or
     data-theme="dark" on <html>). While a navigation loads, the content shows the theme's skeletons. -->
<script lang="ts">
  import "#lib/styles/tokens.css";
  import "#lib/styles/components.css";
  import "#lib/styles/app.css";
  import type { Snippet } from "svelte";
  import { navigating, page } from "$app/state";
  import { isCurrent } from "#lib/notes/nav";
  import { Skeleton, TopBar } from "#lib/ui";

  let { children }: { children: Snippet } = $props();
</script>

<a class="app-skip-link" href="#main">Skip to content</a>
<div class="ui-app ui-app--no-sidebar">
  <TopBar brand="Field Notes"><nav aria-label="Main"><a class="ui-nav__link" href="/notes" aria-current={isCurrent(page.url.pathname, "/notes") ? "page" : undefined}>Notes</a></nav></TopBar>
  <main id="main" class="ui-main" tabindex="-1">
    {#if navigating.to}
      <div class="ui-stack" aria-busy="true">
        <span class="app-visually-hidden" role="status">Loading…</span>
        <Skeleton width="40%" height={28} />
        <Skeleton height={44} />
        <Skeleton height={44} />
      </div>
    {:else}
      {@render children()}
    {/if}
  </main>
</div>

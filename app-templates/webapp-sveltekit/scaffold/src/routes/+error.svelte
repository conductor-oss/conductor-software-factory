<!-- The 404 page (an unknown path, or error(404) from a load), and the error state of every other failure. -->
<script lang="ts">
  import { page } from "$app/state";
  import { Empty } from "$lib/ui";

  const missing = $derived(page.status === 404);
</script>

<svelte:head><title>{missing ? "Page not found" : "Something went wrong"} · Notes</title></svelte:head>

<div role={missing ? undefined : "alert"}>
  <Empty title={missing ? "Page not found" : "Something went wrong"}>
    <p class="ui-muted">
      {missing ? "There is nothing at this address. It may have moved, or the link may be mistyped."
        : "The page could not be loaded. Try again in a moment."}
    </p>
    {#snippet action()}
      <a class="ui-button ui-button--primary" href="/notes">Go to notes</a>
    {/snippet}
  </Empty>
</div>

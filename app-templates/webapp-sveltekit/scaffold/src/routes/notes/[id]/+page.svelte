<script lang="ts">
  import { enhance } from "$app/forms";
  import { Badge, Button, Card } from "#lib/ui";
  import type { PageProps } from "./$types";

  let { data }: PageProps = $props();
  const note = $derived(data.note);
  const running = $derived(Boolean(note.workflowId) && !note.summary);
</script>

<svelte:head><title>{note.title} · Notes</title></svelte:head>

<header class="ui-page-header">
  <div>
    <p class="ui-small"><a href="/notes">Notes</a></p>
    <h1 class="ui-h1">{note.title}</h1>
  </div>
  {#if data.summariesEnabled}<form method="POST" action="?/summarize" {@attach enhance()}>
    <Button type="submit" variant="secondary" disabled={running}>{running ? "Summarising…" : "Summarise"}</Button>
  </form>{/if}
</header>

<div class="ui-stack">
  {#if data.summariesEnabled || note.summary}<Card>
    <h2 class="ui-h3">Summary</h2>
    {#if note.summary}
      <p>{note.summary}</p>
    {:else if running}
      <p class="ui-muted" role="status"><Badge tone="warning">Running</Badge> The summary is on its way; reload to see it.</p>
    {:else}
      <p class="ui-muted">No summary yet.</p>
    {/if}
  </Card>{/if}
  <Card>
    <h2 class="ui-h3">Note</h2>
    {#if note.body}<p class="app-prose">{note.body}</p>{:else}<p class="ui-muted">This note has no text.</p>{/if}
  </Card>
</div>

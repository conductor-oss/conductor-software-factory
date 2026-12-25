<script lang="ts">
  import { Badge, Empty } from "$lib/ui";
  import type { PageProps } from "./$types";

  let { data }: PageProps = $props();
  const when = (iso: string) => new Date(iso).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" });
</script>

<svelte:head><title>Notes</title></svelte:head>

<header class="ui-page-header ui-card ui-tone-inverse">
  <div>
    <p class="ui-eyebrow">Personal collection &nbsp; / &nbsp; Vol. 01</p>
    <h1 class="ui-h1">Notes</h1>
    <p class="ui-muted">Keep the details you want to come back to.</p>
  </div>
  <a class="ui-button ui-button--primary" href="/notes/new">New note</a>
</header>

{#if data.notes.length === 0}
  <Empty title="No notes yet">
    <p class="ui-muted">Try a place, a conversation, or an idea. Give it a title so you can find it again.</p>
  </Empty>
{:else}
  <table class="ui-table">
    <caption class="app-visually-hidden">Notes, newest first</caption>
    <thead>
      <tr><th scope="col">Title</th><th scope="col">Summary</th><th scope="col">Created</th></tr>
    </thead>
    <tbody>
      {#each data.notes as note (note.id)}
        <tr>
          <td><a href="/notes/{note.id}">{note.title}</a></td>
          <td>
            {#if note.summary}<Badge tone="success">Summarised</Badge>{:else}<Badge>None</Badge>{/if}
          </td>
          <td><time datetime={note.createdAt}>{when(note.createdAt)}</time></td>
        </tr>
      {/each}
    </tbody>
  </table>
{/if}

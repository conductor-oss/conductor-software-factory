<!-- The create form. It posts to the page's action, so it works before JavaScript loads (progressive enhancement);
     with JavaScript, {@attach enhance()} submits it in place and shows the pending state. -->
<script lang="ts">
  import { enhance } from "$app/forms";
  import NoteFields from "#lib/notes/NoteFields.svelte";
  import { Card } from "#lib/ui";
  import type { PageProps } from "./$types";

  let { form }: PageProps = $props();
  let submitting = $state(false);
</script>

<svelte:head><title>New note · Notes</title></svelte:head>

<header class="ui-page-header"><h1 class="ui-h1">New note</h1></header>
<Card>
  <form method="POST" class="ui-stack" {@attach enhance(() => {
    submitting = true;
    return async ({ update }) => {
      await update();
      submitting = false;
    };
  })}>
    <NoteFields errors={form?.errors} values={form?.values} {submitting} />
  </form>
</Card>

<!-- The list page: loading (skeletons), error (with a retry), empty (with one action) and the table. -->
<script setup lang="ts">
import type { Note } from "#shared/domain/notes";
import UiBadge from "~/components/ui/UiBadge.vue";
import UiButton from "~/components/ui/UiButton.vue";
import UiEmpty from "~/components/ui/UiEmpty.vue";
import UiSkeleton from "~/components/ui/UiSkeleton.vue";

useHead({ title: "Notes" });
const { data, status, refresh } = useFetch<{ notes: Note[] }>("/api/notes", { lazy: true });
const when = (iso: string) => new Date(iso).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" });
</script>

<template>
  <div>
    <header class="ui-page-header ui-card ui-tone-inverse">
      <div>
        <p class="ui-eyebrow">Personal collection &nbsp; / &nbsp; Vol. 01</p>
        <h1 class="ui-h1">Notes</h1>
        <p class="ui-muted">Keep the details you want to come back to.</p>
      </div>
      <NuxtLink class="ui-button ui-button--primary" to="/notes/new">New note</NuxtLink>
    </header>

    <div v-if="status === 'pending' || status === 'idle'" class="ui-stack" aria-busy="true">
      <span class="app-visually-hidden" role="status">Loading notes…</span>
      <UiSkeleton :height="44" />
      <UiSkeleton :height="44" />
      <UiSkeleton :height="44" />
    </div>
    <div v-else-if="status === 'error'" role="alert">
      <UiEmpty title="The notes could not be loaded">
        <p class="ui-muted">Try again in a moment.</p>
        <template #action><UiButton variant="primary" @click="refresh()">Try again</UiButton></template>
      </UiEmpty>
    </div>
    <UiEmpty v-else-if="!data?.notes.length" title="No notes yet">
      <p class="ui-muted">Try a place, a conversation, or an idea. Give it a title so you can find it again.</p>
    </UiEmpty>
    <table v-else class="ui-table">
      <caption class="app-visually-hidden">Notes, newest first</caption>
      <thead>
        <tr><th scope="col">Title</th><th scope="col">Summary</th><th scope="col">Created</th></tr>
      </thead>
      <tbody>
        <tr v-for="note in data.notes" :key="note.id">
          <td><NuxtLink :to="`/notes/${note.id}`">{{ note.title }}</NuxtLink></td>
          <td>
            <UiBadge v-if="note.summary" tone="success">Summarised</UiBadge>
            <UiBadge v-else>None</UiBadge>
          </td>
          <td><time :datetime="note.createdAt">{{ when(note.createdAt) }}</time></td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

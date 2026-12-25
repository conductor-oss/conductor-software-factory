<!-- The detail page. "Summarise" starts the note_summary workflow on Conductor; its worker writes the summary. -->
<script setup lang="ts">
import type { Note } from "#shared/domain/notes";
import UiBadge from "~/components/ui/UiBadge.vue";
import UiButton from "~/components/ui/UiButton.vue";
import UiCard from "~/components/ui/UiCard.vue";

const route = useRoute();
const id = String(route.params.id);
const { data: note, error, refresh } = await useFetch<Note>(`/api/notes/${encodeURIComponent(id)}`);
if (error.value) {
  throw createError({ statusCode: error.value.statusCode ?? 500, statusMessage: "Note not found", fatal: true });
}
useHead({ title: () => note.value?.title ?? "Note" });

const starting = ref(false);
const summariesEnabled = useState<boolean>("summariesEnabled");
const failure = ref("");
const running = computed(() => Boolean(note.value?.workflowId) && !note.value?.summary);

async function summarize() {
  starting.value = true;
  failure.value = "";
  try {
    await $fetch(`/api/notes/${encodeURIComponent(id)}/summarize`, { method: "POST" });
    await refresh();
  } catch {
    failure.value = "The summary could not be started. Try again in a moment.";
  } finally {
    starting.value = false;
  }
}
</script>

<template>
  <div v-if="note">
    <header class="ui-page-header">
      <div>
        <p class="ui-small"><NuxtLink to="/notes">Notes</NuxtLink></p>
        <h1 class="ui-h1">{{ note.title }}</h1>
      </div>
      <UiButton v-if="summariesEnabled" variant="secondary" :loading="starting" :disabled="running || starting" @click="summarize">
        {{ running ? "Summarising…" : "Summarise" }}
      </UiButton>
    </header>
    <p v-if="failure" role="alert" class="ui-field__error">{{ failure }}</p>
    <div class="ui-stack">
      <UiCard v-if="summariesEnabled || note.summary">
        <h2 class="ui-h3">Summary</h2>
        <p v-if="note.summary">{{ note.summary }}</p>
        <p v-else-if="running" class="ui-muted" role="status">
          <UiBadge tone="warning">Running</UiBadge> The summary is on its way; reload to see it.
        </p>
        <p v-else class="ui-muted">No summary yet.</p>
      </UiCard>
      <UiCard>
        <h2 class="ui-h3">Note</h2>
        <p v-if="note.body" class="app-prose">{{ note.body }}</p>
        <p v-else class="ui-muted">This note has no text.</p>
      </UiCard>
    </div>
  </div>
</template>

<!-- The create page: posts the form to POST /api/notes and goes to the new note; a refused note shows the server's
     field errors in the form. -->
<script setup lang="ts">
import type { FieldErrors, NewNote, Note } from "#shared/domain/notes";
import NoteForm from "~/components/notes/NoteForm.vue";
import UiCard from "~/components/ui/UiCard.vue";

useHead({ title: "New note" });
const errors = ref<FieldErrors>({});
const failure = ref("");
const submitting = ref(false);

async function save(note: NewNote) {
  submitting.value = true;
  errors.value = {};
  failure.value = "";
  try {
    const created = await $fetch<Note>("/api/notes", { method: "POST", body: note });
    await navigateTo(`/notes/${created.id}`);
  } catch (e) {
    const fields = (e as { data?: { error?: { fields?: FieldErrors } } }).data?.error?.fields;
    if (fields) errors.value = fields;
    else failure.value = "The note could not be saved. Try again in a moment.";
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div>
    <header class="ui-page-header"><h1 class="ui-h1">New note</h1></header>
    <UiCard>
      <p v-if="failure" role="alert" class="ui-field__error">{{ failure }}</p>
      <NoteForm :errors="errors" :submitting="submitting" @submit="save" />
    </UiCard>
  </div>
</template>

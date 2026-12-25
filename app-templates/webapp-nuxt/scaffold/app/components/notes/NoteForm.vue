<!-- The create form: checks the note with the domain's rules before sending (the server checks it again), shows
     each field's error next to the field, keeps what was typed and shows the pending state while it saves. -->
<script setup lang="ts">
import { computed, ref } from "vue";
import { BODY_MAX, TITLE_MAX, validateNewNote, type FieldErrors, type NewNote } from "#shared/domain/notes";
import UiButton from "~/components/ui/UiButton.vue";
import UiTextArea from "~/components/ui/UiTextArea.vue";
import UiTextField from "~/components/ui/UiTextField.vue";

const props = withDefaults(defineProps<{ errors?: FieldErrors; submitting?: boolean }>(), {
  errors: () => ({}),
  submitting: false,
});
const emit = defineEmits<{ submit: [note: NewNote] }>();

const title = ref("");
const body = ref("");
const local = ref<FieldErrors>({});
const shown = computed<FieldErrors>(() => ({ ...props.errors, ...local.value }));
const failed = computed(() => Object.keys(shown.value).length > 0);

function onSubmit() {
  const checked = validateNewNote({ title: title.value, body: body.value });
  local.value = checked.ok ? {} : checked.errors;
  if (checked.ok) emit("submit", checked.value);
}
</script>

<template>
  <form class="ui-stack" novalidate @submit.prevent="onSubmit">
    <p v-if="failed" role="alert" class="ui-field__error">Check the fields marked below.</p>
    <UiTextField v-model="title" label="Title" name="title" required :maxlength="TITLE_MAX" :error="shown.title"
      autocomplete="off" />
    <UiTextArea v-model="body" label="Note" name="body" :rows="8" :maxlength="BODY_MAX" :error="shown.body"
      :hint="`Optional, up to ${BODY_MAX.toLocaleString('en')} characters.`" />
    <div class="ui-row">
      <UiButton type="submit" variant="primary" :loading="submitting" :disabled="submitting">Save note</UiButton>
    </div>
  </form>
</template>

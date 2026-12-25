<!-- The theme's text field: label above, the input, then the error (or the hint) the input is described by. -->
<script setup lang="ts">
import { useId } from "vue";

defineOptions({ inheritAttrs: false });
defineProps<{ label: string; hint?: string; error?: string }>();
const model = defineModel<string>({ default: "" });
const id = useId();
</script>

<template>
  <div class="ui-field">
    <label class="ui-label" :for="id">{{ label }}</label>
    <input :id="id" v-model="model" class="ui-input" v-bind="$attrs" :aria-invalid="error ? true : undefined"
      :aria-describedby="error || hint ? `${id}-note` : undefined">
    <span v-if="error" :id="`${id}-note`" class="ui-field__error">{{ error }}</span>
    <span v-else-if="hint" :id="`${id}-note`" class="ui-field__hint">{{ hint }}</span>
  </div>
</template>

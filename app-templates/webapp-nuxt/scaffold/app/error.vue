<!-- The 404 page (an unknown path, or a note that does not exist) and the error state of every other failure. -->
<script setup lang="ts">
import type { NuxtError } from "#app";
import UiEmpty from "~/components/ui/UiEmpty.vue";

const props = defineProps<{ error: NuxtError }>();
const missing = computed(() => props.error.statusCode === 404);
useHead({ title: () => (missing.value ? "Page not found" : "Something went wrong") });
</script>

<template>
  <NuxtLayout>
    <div :role="missing ? undefined : 'alert'">
      <UiEmpty :title="missing ? 'Page not found' : 'Something went wrong'">
        <p class="ui-muted">
          {{ missing ? "There is nothing at this address. It may have moved, or the link may be mistyped."
            : "The page could not be loaded. Try again in a moment." }}
        </p>
        <template #action>
          <button class="ui-button ui-button--primary" type="button" @click="clearError({ redirect: '/notes' })">
            Go to notes
          </button>
        </template>
      </UiEmpty>
    </div>
  </NuxtLayout>
</template>

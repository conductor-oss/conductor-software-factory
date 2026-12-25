<!-- The theme's empty state: a title, a line of explanation (the default slot) and at most one action. -->
<script setup lang="ts">
defineProps<{ title: string }>();
</script>

<template>
  <div class="ui-empty">
    <div class="ui-empty__title">{{ title }}</div>
    <slot />
    <slot name="action" />
  </div>
</template>

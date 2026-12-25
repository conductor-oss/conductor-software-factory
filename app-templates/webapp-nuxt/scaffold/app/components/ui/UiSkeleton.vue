<script setup lang="ts">
withDefaults(defineProps<{ width?: string; height?: number }>(), { width: "100%", height: 12 });
</script>

<template>
  <div class="ui-skeleton" :style="{ width, height: `${height}px` }" aria-hidden="true" />
</template>

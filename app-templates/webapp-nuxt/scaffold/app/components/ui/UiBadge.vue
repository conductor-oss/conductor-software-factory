<script setup lang="ts">
defineProps<{ tone?: "primary" | "success" | "warning" | "danger" }>();
</script>

<template>
  <span :class="tone ? `ui-badge ui-badge--${tone}` : 'ui-badge'"><slot /></span>
</template>

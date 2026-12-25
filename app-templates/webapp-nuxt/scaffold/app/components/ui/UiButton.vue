<!-- The theme's button (`ui-button` and its variants, sizes and loading state from components.css). -->
<script setup lang="ts">
import { computed } from "vue";

const props = withDefaults(defineProps<{
  variant?: "default" | "primary" | "secondary" | "ghost" | "danger";
  size?: "sm" | "md" | "lg";
  loading?: boolean;
}>(), { variant: "default", size: "md", loading: false });

const classes = computed(() => [
  "ui-button",
  props.variant !== "default" && `ui-button--${props.variant}`,
  props.size !== "md" && `ui-button--${props.size}`,
  props.loading && "ui-button--loading",
]);
</script>

<template>
  <button :class="classes" :aria-busy="loading || undefined"><slot /></button>
</template>

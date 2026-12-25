<script setup lang="ts">
defineProps<{ brand: string }>();
</script>

<template>
  <header class="ui-topbar">
    <span class="ui-topbar__brand">{{ brand }}</span>
    <div class="ui-topbar__actions"><slot /></div>
  </header>
</template>

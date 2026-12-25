<script setup lang="ts">
// Every page names itself with useHead({ title }); the app's name follows it.
useHead({ titleTemplate: (title) => (title && title !== "Notes" ? `${title} · Notes` : "Notes") });
</script>

<template>
  <NuxtLayout>
    <NuxtPage />
  </NuxtLayout>
</template>

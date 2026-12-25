<!-- The theme's side nav (`ui-sidebar`, `ui-nav__link`) with NuxtLink; the current page carries aria-current. -->
<script setup lang="ts">
defineProps<{ links: { href: string; label: string }[]; current: (href: string) => boolean }>();
</script>

<template>
  <nav class="ui-sidebar" aria-label="Main">
    <NuxtLink v-for="link in links" :key="link.href" :to="link.href" class="ui-nav__link"
      :aria-current="current(link.href) ? 'page' : undefined">
      {{ link.label }}
    </NuxtLink>
  </nav>
</template>

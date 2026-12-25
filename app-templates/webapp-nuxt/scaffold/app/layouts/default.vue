<!-- The app shell: top bar, side nav, content. Light and dark come from the theme's tokens (the system setting, or
     data-theme="dark" on <html>). -->
<script setup lang="ts">
import UiTopBar from "~/components/ui/UiTopBar.vue";
import { isCurrent } from "~/utils/nav";

const route = useRoute();
</script>

<template>
  <div>
    <a class="app-skip-link" href="#main">Skip to content</a>
    <div class="ui-app ui-app--no-sidebar">
      <UiTopBar brand="Field Notes"><nav aria-label="Main"><NuxtLink class="ui-nav__link" to="/notes" :aria-current="isCurrent(route.path, '/notes') ? 'page' : undefined">Notes</NuxtLink></nav></UiTopBar>
      <main id="main" class="ui-main" tabindex="-1">
        <slot />
      </main>
    </div>
  </div>
</template>

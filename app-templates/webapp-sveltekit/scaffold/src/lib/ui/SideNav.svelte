<!-- The theme's side nav (`ui-sidebar`, `ui-nav__link`); the current page carries aria-current, which the theme styles. -->
<script lang="ts">
  let { links, current }: { links: { href: string; label: string }[]; current: (href: string) => boolean } = $props();
</script>

<nav class="ui-sidebar" aria-label="Main">
  {#each links as link (link.href)}
    <a class="ui-nav__link" href={link.href} aria-current={current(link.href) ? "page" : undefined}>{link.label}</a>
  {/each}
</nav>

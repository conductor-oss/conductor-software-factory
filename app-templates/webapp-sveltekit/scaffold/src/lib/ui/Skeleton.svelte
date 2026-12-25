<script lang="ts">
  let { width = "100%", height = 12 }: { width?: string; height?: number } = $props();
</script>

<div class="ui-skeleton" style:width style:height="{height}px" aria-hidden="true"></div>

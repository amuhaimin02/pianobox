<script lang="ts">
  import type { Snippet } from 'svelte'

  interface Props {
    extra?: Snippet
    children?: Snippet
  }

  let { extra, children }: Props = $props()
</script>

<div class="dialog-actions">
  {#if extra}<div class="dialog-extra">{@render extra()}</div>{/if}
  {@render children?.()}
</div>

<style>
.dialog-actions {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end;
  gap: .7rem;
}
.dialog-extra {
  display: flex; flex-wrap: wrap; align-items: center; gap: .5rem;
  margin-inline-end: auto;
}

@media (max-width: 700px) {
    .dialog-actions { display: grid; grid-template-columns: minmax(0, 1fr); }
    .dialog-extra { width: 100%; margin-inline-end: 0; }
    .dialog-actions > :global(button) { width: 100%; }
}
</style>

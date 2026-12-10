<script lang="ts">
  import type { Snippet } from 'svelte'
  import { Ellipsis } from '@lucide/svelte'
  import IconButton from './IconButton.svelte'
  import PopoverMenu from './PopoverMenu.svelte'

  interface Props {
    label: string
    primary?: Snippet
    children?: Snippet
  }

  let { label, primary, children }: Props = $props()
</script>

<div class="row-actions">
  {@render primary?.()}
  <PopoverMenu label={'Actions for ' + label}>
    {#snippet trigger({ id, open })}
      <IconButton label={'Actions for ' + label} aria-haspopup="menu"
                  aria-expanded={open} popovertarget={id}>
        <Ellipsis aria-hidden="true" />
      </IconButton>
    {/snippet}
    {#snippet content()}
      {@render children?.()}
    {/snippet}
  </PopoverMenu>
</div>

<style>
.row-actions { display: flex; flex: none; align-items: center; gap: .1rem; }
</style>

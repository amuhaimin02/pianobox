<script lang="ts">
  import { Search, X } from '@lucide/svelte'
  import IconButton from './IconButton.svelte'
  import { searchPlaceholder } from '../picker'

  interface Props {
    noun: string
    total: number
    value: string
  }

  let { noun, total, value = $bindable() }: Props = $props()
  const id = $props.id()
  const label = $derived(`Search ${noun}s`)
  const placeholder = $derived(searchPlaceholder(total, noun))

  $effect(() => {
    if (!total) value = ''
  })
</script>

<div class="list-search">
  <div class="list-search-field">
    <label class="sr-only" for={id}>{label}</label>
    <Search class="list-search-icon" aria-hidden="true" />
    <input id={id} bind:value type="search" autocomplete="off" {placeholder}>
    {#if value}
      <IconButton class="list-search-clear" label="Clear search" onclick={() => value = ''}>
        <X aria-hidden="true" />
      </IconButton>
    {/if}
  </div>
</div>

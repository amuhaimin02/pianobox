<script lang="ts" generics="T">
  import type { Snippet } from 'svelte'
  import { EMPTY_SEARCH } from '../copy.ts'
  import { filterPickerItems, searchPlaceholder } from '../picker'

  interface Props {
    items: T[]
    itemKey: (item: T) => string | number
    text: (item: T) => string
    active?: boolean
    noun?: string
    emptyMessage?: string
    item?: Snippet<[T]>
  }

  let {
    items, itemKey, text, active = true, noun = 'item',
    emptyMessage = EMPTY_SEARCH, item,
  }: Props = $props()
  let query = $state('')
  const id = $props.id()
  const label = $derived(`Search ${noun}s`)
  const placeholder = $derived(searchPlaceholder(items.length, noun))
  const filtered = $derived(filterPickerItems(items, query, text))

  $effect(() => {
    if (active) query = ''
  })
</script>

<div class="search-list">
  <label class="sr-only" for={id}>{label}</label>
  <input id={id} bind:value={query} type="search" autocomplete="off" {placeholder}
         onkeydown={event => { if (event.key === 'Enter') event.preventDefault() }}>
  {#if filtered.length}
    <ul class="list search-list-items">
      {#each filtered as entry (itemKey(entry))}
        {@render item?.(entry)}
      {/each}
    </ul>
  {:else}
    <p class="muted">{emptyMessage}</p>
  {/if}
</div>

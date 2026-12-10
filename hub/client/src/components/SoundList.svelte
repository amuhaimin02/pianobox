<script lang="ts" generics="T extends { id: number; name: string }">
  import type { Snippet } from 'svelte'
  import { Circle, CircleCheck, LoaderCircle, Pencil } from '@lucide/svelte'
  import ConfirmButton from './ConfirmButton.svelte'
  import IconButton from './IconButton.svelte'
  import RowActions from './RowActions.svelte'
  import SortList from './SortList.svelte'
  import { command, hub, write } from '../state.svelte.ts'
  import type { Kind, Selection } from '../types'

  interface Props {
    items: T[]
    kind: Exclude<Kind, ''>
    savedSelection?: Selection
    removeDescription: string
    removeDisabled?: (id: number) => boolean
    editDisabled?: boolean
    sortable?: boolean
    sortDisabled?: boolean
    onedit?: (item: T) => void
    details?: Snippet<[T]>
  }

  let {
    items, kind, savedSelection, removeDescription, removeDisabled,
    editDisabled, sortable, sortDisabled, onedit, details,
  }: Props = $props()
  const collection = $derived(`${kind}s` as 'libraries' | 'instruments' | 'presets' | 'tracks')
  const active = $derived(hub.status?.available
    ? (hub.status.active_kind === kind ? hub.status.active : undefined)
    : savedSelection?.kind === kind ? savedSelection.id : undefined)

  function select(entry: T) {
    if (active === entry.id || hub.status?.busy) return
    void command('/play', { kind, id: entry.id })
  }
  function isPending(id: number) {
    return Boolean(hub.status?.busy && hub.status.pending_kind === kind
      && hub.status.pending === id)
  }
</script>

<SortList {items} {active} kind={collection} selectable={!hub.status?.busy}
          {sortable} {sortDisabled} onselect={select}>
  {#snippet item(entry)}
    <div class="row-body">
      <strong>{entry.name}</strong>
      {@render details?.(entry)}
    </div>
    <RowActions label={entry.name}>
      {#snippet primary()}
        <IconButton class={isPending(entry.id) ? 'pending' : ''}
                    label={isPending(entry.id) ? 'Selecting ' + entry.name
                      : active === entry.id ? entry.name + ' is active' : 'Select ' + entry.name}
                    pressed={active === entry.id} disabled={!!hub.status?.busy}
                    onclick={() => select(entry)}>
          {#if isPending(entry.id)}
            <LoaderCircle class="spinner" aria-hidden="true" />
          {:else if active === entry.id}
            <CircleCheck aria-hidden="true" />
          {:else}
            <Circle aria-hidden="true" />
          {/if}
        </IconButton>
      {/snippet}
      <button type="button" role="menuitem" disabled={editDisabled} onclick={() => onedit?.(entry)}>
        <Pencil aria-hidden="true" />
        Edit
      </button>
      <ConfirmButton menuItem label="Remove" title={'Remove “' + entry.name + '”?'}
                     description={removeDescription}
                     disabled={active === entry.id || removeDisabled?.(entry.id)}
                     confirm={() => write('/' + collection + '/' + entry.id, {}, 'DELETE')} />
    </RowActions>
  {/snippet}
</SortList>

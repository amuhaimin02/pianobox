<script lang="ts">
  import { Plus } from '@lucide/svelte'
  import AnimatedHeight from '../../components/AnimatedHeight.svelte'
  import CardState from '../../components/CardState.svelte'
  import Imports from '../../components/Imports.svelte'
  import InstrumentDialog from '../../components/InstrumentDialog.svelte'
  import ListSearch from '../../components/ListSearch.svelte'
  import SoundList from '../../components/SoundList.svelte'
  import { filterPickerItems } from '../../picker'
  import { link } from '../../router.svelte.ts'
  import { createResource, watchError } from '../../state.svelte.ts'
  import type { Instrument, Library, Selection, SuggestGain } from '../../types'
  import SoundListCard from './SoundListCard.svelte'

  const data = createResource<{
    instruments: Instrument[]; usage: Record<number, string[]>; suggest_gains: Record<number, SuggestGain>
  }>('/instruments')
  const libraries = createResource<{ libraries: Library[] }>('/libraries?summary=1')
  const summary = createResource<{ selection: Selection }>('/live/summary')
  watchError(() => data.error)
  watchError(() => libraries.error)
  let query = $state('')
  const instruments = $derived(data.data?.instruments ?? [])
  const filteredInstruments = $derived(
    filterPickerItems(instruments, query, item => item.name + ' ' + libraryName(item.library)))
  let dialogOpen = $state(false)
  let editingItem = $state<Instrument>()

  function addInstrument() {
    editingItem = undefined
    dialogOpen = true
  }
  function editInstrument(item: Instrument) {
    editingItem = item
    dialogOpen = true
  }
  function usedBy(id: number) {
    return data.data?.usage[id]?.length ?? 0
  }
  function libraryName(id: string) {
    return libraries.data?.libraries.find(item => item.id === id)?.name ?? id
  }
</script>

<SoundListCard>
  {#snippet search()}
    <ListSearch bind:value={query} noun="instrument" total={instruments.length} />
  {/snippet}
  {#snippet actions()}
    <button class="primary" disabled={!data.data || !libraries.data} onclick={addInstrument}>
      <Plus class="button-icon" aria-hidden="true" />
      Add instrument
    </button>
  {/snippet}
  <Imports kind="library" />
  <AnimatedHeight class="list-body" enabled={!query.trim()}>
  {#if filteredInstruments.length}
    <SoundList items={filteredInstruments} kind="instrument"
               savedSelection={summary.data?.selection} removeDisabled={id => usedBy(id) > 0}
               sortDisabled={!!query.trim()}
               removeDescription="The sample archive stays on this device."
               onedit={editInstrument}>
      {#snippet details(entry)}
        {@const used = usedBy(entry.id)}
        {@const subtitle = libraryName(entry.library) +
          (used ? ' · In use by ' + used + ' preset' + (used === 1 ? '' : 's') : '')}
        <small class="instrument-archive">{subtitle}</small>
      {/snippet}
    </SoundList>
  {:else if data.data?.instruments.length}
    <CardState state="empty" message="No instruments match your search." />
  {:else if data.data}
    <CardState state="empty" message="No instruments yet. Add one from a sample archive.">
      {#if libraries.data && !libraries.data.libraries.length}
        <a href="/live?tab=samples" use:link>Add a sample archive</a>
      {/if}
    </CardState>
  {:else}
    <CardState state={data.error && !data.loading ? 'error' : 'loading'}
               message={data.error && !data.loading
                 ? 'Couldn’t load instruments.' : 'Loading instruments…'}
               retry={data.refresh} />
  {/if}
  </AnimatedHeight>
  <InstrumentDialog bind:open={dialogOpen}
                    libraries={libraries.data?.libraries ?? []}
                    instruments={data.data?.instruments ?? []}
                    instrument={editingItem} />
</SoundListCard>

<style>
.instrument-archive {
  display: block; min-width: 0; max-width: 100%; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap;
}
</style>

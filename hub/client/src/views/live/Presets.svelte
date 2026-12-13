<script lang="ts">
  import { Check, Plus } from '@lucide/svelte'
  import AnimatedHeight from '../../components/AnimatedHeight.svelte'
  import CardState from '../../components/CardState.svelte'
  import DialogActions from '../../components/DialogActions.svelte'
  import ListSearch from '../../components/ListSearch.svelte'
  import Modal from '../../components/Modal.svelte'
  import PresetDialog from '../../components/PresetDialog.svelte'
  import SoundList from '../../components/SoundList.svelte'
  import { presetInstrumentNames } from '../../format'
  import { filterPickerItems } from '../../picker'
  import { link } from '../../router.svelte.ts'
  import { createResource, watchError } from '../../state.svelte.ts'
  import type { Instrument, Preset, Selection } from '../../types'
  import SoundListCard from './SoundListCard.svelte'

  const data = createResource<{ presets: Preset[] }>('/presets')
  const instruments = createResource<{ instruments: Instrument[] }>('/instruments')
  const summary = createResource<{ selection: Selection }>('/live/summary')
  watchError(() => data.error)
  watchError(() => instruments.error)
  let query = $state('')
  const presets = $derived(data.data?.presets ?? [])
  const filteredPresets = $derived(filterPickerItems(
    presets, query, item => item.name + ' ' + presetInstrumentNames(item)))
  let dialogOpen = $state(false)
  let editingItem = $state<Preset>()
  let noInstrumentsOpen = $state(false)

  function edit(preset?: Preset) {
    editingItem = preset
    dialogOpen = true
  }
  function addPreset() {
    if (instruments.data && !instruments.data.instruments.length) {
      noInstrumentsOpen = true
      return
    }
    edit()
  }
</script>

<SoundListCard>
  {#snippet search()}
    <ListSearch bind:value={query} noun="preset" total={presets.length} />
  {/snippet}
  {#snippet actions()}
    <button class="primary" disabled={!instruments.data} onclick={addPreset}>
      <Plus class="button-icon" aria-hidden="true" />
      Add preset
    </button>
  {/snippet}
  <AnimatedHeight class="list-body" enabled={!query.trim()}>
  {#if filteredPresets.length}
    <SoundList items={filteredPresets} kind="preset"
               savedSelection={summary.data?.selection} editDisabled={!instruments.data}
               sortDisabled={!!query.trim()}
               removeDescription="Your instruments and sample archives won’t be deleted."
               onedit={edit}>
      {#snippet details(entry)}
        {#if presetInstrumentNames(entry)}
          <small class="preset-instruments">{presetInstrumentNames(entry)}</small>
        {/if}
      {/snippet}
    </SoundList>
  {:else if data.data?.presets.length}
    <CardState state="empty" message="No presets match your search." />
  {:else if data.data}
    <CardState state="empty"
               message={instruments.data && !instruments.data.instruments.length
                 ? 'No presets yet. Add an instrument first.'
                 : 'No presets yet. Add a preset to layer or split your instruments.'}>
      {#if instruments.data && !instruments.data.instruments.length}
        <a href="/live?tab=instruments" use:link>Add an instrument first</a>
      {/if}
    </CardState>
  {:else}
    <CardState state={data.error && !data.loading ? 'error' : 'loading'}
               message={data.error && !data.loading
                 ? 'Couldn’t load presets.' : 'Loading presets…'}
               retry={data.refresh} />
  {/if}
  </AnimatedHeight>
  <PresetDialog bind:open={dialogOpen}
                instruments={instruments.data?.instruments ?? []}
                preset={editingItem} />
  <Modal bind:open={noInstrumentsOpen} title="Add an instrument first"
         description="A preset layers or splits instruments, so you need at least one instrument before you can add a preset. Add an instrument in the Instruments tab, then try again.">
    <DialogActions>
      <button class="primary" type="button" onclick={() => noInstrumentsOpen = false}>
        <Check class="button-icon" aria-hidden="true" />
        Done
      </button>
    </DialogActions>
  </Modal>
</SoundListCard>

<style>
.preset-instruments {
  max-width: 100%; overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
}
</style>

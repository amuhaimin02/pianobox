<script lang="ts">
  import { Check, FolderOpen, Plus, Trash } from '@lucide/svelte'
  import AnimatedHeight from '../../components/AnimatedHeight.svelte'
  import CardState from '../../components/CardState.svelte'
  import ConfirmButton from '../../components/ConfirmButton.svelte'
  import DialogActions from '../../components/DialogActions.svelte'
  import IconButton from '../../components/IconButton.svelte'
  import Imports from '../../components/Imports.svelte'
  import InstrumentDialog from '../../components/InstrumentDialog.svelte'
  import ListSearch from '../../components/ListSearch.svelte'
  import Modal from '../../components/Modal.svelte'
  import RowActions from '../../components/RowActions.svelte'
  import SamplesDialog from '../../components/SamplesDialog.svelte'
  import SortList from '../../components/SortList.svelte'
  import { filterPickerItems } from '../../picker'
  import { createResource, watchError, write } from '../../state.svelte.ts'
  import type { Instrument, Library } from '../../types'
  import SoundListCard from './SoundListCard.svelte'

  const data = createResource<{ libraries: Library[] }>('/libraries?summary=1')
  const instruments = createResource<{ instruments: Instrument[] }>('/instruments')
  watchError(() => data.error)
  watchError(() => instruments.error)
  let query = $state('')
  const libraries = $derived(data.data?.libraries ?? [])
  const filteredLibraries = $derived(
    filterPickerItems(libraries, query, item => item.name))
  let initial = $state('')
  let initialPath = $state('')
  let add = $state(false)
  let importerOpen = $state(false)
  let samplesId = $state('')
  let samplesOpen = $state(false)
  let blocked = $state<Library>()
  let blockedOpen = $state(false)
  const browsed = $derived(data.data?.libraries.find(item => item.id === samplesId))

  function explainRemove(entry: Library) {
    blocked = entry
    blockedOpen = true
  }

  function choose(id: string, path = '') {
    initial = id
    initialPath = path
    add = true
  }
  function browse(entry: Library) {
    samplesId = entry.id
    samplesOpen = true
  }
  function chooseFile(path: string) {
    if (!browsed) return
    const id = browsed.id
    samplesOpen = false
    choose(id, path)
  }
</script>

<SoundListCard>
  {#snippet search()}
    <ListSearch bind:value={query} noun="sample archive" total={libraries.length} />
  {/snippet}
  {#snippet actions()}
    <button class="primary" disabled={!data.data} onclick={() => importerOpen = true}>
      <Plus class="button-icon" aria-hidden="true" />
      Add sample archive
    </button>
  {/snippet}
  <Imports kind="library" bind:open={importerOpen} />
  <AnimatedHeight class="list-body" enabled={!query.trim()}>
  {#if filteredLibraries.length}
    <SortList items={filteredLibraries} kind="libraries" sortDisabled={!!query.trim()}>
      {#snippet item(entry)}
        {@const files = entry.playable + entry.invalid}
        <div class="row-body">
          <strong>{entry.name}</strong>
          <small>{files} sounds · {entry.instruments} instrument{entry.instruments === 1 ? '' : 's'}</small>
        </div>
        <RowActions label={entry.name}>
          {#snippet primary()}
            {#if files}
              <IconButton label={'Browse samples in ' + entry.name} onclick={() => browse(entry)}>
                <FolderOpen aria-hidden="true" />
              </IconButton>
            {/if}
          {/snippet}
          {#if entry.instruments > 0}
            <button type="button" class="danger" role="menuitem" onclick={() => explainRemove(entry)}>
              <Trash class="button-icon" aria-hidden="true" />
              Remove
            </button>
          {:else}
            <ConfirmButton menuItem label="Remove"
                           title={'Remove “' + entry.name + '”?'}
                           description="Delete this sample archive and its files."
                           confirm={() => write('/libraries/' + entry.id, {}, 'DELETE')} />
          {/if}
        </RowActions>
      {/snippet}
    </SortList>
  {:else if data.data?.libraries.length}
    <CardState state="empty" message="No sample archives match your search." />
  {:else if data.data}
    <CardState state="empty" message="No sample archives yet. Add one to get started." />
  {:else}
    <CardState state={data.error && !data.loading ? 'error' : 'loading'}
               message={data.error && !data.loading
                 ? 'Couldn’t load sample archives.' : 'Loading sample archives…'}
               retry={data.refresh} />
  {/if}
  </AnimatedHeight>
  <SamplesDialog bind:open={samplesOpen} library={browsed}
                 instruments={instruments.data?.instruments ?? []} onchoose={chooseFile} />
  <InstrumentDialog bind:open={add} initial={initial} initialPath={initialPath}
                    libraries={data.data?.libraries ?? []}
                    instruments={instruments.data?.instruments ?? []} />
  <Modal bind:open={blockedOpen} title="Can't remove this sample archive yet"
         description={blocked
           ? '“' + blocked.name + '” is used by ' + blocked.instruments + ' instrument' +
             (blocked.instruments === 1 ? '' : 's') +
             '. Remove those instruments, or edit them to use a different sample archive, then try removing this archive again.'
           : undefined}>
    <DialogActions>
      <button class="primary" type="button" onclick={() => blockedOpen = false}>
        <Check class="button-icon" aria-hidden="true" />
        Done
      </button>
    </DialogActions>
  </Modal>
</SoundListCard>

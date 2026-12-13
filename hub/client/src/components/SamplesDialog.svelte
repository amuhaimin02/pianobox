<script lang="ts">
  import { untrack } from 'svelte'
  import { CircleCheck, LoaderCircle, Play, Square, TriangleExclamationPoint } from '@lucide/svelte'
  import AnimatedHeight from './AnimatedHeight.svelte'
  import { createResource } from '../state.svelte.ts'
  import { createSoundPreview } from '../soundPreview.svelte.ts'
  import IconButton from './IconButton.svelte'
  import Modal from './Modal.svelte'
  import SearchList from './SearchList.svelte'
  import type { Instrument, Library, SampleEntry, SoundPreview } from '../types'

  interface Props {
    library?: Library
    instruments: Instrument[]
    open?: boolean
    onchoose?: (path: string) => void
  }

  let { library, instruments, open = $bindable(false), onchoose }: Props = $props()
  let errorOpen = $state(false)
  let failing = $state<{ path: string; error?: string | null }>()
  const archive = createResource<{ entries: SampleEntry[] }>(() =>
    open && library ? '/libraries/' + library.id + '/entries' : '')
  const entries = $derived(archive.data?.entries ?? [])
  const usedPaths = $derived(new Set(instruments.filter(item =>
    item.library === library?.id).map(item => item.path)))
  const entryKey = (entry: { path: string }) => entry.path
  const entryText = (entry: { path: string }) => entry.path.replace(/\.sfz$/i, '')
  const preview = createSoundPreview()
  // Animate the loading-to-list growth once, then stop so that searching
  // through the samples does not trail every keystroke.
  let settled = $state(false)
  $effect(() => {
    if (archive.data && !settled) {
      const timer = setTimeout(() => { settled = true }, 350)
      return () => clearTimeout(timer)
    }
  })

  $effect(() => {
    if (!open) untrack(() => preview.stop())
  })

  function previewPayload(entry: SampleEntry): SoundPreview | undefined {
    if (!library || entry.error) return undefined
    const used = instruments.find(item => item.library === library.id && item.path === entry.path)
    return used
      ? { selection: { kind: 'instrument', id: used.id } }
      : { sample: { library: library.id, path: entry.path } }
  }

  function showError(entry: { path: string; error?: string | null }) {
    failing = entry
    errorOpen = true
  }
</script>

<Modal bind:open title="Samples">
  <AnimatedHeight enabled={!settled}>
  {#if archive.loading && !archive.data}
    <p class="muted" role="status">Loading samples…</p>
  {:else if archive.error && !archive.data}
    <p class="error" role="status">{archive.error}</p>
    <button type="button" onclick={() => void archive.refresh()}>Try again</button>
  {:else}
  <SearchList items={entries} itemKey={entryKey} text={entryText} active={open}
              noun="sample" emptyMessage="No samples match your search.">
    {#snippet item(entry)}
      {@const alreadyAdded = !entry.error && usedPaths.has(entry.path)}
      {@const payload = previewPayload(entry)}
      {@const key = 'sample:' + (library?.id ?? '') + '/' + entry.path}
      {@const state = payload ? preview.stateFor(key) : 'idle'}
      {@const loadingKey = preview.loadingKey()}
      <li class="row picker-item">
        <button type="button" class="picker-row" disabled={alreadyAdded}
                aria-label={entry.error ? 'Show error for ' + entryText(entry)
                  : alreadyAdded ? entryText(entry) + ' is already added'
                  : 'Add ' + entryText(entry) + ' as an instrument'}
                onclick={() => entry.error ? showError(entry) : onchoose?.(entry.path)}>
          <span class="row-body"><strong>{entryText(entry)}</strong></span>
          {#if entry.error}
            <TriangleExclamationPoint class="sample-error-icon" aria-hidden="true" />
          {:else if alreadyAdded}
            <CircleCheck aria-hidden="true" />
          {/if}
        </button>
        {#if payload}
          <IconButton class="preview-button"
                      label={(state === 'playing' ? 'Stop preview of ' : 'Preview ') + entryText(entry)}
                      pressed={state === 'playing'}
                      disabled={state !== 'playing' && loadingKey !== '' && loadingKey !== key}
                      onclick={() => preview.toggle(key, payload)}>
            {#if state === 'loading'}
              <LoaderCircle class="spinner" aria-hidden="true" />
            {:else if state === 'playing'}
              <Square aria-hidden="true" />
            {:else}
              <Play aria-hidden="true" />
            {/if}
          </IconButton>
        {/if}
      </li>
    {/snippet}
  </SearchList>
  {/if}
  </AnimatedHeight>
</Modal>
<Modal bind:open={errorOpen} title="This sample can’t be used" description={failing?.path}>
  <p class="error">{failing?.error}</p>
</Modal>

<style>
.picker-row > :global(.sample-error-icon) { color: var(--error); }
</style>

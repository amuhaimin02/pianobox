<script lang="ts">
  import { onDestroy, untrack } from 'svelte'
  import { Save } from '@lucide/svelte'
  import AnimatedHeight from './AnimatedHeight.svelte'
  import DialogActions from './DialogActions.svelte'
  import GainSlider from './GainSlider.svelte'
  import Modal from './Modal.svelte'
  import OctaveShift from './OctaveShift.svelte'
  import PickerField from './PickerField.svelte'
  import { clampGain } from '../format'
  import { link } from '../router.svelte.ts'
  import { createResource, inform, invalidate, problem, refreshStatus, request, write } from '../state.svelte.ts'
  import type { Instrument, Library, SampleEntry, SuggestGain } from '../types'

  interface Props {
    libraries: Library[]
    instruments: Instrument[]
    instrument?: Instrument
    initial?: string
    initialPath?: string
    open?: boolean
  }

  let {
    libraries, instruments, instrument, initial, initialPath, open = $bindable(false),
  }: Props = $props()
  let name = $state('')
  let library = $state('')
  let path = $state('')
  let gain = $state(0)
  let octaveShift = $state(0)
  let busy = $state(false)
  const editing = $derived(Boolean(instrument))

  const available = $derived(libraries.filter(archive =>
    archive.id === instrument?.library || archive.playable > archive.instruments))
  const archive = createResource<{ entries: SampleEntry[] }>(() =>
    open && library ? '/libraries/' + library + '/entries' : '')
  const usedPaths = $derived(new Set(instruments.filter(item =>
    item.library === library && item.id !== instrument?.id).map(item => item.path)))
  const entries = $derived(archive.data?.entries.filter(entry =>
    !entry.error && !usedPaths.has(entry.path)) ?? [])
  const sampleReady = $derived(entries.some(entry => entry.path === path))
  const archiveOptions = $derived(available.map(archive => ({
    value: archive.id, label: archive.name,
  })))
  const sampleOptions = $derived(entries.map(entry => ({
    value: entry.path, label: entry.path.replace(/\.sfz$/i, ''),
    preview: {
      sample: { library, path: entry.path, gain_db: gain, octave_shift: octaveShift },
    } as const,
  })))
  let suggesting = $state(false)
  let suggestionTimer: ReturnType<typeof setTimeout> | undefined
  let suggestionRevision = 0

  function stopSuggestionPoll() {
    if (suggestionTimer === undefined) return
    clearTimeout(suggestionTimer)
    suggestionTimer = undefined
  }
  function clearSuggestion() {
    suggestionRevision++
    stopSuggestionPoll()
    suggesting = false
  }

  function applySuggestion(job: SuggestGain) {
    const value = job.result == null ? NaN : Number(job.result)
    if (!Number.isFinite(value)) {
      suggesting = false
      inform(job.message || 'Couldn’t measure this sound. Try again.', true)
      return
    }
    gain = clampGain(value)
    suggesting = false
  }

  function pollSuggestion(id: string, revision: number) {
    stopSuggestionPoll()
    suggestionTimer = setTimeout(async () => {
      suggestionTimer = undefined
      try {
        const job = await request<SuggestGain>('/suggest_gains/' + id)
        if (revision !== suggestionRevision || !open) return
        if (job.status === 'queued' || job.status === 'running') {
          pollSuggestion(id, revision)
        } else if (job.status === 'done') {
          applySuggestion(job)
        } else {
          suggesting = false
          inform(job.message || 'Couldn’t measure this sound. Try again.', true)
        }
      } catch (error) {
        if (revision === suggestionRevision && open) {
          suggesting = false
          problem(error)
        }
      }
    }, 500)
  }

  function chooseArchive(value: string | number) {
    library = String(value)
    path = ''
    clearSuggestion()
  }

  function chooseSample(value: string | number) {
    path = String(value)
    clearSuggestion()
  }

  $effect(() => {
    const isOpen = open
    if (!isOpen) {
      clearSuggestion()
      return
    }
    untrack(() => {
      clearSuggestion()
      if (instrument) {
        name = instrument.name
        library = instrument.library
        path = instrument.path
        gain = clampGain(instrument.gain_db)
        octaveShift = instrument.octave_shift ?? 0
        return
      }
      library = available.some(archive => archive.id === initial)
        ? initial ?? '' : available[0]?.id ?? ''
      path = library === initial ? initialPath ?? '' : ''
      name = ''
      gain = 0
      octaveShift = 0
    })
  })

  onDestroy(clearSuggestion)

  $effect(() => {
    if (!archive.data) return
    const items = entries
    untrack(() => {
      if (!items.some(entry => entry.path === path)) path = items[0]?.path ?? ''
    })
  })

  async function save() {
    if (!name.trim() || !sampleReady || suggesting) return
    busy = true
    try {
      await write(instrument ? '/instruments/' + instrument.id : '/instruments',
        { name: name.trim(), library, path, gain_db: gain, octave_shift: octaveShift },
        instrument ? 'PATCH' : 'POST')
      open = false
      inform(instrument ? 'Instrument saved.' : 'Instrument added.')
      invalidate()
      await refreshStatus()
    } catch (error) {
      problem(error)
    } finally {
      busy = false
    }
  }

  async function suggestGain() {
    if (!sampleReady || suggesting) return
    clearSuggestion()
    suggesting = true
    const revision = suggestionRevision
    try {
      const job = await write<SuggestGain>(
        instrument ? '/instruments/' + instrument.id + '/suggest_gain' : '/suggest_gains',
        instrument ? {} : { library, path })
      if (revision !== suggestionRevision || !open) return
      if (job.status === 'queued' || job.status === 'running') pollSuggestion(job.id, revision)
      else if (job.status === 'done') applySuggestion(job)
      else {
        suggesting = false
        inform(job.message || 'Couldn’t measure this sound. Try again.', true)
      }
    } catch (error) {
      if (revision === suggestionRevision && open) {
        suggesting = false
        problem(error)
      }
    }
  }
</script>

<Modal bind:open title={editing ? 'Edit instrument' : 'Add instrument'} {busy}>
  {#if available.length || editing}
    <form class="stack" onsubmit={(event) => { event.preventDefault(); void save() }}>
      <label>Name<input bind:value={name} maxlength="120" required></label>
      <PickerField label="Sample archive" value={library} options={archiveOptions}
                   disabled={suggesting} noun="sample archive"
                   emptyMessage="No sample archives match your search."
                   onchange={chooseArchive} />
      <PickerField label="Sample" value={path} options={sampleOptions}
                   disabled={suggesting || !archive.data} noun="sample"
                   emptyMessage="No samples match your search."
                   onchange={chooseSample} />
      <AnimatedHeight>
      {#if archive.loading && !archive.data}
        <p class="muted" role="status">Loading samples…</p>
      {:else if archive.error}
        <p class="error" role="status">{archive.error}</p>
        <button type="button" onclick={() => void archive.refresh()}>Try again</button>
      {/if}
      </AnimatedHeight>
      <GainSlider label="Pre-gain" bind:value={gain} disabled={suggesting}
                  {suggesting} suggestDisabled={busy || !sampleReady}
                  onsuggest={suggestGain} />
      <p class="card-note">Makes this sound louder or quieter. Suggest measures loudness and
        applies the correction.</p>
      <OctaveShift value={octaveShift} disabled={busy} onchange={value => octaveShift = value} />
      <DialogActions>
        <button class="primary" disabled={busy || suggesting || !name.trim() || !sampleReady}>
          <Save class="button-icon" aria-hidden="true" />
          Save instrument
        </button>
      </DialogActions>
    </form>
  {:else}
    <div class="stack">
      <p>Every available sample is already in use.</p>
      <a href="/live?tab=samples" use:link onclick={() => open = false}>Open sample archives</a>
    </div>
  {/if}
</Modal>

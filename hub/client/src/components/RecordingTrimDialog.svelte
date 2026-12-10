<script lang="ts">
  import { onDestroy, untrack } from 'svelte'
  import { LoaderCircle, Pause, Play, Scissors, SkipBack, SkipForward } from '@lucide/svelte'
  import DialogActions from './DialogActions.svelte'
  import Modal from './Modal.svelte'
  import TrackPad from './TrackPad.svelte'
  import { createPlayhead, seekPlayback } from '../playhead.svelte.ts'
  import { useScrub } from '../scrub'
  import {
    createResource, hub, inform, invalidate, problem, refreshStatus, write,
  } from '../state.svelte.ts'
  import {
    clampTrimPosition, initialTrimRange, moveTrimEdge,
    normalizeTrimRange, trimLength, trimRangeValid, trimTime,
  } from '../trim'
  import { decodePeaks } from '../waveform'
  import type { TrimRange } from '../trim'
  import type { Recording, RecordingPeaks, RecordingPlayback } from '../types'

  interface Props {
    open?: boolean
    recording?: Recording
  }

  let { open = $bindable(false), recording }: Props = $props()

  const peaksPath = $derived(open && recording ? '/recordings/' + recording.id + '/peaks' : '')
  const data = createResource<RecordingPeaks>(() => peaksPath)
  const peaks = $derived(decodePeaks(data.data?.peaks))
  const total = $derived(data.data?.duration ?? recording?.duration ?? 0)
  const playback = $derived(hub.status?.recording_playback)
  const position = createPlayhead(() => playback)
  let range = $state<TrimRange>({ start: 0, end: 0 })
  let cursor = $state(0)
  let previewActive = $state(false)
  let previewSession = $state<string>()
  let loadingPreview = $state(false)
  let busy = $state(false)
  let error = $state('')
  let previewToken = 0
  let openedFor = ''

  const playhead = $derived(previewActive ? position.position : cursor)
  const canPreview = $derived(Boolean(
    recording?.selection_available && hub.status?.available
    && peaks.length && trimRangeValid(range)))
  const canTrim = $derived(peaks.length > 0 && trimRangeValid(range))

  async function pausePlayback(paused: boolean, session?: string) {
    if (!previewActive) return
    await write('/recordings/pause', { paused, session })
    await refreshStatus()
  }

  async function seekPreview(target: number, session = previewSession) {
    if (!previewActive) return
    if (target < range.start || target >= range.end) {
      await stopPreview(false)
      cursor = clampTrimPosition(target, total)
      return
    }
    await seekPlayback('/recordings/seek', target, session)
  }

  const scrub = useScrub(() => (previewActive && playback?.session === previewSession ? playback : undefined),
                         pausePlayback, seekPreview, problem)

  async function waitUntilReady(id: string, token: number, session?: string) {
    for (let attempt = 0; attempt < 80; attempt++) {
      await refreshStatus()
      if (token !== previewToken) return false
      if (hub.status?.available === false) {
        throw new Error('Audio is offline. Check the output in Settings.')
      }
      const current = hub.status?.recording_playback
      if (current?.id === id && (session === undefined || current.session === session)) {
        if (current.error) throw new Error(current.error)
        if (!current.loading) return current
      }
      await new Promise(resolve => setTimeout(resolve, 100))
    }
    throw new Error('The recording couldn’t be prepared.')
  }

  async function startPreview() {
    const item = recording
    if (!item || !canPreview) return
    const token = ++previewToken
    previewActive = true
    loadingPreview = true
    error = ''
    try {
      const current = hub.status?.recording_playback
      let session = current?.session
      if (!current || current.id !== item.id || current.finished
          || (!current.playing && !current.paused && !current.loading)) {
        const result = await write<{ recording_playback?: RecordingPlayback }>(
          '/recordings/' + item.id + '/play')
        session = result.recording_playback?.session
      }
      if (token !== previewToken) {
        if (session) await write('/recordings/stop-play', { session }).catch(() => {})
        return
      }
      previewSession = session
      const ready = await waitUntilReady(item.id, token, session)
      if (!ready || token !== previewToken) return
      session = previewSession = ready.session
      await write('/recordings/pause', { paused: true, session })
      if (token !== previewToken) return
      await write('/recordings/seek', { position: range.start, session })
      if (token !== previewToken) return
      await write('/recordings/marks', { a: range.start, b: range.end, session })
      if (token !== previewToken) return
      await write('/recordings/pause', { paused: false, session })
      await refreshStatus()
      if (token === previewToken) cursor = range.start
    } catch (failure) {
      if (token === previewToken) {
        const message = failure instanceof Error ? failure.message : 'The preview couldn’t start.'
        await stopPreview()
        error = message
      }
    } finally {
      if (token === previewToken) loadingPreview = false
    }
  }

  async function stopPreview(keepCursor = true) {
    previewToken++
    const active = previewActive
    const session = previewSession
    const current = position.position
    previewActive = false
    previewSession = undefined
    loadingPreview = false
    if (keepCursor && active) cursor = clampTrimPosition(current, total)
    if (!active || (!session && playback?.id !== recording?.id)) return
    try {
      await write('/recordings/stop-play', { session })
      await refreshStatus()
    } catch {
      // Audio may already be offline or stopped elsewhere.
    }
  }

  function togglePreview() {
    if (loadingPreview) return
    if (previewActive) void stopPreview()
    else void startPreview()
  }

  async function updateMarks() {
    if (!previewActive) return
    try {
      await write('/recordings/marks', { a: range.start, b: range.end, session: previewSession })
      await refreshStatus()
    } catch (failure) {
      problem(failure)
    }
  }

  function mark(edge: 'start' | 'end') {
    range = moveTrimEdge(range, edge, playhead, total)
    void updateMarks()
  }

  function seekTo(target: number) {
    cursor = clampTrimPosition(target, total)
    if (previewActive) void seekPreview(cursor).catch(problem)
  }

  function endScrub(target: number | null) {
    if (target === null) {
      void scrub.cancel()
      return
    }
    cursor = clampTrimPosition(target, total)
    void scrub.finish(cursor)
  }

  async function createCopy() {
    const item = recording
    if (!item || !canTrim) return
    const normalized = normalizeTrimRange(range, total)
    busy = true
    error = ''
    try {
      await stopPreview()
      const result = await write<{ id: string; name: string }>(
        '/recordings/' + item.id + '/trim', normalized)
      const name = result.name || 'Trimmed recording'
      open = false
      invalidate()
      inform('Saved a copy named “' + name + '”.')
    } catch (failure) {
      problem(failure)
      error = failure instanceof Error ? failure.message : 'The trimmed copy couldn’t be created.'
    } finally {
      busy = false
    }
  }

  $effect(() => {
    if (!open) {
      openedFor = ''
      if (previewActive) untrack(() => { void stopPreview() })
      return
    }
    const item = recording
    if (!item || openedFor === item.id) return
    openedFor = item.id
    range = initialTrimRange(item.duration)
    cursor = 0
    error = ''
    previewActive = false
    loadingPreview = false
    previewToken++
  })

  $effect(() => {
    const duration = total
    if (!open || !(duration > 0)) return
    if (range.start > duration || range.end > duration) {
      range = normalizeTrimRange(range, duration)
    }
  })

  $effect(() => {
    const current = playback
    if (!previewActive || loadingPreview) return
    if (!current?.id || current.id !== recording?.id || current.session !== previewSession) {
      previewActive = false
      previewSession = undefined
    }
  })

  onDestroy(() => { void stopPreview(false) })
</script>

<Modal bind:open title="Trim recording" {busy}
       description="Create a copy of the marked range. The original recording stays unchanged.">
  {#if recording}
    <div class="trim-source">
      <strong>{recording.name}</strong>
      <small>{trimTime(total)} · {recording.sound || 'No sound saved'}</small>
    </div>

    {#if data.loading && !peaks.length}
      <p class="muted trim-hint" role="status">Loading the waveform…</p>
    {/if}

    <TrackPad duration={total} position={playhead}
              a={range.start} b={range.end} peaks={peaks} peakRate={data.data?.per_second}
              sourceKey={recording.id}
              disabled={!peaks.length || busy || loadingPreview}
              label="Trim position" onseek={seekTo}
              onscrubStart={scrub.start} onscrubEnd={endScrub} />

    <div class="trim-readout" aria-live="polite">
      <div><span>Start</span><strong>{trimTime(range.start)}</strong></div>
      <div><span>End</span><strong>{trimTime(range.end)}</strong></div>
      <div><span>Length</span><strong>{trimTime(trimLength(range))}</strong></div>
    </div>

    <div class="trim-buttons">
      <button type="button" disabled={!peaks.length || busy || loadingPreview}
              onclick={() => mark('start')}>
        <SkipBack class="button-icon" aria-hidden="true" />
        Mark start
      </button>
      <button type="button" disabled={!peaks.length || busy || loadingPreview}
              onclick={() => mark('end')}>
        <SkipForward class="button-icon" aria-hidden="true" />
        Mark end
      </button>
      <button type="button" class="trim-preview" disabled={!canPreview || busy || loadingPreview}
              onclick={togglePreview}>
        {#if loadingPreview}
          <LoaderCircle class="button-icon spinner" aria-hidden="true" />
          Preparing…
        {:else if previewActive}
          <Pause class="button-icon" aria-hidden="true" />
          Stop preview
        {:else}
          <Play class="button-icon" aria-hidden="true" />
          Preview range
        {/if}
      </button>
    </div>

    <p class="muted trim-hint">
      Move the playhead, then mark the start and end. Preview repeats the selected range.
    </p>

    {#if !recording.selection_available}
      <p class="muted" role="status">
        Preview needs this take’s instrument. You can still create the trimmed copy.
      </p>
    {/if}
    {#if data.error && !data.loading}
      <p class="error" role="status">{data.error}</p>
    {/if}
    {#if error}
      <p class="error" role="status">{error}</p>
    {/if}

    <DialogActions>
      <button type="button" disabled={busy} onclick={() => open = false}>Cancel</button>
      <button class="primary" disabled={!canTrim || busy} onclick={createCopy}>
        {#if busy}
          <LoaderCircle class="button-icon spinner" aria-hidden="true" />
          Creating…
        {:else}
          <Scissors class="button-icon" aria-hidden="true" />
          Create copy
        {/if}
      </button>
    </DialogActions>
  {:else}
    <p class="muted" role="status">No recording selected.</p>
    <DialogActions>
      <button type="button" onclick={() => open = false}>Close</button>
    </DialogActions>
  {/if}
</Modal>

<style>
  .trim-source { display: grid; gap: .15rem; min-width: 0; }
  .trim-source strong { overflow-wrap: anywhere; }
  .trim-source small { font-variant-numeric: tabular-nums; }
  .trim-readout {
    display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .5rem;
  }
  .trim-readout > div {
    display: grid; gap: .1rem; min-width: 0; padding: .5rem .65rem;
    border-radius: var(--radius-sm); background: var(--surface-hover);
  }
  .trim-readout span {
    color: var(--muted); font-size: .72rem; font-weight: var(--weight-bold);
    letter-spacing: .08em; text-transform: uppercase;
  }
  .trim-readout strong {
    overflow: hidden; font-variant-numeric: tabular-nums; text-overflow: ellipsis;
  }
  .trim-buttons {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem;
  }
  .trim-buttons button { width: 100%; }
  .trim-buttons .trim-preview { grid-column: 1 / -1; }
  .trim-hint { font-size: .86rem; line-height: 1.4; }

  @media (min-width: 560px) {
    .trim-buttons { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    .trim-buttons .trim-preview { grid-column: auto; }
  }
</style>

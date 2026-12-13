<script lang="ts">
  import { onDestroy, onMount } from 'svelte'
  import { fade } from 'svelte/transition'
  import { MOTION, motion } from '../motion.ts'
  import { LetterA, LetterB, Pencil, Play, Plus, Repeat1, Repeat2, RepeatOff, Save, Shuffle, Square, X } from '@lucide/svelte'
  import AnimatedHeight from '../components/AnimatedHeight.svelte'
  import ConfirmButton from '../components/ConfirmButton.svelte'
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import DialogActions from '../components/DialogActions.svelte'
  import IconButton from '../components/IconButton.svelte'
  import Imports from '../components/Imports.svelte'
  import ListSearch from '../components/ListSearch.svelte'
  import NowPlaying from '../components/NowPlaying.svelte'
  import Modal from '../components/Modal.svelte'
  import NumberStepper from '../components/NumberStepper.svelte'
  import PlaybackTransport from '../components/PlaybackTransport.svelte'
  import VolumeField from '../components/VolumeField.svelte'
  import RowActions from '../components/RowActions.svelte'
  import SortList from '../components/SortList.svelte'
  import TrackPad from '../components/TrackPad.svelte'
  import { duration, shortDuration, size, speedLabel } from '../format'
  import { filterPickerItems } from '../picker'
  import { createPlayhead, seekPlayback, useSeek } from '../playhead.svelte.ts'
  import { useScrub } from '../scrub'
  import {
    createResource, hub, inform, invalidate, problem, refreshStatus, watchError, write,
  } from '../state.svelte.ts'
  import { decodePeaks } from '../waveform'
  import type { Track, TrackPeaks, TrackSettings } from '../types'

  const data = createResource<{ tracks: Track[]; settings: TrackSettings }>('/tracks')
  watchError(() => data.error)
  let query = $state('')
  const tracks = $derived(data.data?.tracks ?? [])
  const filteredTracks = $derived(
    filterPickerItems(tracks, query, item => item.name))
  const current = $derived(hub.status?.track)
  const position = createPlayhead(() => current)
  const seek = useSeek('/tracks/seek')
  async function pauseTrack(paused: boolean, session?: string) {
    await write('/tracks/pause', { paused, session })
    await refreshStatus()
  }
  const scrub = useScrub(() => current, pauseTrack,
    (target, session) => seekPlayback('/tracks/seek', target, session), problem)
  function endScrub(target: number | null) {
    if (target === null) void scrub.cancel()
    else void scrub.finish(target)
  }
  const title = $derived(data.data?.tracks.find(item => item.id === (current?.pending || current?.id))?.name)
  let importerOpen = $state(false)
  let busy = $state(false)
  let actionBusy = $state(false)
  let open = $state(false)
  let draft = $state<Track>()
  const activeId = $derived(current?.pending || current?.id || '')
  const peaksPath = $derived(activeId ? '/tracks/' + activeId + '/peaks' : '')
  const peakData = createResource<TrackPeaks>(() => peaksPath)
  const peaks = $derived(decodePeaks(peakData.data?.peaks))
  const peakRate = $derived(peakData.data?.per_second || 20)
  const speed = $derived(current?.speed ?? 1)
  let speedDraft = $state<number>()
  const shownSpeed = $derived(speedDraft ?? speed)
  const speedDisabled = $derived(!hub.status?.available || !activeId || current?.loading)
  const playDisabled = $derived(!hub.status?.available || !data.data?.tracks.length
    || actionBusy || current?.loading)
  const transportDisabled = $derived(!hub.status?.available || !current?.id
    || !current?.loaded || current?.loading || actionBusy)
  const markDisabled = $derived(!hub.status?.available || !current?.loaded
    || current?.loading || actionBusy)
  const bDisabled = $derived(markDisabled || (current?.b == null
    && (current?.a == null || position.position <= current.a + .5)))
  const clearRepeatDisabled = $derived(markDisabled
    || (current?.a == null && current?.b == null))
  let speedTimer: ReturnType<typeof setTimeout> | undefined
  let pendingSpeed: number | undefined
  let speedSending = false

  async function dispatch(action: string, body: object = {}) {
    if (actionBusy) return
    actionBusy = true
    try {
      await write('/tracks/' + action, body)
      await refreshStatus()
    } finally {
      actionBusy = false
    }
  }
  function action(name: string, body: object = {}) {
    void dispatch(name, body).catch(problem)
  }

  function setSpeed(value: number) {
    const clamped = Math.max(.5, Math.min(2, value))
    const next = Number((Math.round(clamped / .05) * .05).toFixed(2))
    speedDraft = next
    pendingSpeed = next
    clearTimeout(speedTimer)
    speedTimer = setTimeout(() => { void sendSpeed() }, 220)
  }
  async function sendSpeed() {
    if (speedSending) return
    speedSending = true
    try {
      while (pendingSpeed !== undefined) {
        const value = pendingSpeed
        pendingSpeed = undefined
        try {
          await write('/tracks/speed', { speed: value })
          await refreshStatus()
        } catch (failure) {
          problem(failure)
        }
        if (pendingSpeed === undefined && speedDraft === value) speedDraft = undefined
      }
    } finally {
      speedSending = false
    }
  }
  onDestroy(() => {
    clearTimeout(speedTimer)
    void scrub.cancel()
  })
  onMount(() => { void refreshStatus() })

  function toggle() {
    const playing = current
    if (playing?.playing || playing?.paused) action('pause', { paused: !playing.paused })
    else {
      const id = playing?.id || data.data?.tracks[0]?.id
      if (id) action('play', { id })
    }
  }
  function seekBy(delta: number) {
    if (!current?.loaded) return
    void seek(Math.max(0, Math.min(current.duration, position.position + delta)))
  }
  function prevTrack() {
    action('previous')
  }
  function nextTrack() {
    action('next')
  }
  const loopMode = $derived(data.data?.settings.loop ?? 'off')
  const shuffle = $derived(data.data?.settings.shuffle ?? false)
  const currentIndex = $derived(activeId
    ? (data.data?.tracks.findIndex(item => item.id === activeId) ?? -1) : -1)
  const prevNextDisabled = $derived(!hub.status?.available || !data.data?.tracks.length
    || actionBusy || current?.loading)
  const previousDisabled = $derived(prevNextDisabled || (!shuffle && currentIndex === 0
    && loopMode !== 'all' && position.position <= 3))
  const nextDisabled = $derived(prevNextDisabled || (!shuffle && loopMode === 'off'
    && currentIndex >= 0 && currentIndex >= (data.data?.tracks.length ?? 0) - 1))
  const previousLabel = $derived(position.position > 3 ? 'Restart track' : 'Previous track')
  const loopModes = ['off', 'one', 'all'] as const
  function cycleLoop() {
    if (!data.data) return
    const next = loopModes[(loopModes.indexOf(loopMode) + 1) % loopModes.length]
    void saveSettings({ loop: next }).catch(problem)
  }
  function rowPlaying(item: Track) {
    const playing = current
    return playing?.id === item.id && playing.playing && !playing.paused
  }
  function rowToggle(item: Track) {
    const playing = current
    if (playing?.id === item.id && playing.playing && !playing.paused) action('stop')
    else if (playing?.id === item.id && playing.paused) action('pause', { paused: false })
    else action('play', { id: item.id })
  }

  async function saveSettings(changes: Partial<TrackSettings>) {
    await write('/tracks/settings', changes, 'PATCH')
    await data.refresh()
  }
  function toggleA() {
    const playing = current
    if (!playing) return
    if (playing.a != null) {
      action('marks', { a: null, b: null })
      return
    }
    action('marks', {
      a: position.position,
      b: playing.b != null && playing.b > position.position ? playing.b : null,
    })
  }
  function toggleB() {
    const playing = current
    if (!playing || playing.a == null) return
    if (playing.b != null) {
      action('marks', { a: playing.a, b: null })
      return
    }
    action('marks', { a: playing.a, b: position.position })
  }
  function clearRepeat() {
    action('marks', { a: null, b: null })
  }
  function edit(item: Track) {
    draft = { ...item }
    open = true
  }
  async function save() {
    if (!draft) return
    busy = true
    try {
      await write('/tracks/' + draft.id, { name: draft.name }, 'PATCH')
      open = false
      invalidate()
      inform('Track renamed.')
    } catch (error) {
      problem(error)
    } finally {
      busy = false
    }
  }
  async function removeTrack(item: Track) {
    await write('/tracks/' + item.id, {}, 'DELETE')
    await refreshStatus()
  }
</script>

<section class="page page-split tracks-page">
  <aside class="page-side">
    <AnimatedHeight>
    {#if data.data}
      <Card class="track-card" aria-label="Now playing">
        <VolumeField label="Track volume" volumeKey="track" />

        <NowPlaying title={title ?? ''} position={position.position}
                    duration={current?.duration || 0} muted={!current?.id}>
          {#if current?.loading}
            <p class="track-status" role="status" in:fade={{ duration: motion(MOTION.panel) }}>Preparing the track…</p>
          {/if}
          {#if current?.error}
            <p class="error track-status" role="status" in:fade={{ duration: motion(MOTION.panel) }}>{current.error}</p>
          {/if}
        </NowPlaying>

        <TrackPad duration={current?.duration || 0} position={position.position}
                  a={current?.a ?? null} b={current?.b ?? null}
                  peaks={peaks} peakRate={peakRate} sourceKey={current?.session ?? activeId}
                  disabled={!current?.id || !hub.status?.available || current?.loading || !current?.loaded}
                  empty={!current?.id && !current?.pending}
                  onseek={seek} onscrubStart={scrub.start} onscrubEnd={endScrub} />

        <PlaybackTransport label="Track" playing={Boolean(current?.playing && !current.paused)}
                           playDisabled={playDisabled} seekDisabled={transportDisabled}
                           previousDisabled={previousDisabled} nextDisabled={nextDisabled}
                           previousLabel={previousLabel}
                           ontoggle={toggle} onprevious={prevTrack} onnext={nextTrack} onseekBy={seekBy} />

        <div class="track-actions">
          <div class="track-marks" role="group" aria-label="Repeat A–B">
            <IconButton label={current?.a != null ? 'Clear repeat start A' : 'Set repeat start A'}
                        pressed={current?.a != null} disabled={markDisabled} onclick={toggleA}>
              <LetterA aria-hidden="true" />
            </IconButton>
            <IconButton label={current?.b != null ? 'Clear repeat end B' : 'Set repeat end B'}
                        pressed={current?.b != null} disabled={bDisabled} onclick={toggleB}>
              <LetterB aria-hidden="true" />
            </IconButton>
            <IconButton label="Clear repeat A–B" disabled={clearRepeatDisabled} onclick={clearRepeat}>
              <X aria-hidden="true" />
            </IconButton>
          </div>
          <div class="track-modes">
            <button type="button" class="track-loop" aria-pressed={loopMode !== 'off'}
                    disabled={!data.data}
                    title={'Track loop is ' + loopMode + '. Activate to change.'}
                    aria-label={'Track loop ' + loopMode + ', activate to change'}
                    onclick={cycleLoop}>
              {#if loopMode === 'one'}
                <Repeat1 class="button-icon" aria-hidden="true" />
                One
              {:else if loopMode === 'all'}
                <Repeat2 class="button-icon" aria-hidden="true" />
                All
              {:else}
                <RepeatOff class="button-icon" aria-hidden="true" />
                Off
              {/if}
            </button>
            <button type="button" class="track-loop" aria-pressed={shuffle}
                    disabled={!data.data}
                    title={shuffle ? 'Turn track shuffle off' : 'Turn track shuffle on'}
                    aria-label={shuffle ? 'Track shuffle on' : 'Track shuffle off'}
                    onclick={() => { if (data.data) void saveSettings({ shuffle: !shuffle }).catch(problem) }}>
              <Shuffle class="button-icon" aria-hidden="true" />
              {shuffle ? 'On' : 'Off'}
            </button>
          </div>
          <NumberStepper class="track-speed" hideLabel label="Playback speed"
                         value={shownSpeed} min={.5} max={2} step={.05} format={speedLabel}
                         disabled={speedDisabled} onchange={setSpeed} />
        </div>
      </Card>
    {:else}
      <Card class="track-card" aria-label="Now playing">
        <CardState state={data.error && !data.loading ? 'error' : 'loading'}
                   message={data.error && !data.loading
                     ? 'Couldn’t load playback.' : 'Loading playback…'}
                   retry={data.refresh} />
      </Card>
    {/if}
    </AnimatedHeight>
  </aside>

  <div class="page-main">
    <Card class="list-card" title="Track list">
      {#snippet search()}
        <ListSearch bind:value={query} noun="track" total={tracks.length} />
      {/snippet}
      {#snippet toolbar()}
        <button class="primary" onclick={() => importerOpen = true}>
          <Plus class="button-icon" aria-hidden="true" />
          Add track
        </button>
      {/snippet}
      <Imports kind="track" bind:open={importerOpen} />
      <AnimatedHeight class="list-body" enabled={!query.trim()}>
      {#if filteredTracks.length}
        <SortList items={filteredTracks} active={current?.id} kind="tracks"
                  sortDisabled={!!query.trim()}>
          {#snippet item(entry)}
            <div class="row-body">
              <strong>{entry.name}</strong>
              <small>{size(entry.size)} · {shortDuration(entry.duration)}</small>
            </div>
            <RowActions label={entry.name}>
              {#snippet primary()}
                {#if rowPlaying(entry)}
                  <IconButton label={'Stop ' + entry.name}
                              disabled={!hub.status?.available || actionBusy}
                              onclick={() => action('stop')}>
                    <Square aria-hidden="true" />
                  </IconButton>
                {:else}
                  <IconButton label={'Play ' + entry.name}
                              disabled={!hub.status?.available || actionBusy || current?.loading}
                              onclick={() => rowToggle(entry)}>
                    <Play aria-hidden="true" />
                  </IconButton>
                {/if}
              {/snippet}
              <button type="button" role="menuitem" onclick={() => edit(entry)}>
                <Pencil aria-hidden="true" />
                Rename
              </button>
              <ConfirmButton menuItem label="Remove" title={'Remove “' + entry.name + '”?'}
                             description="Delete this track and its audio file."
                             confirm={() => removeTrack(entry)} />
            </RowActions>
          {/snippet}
        </SortList>
      {:else if data.data?.tracks.length}
        <CardState state="empty" message="No tracks match your search." />
      {:else if data.data}
        <CardState state="empty" message="No tracks yet. Add a track to play along." />
      {:else}
        <CardState state={data.error && !data.loading ? 'error' : 'loading'}
                   message={data.error && !data.loading
                     ? 'Couldn’t load tracks.' : 'Loading tracks…'}
                   retry={data.refresh} />
      {/if}
      </AnimatedHeight>
    </Card>
  </div>

  <Modal bind:open title="Rename track" {busy}>
    {#if draft}
      <form class="stack" onsubmit={(event) => { event.preventDefault(); void save() }}>
        <label>Name<input bind:value={draft.name} maxlength="120" required></label>
        <DialogActions>
          <button class="primary" disabled={busy}>
            <Save class="button-icon" aria-hidden="true" />
            Save track
          </button>
        </DialogActions>
      </form>
    {/if}
  </Modal>
</section>

<style>
.track-actions { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
.track-marks { display: flex; align-items: center; gap: .1rem; }
.track-modes { display: flex; align-items: center; gap: .5rem; }
.track-loop {
  min-height: 2.75rem; padding-inline: .8rem;
  background: transparent; color: var(--muted); white-space: nowrap;
}
.track-loop:hover:not(:disabled) { background: var(--surface-hover); color: var(--ink); }
.track-loop[aria-pressed=true] { background: var(--accent-soft); color: var(--accent-soft-ink); }
:global(.track-speed) { flex: none; width: 9.4rem; margin-inline-start: auto; }

@media (max-width: 700px) {
    :global(.track-speed) { width: 100%; margin-inline-start: 0; }
    .track-actions { row-gap: .6rem; }
    .track-modes { margin-inline-start: auto; }
}
</style>

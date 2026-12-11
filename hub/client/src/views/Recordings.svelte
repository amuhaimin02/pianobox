<script lang="ts">
  import { onDestroy, onMount, untrack } from 'svelte'
  import { Download, Mic, Pencil, Play, Repeat1, Repeat2, RepeatOff, RotateCcw, Save, Scissors, Square, X } from '@lucide/svelte'
  import ConfirmButton from '../components/ConfirmButton.svelte'
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import DialogActions from '../components/DialogActions.svelte'
  import IconButton from '../components/IconButton.svelte'
  import ListSearch from '../components/ListSearch.svelte'
  import NowPlaying from '../components/NowPlaying.svelte'
  import Modal from '../components/Modal.svelte'
  import PickerField from '../components/PickerField.svelte'
  import PlaybackTransport from '../components/PlaybackTransport.svelte'
  import RecordingTrimDialog from '../components/RecordingTrimDialog.svelte'
  import VolumeField from '../components/VolumeField.svelte'
  import RowActions from '../components/RowActions.svelte'
  import TrackPad from '../components/TrackPad.svelte'
  import { dateTime, duration, shortDuration } from '../format'
  import { filterPickerItems } from '../picker'
  import { createPlayhead, seekPlayback, useSeek } from '../playhead.svelte.ts'
  import { link } from '../router.svelte.ts'
  import { useScrub } from '../scrub'
  import {
    createResource, hub, inform, invalidate, problem, refreshStatus, request,
    watchError, write,
  } from '../state.svelte.ts'
  import { decodePeaks } from '../waveform'
  import type {
    Instrument, Preset, Recording, RecordingDownload, RecordingPeaks, RecordingSettings,
  } from '../types'

  const data = createResource<{ recordings: Recording[]; settings: RecordingSettings }>('/recordings')
  watchError(() => data.error)
  let query = $state('')
  const recordings = $derived(data.data?.recordings ?? [])
  const filteredRecordings = $derived(filterPickerItems(
    recordings, query, item => item.name + ' ' + item.sound))
  const catalogue = createResource<{ instruments: Instrument[] }>('/instruments')
  const presets = createResource<{ presets: Preset[] }>('/presets')
  watchError(() => catalogue.error)
  watchError(() => presets.error)
  const recorder = $derived(hub.status?.recorder)
  const playback = $derived(hub.status?.recording_playback)
  const position = createPlayhead(() => playback)
  const seek = useSeek('/recordings/seek')
  async function pauseTake(paused: boolean, session?: string) {
    await write('/recordings/pause', { paused, session })
    await refreshStatus()
  }
  const scrub = useScrub(() => playback, pauseTake,
    (target, session) => seekPlayback('/recordings/seek', target, session), problem)
  function endScrub(target: number | null) {
    if (target === null) void scrub.cancel()
    else void scrub.finish(target)
  }
  const recording = $derived(recorder?.state === 'recording')
  const saving = $derived(recorder?.state === 'saving')
  let recordingElapsed = $state(0)
  let recordingTimer: ReturnType<typeof setInterval> | undefined
  let commandBusy = $state(false)
  let busy = $state(false)
  let open = $state(false)
  let trimOpen = $state(false)
  let trimRecording = $state<Recording>()
  let draft = $state<Recording>()
  let soundKey = $state('')
  const playbackTitle = $derived.by(() => {
    const id = playback?.id
    if (!id) return ''
    if (id === 'auto_record') return 'Auto-record'
    return data.data?.recordings.find(item => item.id === id)?.name ?? ''
  })
  const peaksPath = $derived.by(() => {
    if (!playback?.id || playback.loading || playback.error) return ''
    if (playback.id === 'auto_record') {
      return '/recordings/auto-record/peaks?session=' + (playback.session ?? '')
    }
    return '/recordings/' + playback.id + '/peaks'
  })
  const waveData = createResource<RecordingPeaks>(() => peaksPath)
  const peaks = $derived(decodePeaks(waveData.data?.peaks))
  watchError(() => waveData.error)
  const sounds = $derived([
    ...(catalogue.data?.instruments ?? []).map(item => ({
      key: 'instrument:' + item.id, label: item.name, group: 'Instrument',
    })),
    ...(presets.data?.presets ?? []).map(item => ({
      key: 'preset:' + item.id, label: item.name, group: 'Preset',
    })),
  ])
  const soundOptions = $derived(sounds.map(sound => {
    const [kind, identifier] = sound.key.split(':')
    return {
      value: sound.key, label: sound.label, group: sound.group,
      preview: {
        selection: {
          kind: kind === 'preset' ? 'preset' as const : 'instrument' as const,
          id: Number(identifier),
        },
      },
    }
  }))
  const selectedSelection = $derived.by(() => {
    const [kind, identifier] = soundKey.split(':')
    const id = Number(identifier)
    return (kind === 'instrument' || kind === 'preset') && id > 0 ? { kind, id } : undefined
  })
  const autoRecord = $derived(recorder?.auto_record)
  const autoRecordBusy = $derived(Boolean(recording || saving || commandBusy))
  const canPlay = $derived(Boolean(hub.status?.available) && !commandBusy && !recording)
  const transportDisabled = $derived(!playback?.id || playback.loading
    || !hub.status?.available || commandBusy || recording)
  const playDisabled = $derived(!hub.status?.available || commandBusy || recording
    || (!playback?.id && !data.data?.recordings.length))
  const recordDisabled = $derived(!hub.status?.available || !hub.status?.midi_input
    || saving || commandBusy)
  let downloadOpen = $state(false)
  let downloadChoosing = $state(false)
  let downloadRecording = $state<Recording>()
  const audioDownloadTooLong = $derived((downloadRecording?.duration ?? 0) > 2 * 60 * 60)
  let downloadFormat = $state<'wav' | 'mp3'>('wav')
  let download = $state<RecordingDownload>()
  let downloadError = $state('')
  let downloadTimer: ReturnType<typeof setTimeout> | undefined
  let downloadSession = 0
  let disposed = false
  let pendingTake = $state<string>()

  function stopDownloadPoll() {
    if (downloadTimer === undefined) return
    clearTimeout(downloadTimer)
    downloadTimer = undefined
  }

  function resetDownload() {
    downloadChoosing = false
    download = undefined
    downloadRecording = undefined
    downloadFormat = 'wav'
    downloadError = ''
  }

  function pollDownload(id: string, session: number) {
    stopDownloadPoll()
    downloadTimer = setTimeout(async () => {
      downloadTimer = undefined
      try {
        const job = await request<RecordingDownload>('/recordings/downloads/' + id)
        if (disposed || !downloadOpen || session !== downloadSession
            || download?.id !== id) return
        download = job
        if (job.status === 'queued' || job.status === 'running') pollDownload(id, session)
        else if (job.status === 'failed') downloadError = job.message || 'The download failed. Try again.'
        else if (job.status === 'canceled') downloadError = 'Download canceled.'
      } catch (failure) {
        if (!disposed && downloadOpen && session === downloadSession
            && download?.id === id) {
          downloadError = failure instanceof Error ? failure.message : 'The download failed.'
        }
      }
    }, 500)
  }

  async function openDownload(item: Recording) {
    if (downloadOpen) await cancelDownload()
    downloadSession++
    downloadRecording = item
    downloadChoosing = true
    downloadFormat = 'wav'
    download = undefined
    downloadError = ''
    downloadOpen = true
  }

  function downloadMidi() {
    const item = downloadRecording
    if (!item) return
    const link = document.createElement('a')
    link.href = '/api/recordings/' + item.id + '/midi'
    link.download = ''
    document.body.append(link)
    link.click()
    link.remove()
    closeDownload()
  }

  function chooseDownload(format: 'midi' | 'wav' | 'mp3') {
    const item = downloadRecording
    if (!item) return
    if (format === 'midi') {
      downloadMidi()
      return
    }
    downloadChoosing = false
    void startDownload(item, format)
  }

  async function startDownload(item: Recording, format: 'wav' | 'mp3') {
    if (downloadOpen) await cancelDownload()
    const session = ++downloadSession
    downloadRecording = item
    downloadChoosing = false
    downloadFormat = format
    download = undefined
    downloadError = ''
    downloadOpen = true
    try {
      const job = await write<{ id: string }>('/recordings/' + item.id + '/downloads', { format })
      if (disposed || !downloadOpen || session !== downloadSession) {
        await write('/jobs/' + job.id, {}, 'DELETE').catch(() => {})
        return
      }
      download = {
        id: job.id, name: item.name, format, status: 'queued', message: '', progress: 0,
        size: 0, ready: false,
      }
      pollDownload(job.id, session)
    } catch (failure) {
      if (!disposed && downloadOpen && session === downloadSession) {
        downloadError = failure instanceof Error ? failure.message : 'The download couldn’t start.'
      }
    }
  }

  async function cancelDownload() {
    downloadSession++
    stopDownloadPoll()
    const id = download?.id
    resetDownload()
    if (id) {
      try {
        await write('/jobs/' + id, {}, 'DELETE')
      } catch {
        // The job may already have finished or been removed.
      }
    }
  }

  function closeDownload() {
    downloadOpen = false
  }

  async function retryDownload() {
    if (downloadRecording) {
      await startDownload(downloadRecording, downloadFormat)
    }
  }

  function stopTake(discard = false) {
    return write('/recordings/' + (discard ? 'discard' : 'stop')).then(async () => {
      await refreshStatus()
      await data.refresh()
    })
  }

  async function command(path: string, payload?: object) {
    if (commandBusy) return
    pendingTake = undefined
    commandBusy = true
    try {
      await write('/recordings/' + path, payload)
      await refreshStatus()
      await data.refresh()
    } catch (error) {
      problem(error)
    } finally {
      commandBusy = false
    }
  }

  function playRecording(id: string) {
    return command(id === 'auto_record' ? 'auto-record/play' : id + '/play')
  }

  function pauseRecording(paused: boolean) {
    return command('pause', { paused })
  }

  function seekBy(delta: number) {
    const playing = playback
    if (!playing?.id) return
    void seek(Math.max(0, Math.min(playing.duration, position.position + delta)))
  }
  function prevRecording() {
    void command('previous')
  }
  function nextRecording() {
    void command('next')
  }
  const loopMode = $derived(data.data?.settings.loop ?? 'off')
  const currentIndex = $derived(playback?.id
    ? recordings.findIndex(item => item.id === playback.id) : -1)
  const prevNextDisabled = $derived(!hub.status?.available || !recordings.length
    || commandBusy || recording || playback?.loading || playback?.id === 'auto_record')
  const previousDisabled = $derived(prevNextDisabled || (currentIndex === 0
    && loopMode !== 'all' && position.position <= 3))
  const nextDisabled = $derived(prevNextDisabled || (loopMode === 'off'
    && currentIndex >= 0 && currentIndex >= recordings.length - 1))
  const previousLabel = $derived(position.position > 3 ? 'Restart recording' : 'Previous recording')
  const recordingLoopModes = ['off', 'one', 'all'] as const
  function cycleLoop() {
    if (!data.data) return
    const next = recordingLoopModes[(recordingLoopModes.indexOf(loopMode) + 1) % recordingLoopModes.length]
    void saveSettings({ loop: next }).catch(problem)
  }
  async function saveSettings(changes: Partial<RecordingSettings>) {
    await write('/recordings/settings', changes, 'PATCH')
    await data.refresh()
  }

  function togglePlayback() {
    const playing = playback
    if (!playing?.id || playing.finished) {
      const id = playing?.id === 'auto_record' ? 'auto_record' : playing?.id || data.data?.recordings[0]?.id
      if (id) void playRecording(id)
      return
    }
    if (playing.playing && !playing.paused) void pauseRecording(true)
    else void pauseRecording(false)
  }

  function rowPlaying(item: Recording) {
    const playing = playback
    return playing?.id === item.id && playing.playing && !playing.paused
  }

  function rowToggle(item: Recording) {
    const playing = playback
    if (playing?.id === item.id) {
      if (playing.playing && !playing.paused) void command('stop-play')
      else if (playing.paused) void pauseRecording(false)
      else void playRecording(item.id)
    } else {
      void playRecording(item.id)
    }
  }

  async function toggleRecord() {
    if (!hub.status?.available) return
    pendingTake = undefined
    if (!recording) {
      void command('start')
      return
    }
    const id = recorder?.id
    if (!id) return
    commandBusy = true
    try {
      await write('/recordings/stop')
      pendingTake = id
      await refreshStatus()
      await data.refresh()
    } catch (error) {
      problem(error)
    } finally {
      commandBusy = false
    }
  }

  $effect(() => {
    const id = pendingTake
    const current = recorder
    const items = recordings
    const isBusy = commandBusy
    if (!id || isBusy || current?.state !== 'idle') return
    if (items.some(item => item.id === id)) {
      pendingTake = undefined
      void playRecording(id)
    } else if (current.error) {
      pendingTake = undefined
    }
  })

  function edit(item: Recording) {
    draft = { ...item }
    soundKey = item.selection_available && item.selection_kind && item.selection_id
      ? item.selection_kind + ':' + item.selection_id : ''
    open = true
  }

  function trim(item: Recording) {
    trimRecording = item
    trimOpen = true
  }

  async function save() {
    if (!draft) return
    busy = true
    try {
      const selection = selectedSelection ?? (
        draft.selection_available && draft.selection_kind && draft.selection_id
          ? { kind: draft.selection_kind, id: draft.selection_id } : undefined)
      await write('/recordings/' + draft.id, {
        name: draft.name, ...(selection ? { selection } : {}),
      }, 'PATCH')
      open = false
      await refreshStatus()
      invalidate()
      inform('Changes saved.')
    } catch (error) {
      problem(error)
    } finally {
      busy = false
    }
  }

  async function removeRecording(item: Recording) {
    await write('/recordings/' + item.id, {}, 'DELETE')
    await refreshStatus()
  }

  // Cancel an in-flight download when the dialog closes, not when the view mounts.
  let previousDownloadOpen = untrack(() => downloadOpen)
  $effect(() => {
    const value = downloadOpen
    if (value === previousDownloadOpen) return
    previousDownloadOpen = value
    if (!value) untrack(() => { void cancelDownload() })
  })

  // Restart the elapsed timer only when the recorder state changes; its
  // duration updates on every engine status tick.
  let previousRecorderState: string | undefined
  $effect(() => {
    const state = recorder?.state
    if (state === previousRecorderState) return
    const previous = previousRecorderState
    previousRecorderState = state
    clearInterval(recordingTimer)
    recordingTimer = undefined
    untrack(() => {
      if (state === 'recording') {
        const started = performance.now() - (recorder?.duration || 0) * 1000
        const tick = () => { recordingElapsed = (performance.now() - started) / 1000 }
        tick()
        recordingTimer = setInterval(tick, 250)
      } else {
        recordingElapsed = recorder?.duration || 0
      }
    })
    if (previous && previous !== 'idle' && state === 'idle') void data.refresh()
  })

  onMount(() => { void refreshStatus() })
  onDestroy(() => {
    disposed = true
    clearInterval(recordingTimer)
    stopDownloadPoll()
    void cancelDownload()
    void scrub.cancel()
  })
</script>

<section class="page page-split recordings-page">
  <aside class="page-side">
    <Card class="recording-card" aria-label="Recording playback">
      <VolumeField label="Recording playback volume" volumeKey="recording_playback" />

      <div class="record-controls">
        <button type="button" class="primary record-button"
                disabled={recording ? commandBusy : recordDisabled}
                onclick={toggleRecord}>
          <Mic class="button-icon" aria-hidden="true" />
          {recording ? 'Stop · ' + duration(recordingElapsed)
            : saving ? 'Saving…' : 'Record'}
        </button>
        {#if recording}
          <ConfirmButton iconOnly label="Discard recording"
                         description="Stop recording and discard this take."
                         confirm={() => stopTake(true)} icon={X} />
        {/if}
      </div>

      <NowPlaying title={playbackTitle ?? ''} position={position.position}
                  duration={playback?.duration || 0} muted={!playback?.id}>
        {#if playback?.error}
          <p class="error recording-hint" role="status">{playback.error}</p>
        {/if}
      </NowPlaying>

      {#if hub.status?.available && !hub.status.midi_input}
        <p class="muted recording-hint">
          Connect a MIDI input to record.
          <a href="/settings/devices" use:link>Devices</a>
        </p>
      {/if}
      {#if recorder?.error}
        <p class="error recording-hint" role="status">{recorder.error}</p>
      {/if}

      <TrackPad duration={playback?.duration || 0} position={position.position}
                a={playback?.a ?? null} b={playback?.b ?? null}
                peaks={peaks} peakRate={waveData.data?.per_second}
                sourceKey={playback?.session ?? playback?.id}
                disabled={!playback?.id || playback.loading || !hub.status?.available || recording}
                empty={!playback?.id}
                label="Recording position" onseek={seek}
                onscrubStart={scrub.start} onscrubEnd={endScrub} />

      <PlaybackTransport label="Recording" playing={Boolean(playback?.playing && !playback.paused)}
                         playDisabled={playDisabled} seekDisabled={transportDisabled}
                         previousDisabled={previousDisabled} nextDisabled={nextDisabled}
                         previousLabel={previousLabel} nextLabel="Next recording"
                         ontoggle={togglePlayback} onprevious={prevRecording} onnext={nextRecording}
                         onseekBy={seekBy} />

      <div class="recording-actions">
        <button type="button" class="recording-loop" aria-pressed={loopMode !== 'off'}
                disabled={!data.data}
                title={'Recording loop is ' + loopMode + '. Activate to change.'}
                aria-label={'Recording loop ' + loopMode + ', activate to change'}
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
      </div>

      <hr class="recording-divider">

      <section class="auto-record" aria-labelledby="auto-record-title">
        <div class="auto-record-heading">
          <h2 id="auto-record-title">Auto-record</h2>
          <small>Keeps the last two minutes of playing ready to save.</small>
        </div>
        <div class="auto-record-actions">
          <button type="button"
                  disabled={!autoRecord?.events || autoRecordBusy || !hub.status?.available}
                  onclick={() => command('auto-record/play')}>
            <Play class="button-icon" aria-hidden="true" />
            Preview
          </button>
          <button type="button" disabled={!autoRecord?.events || autoRecordBusy}
                  onclick={() => command('auto-record/save')}>
            <Save class="button-icon" aria-hidden="true" />
            Save recording
          </button>
        </div>
      </section>
    </Card>
  </aside>

  <div class="page-main">
    <Card class="list-card" title="Your recordings">
      {#snippet search()}
        <ListSearch bind:value={query} noun="recording" total={recordings.length} />
      {/snippet}
      {#if filteredRecordings.length}
        <ul class="list">
          {#each filteredRecordings as item (item.id)}
            <li class="row" aria-current={playback?.id === item.id ? true : undefined}>
              <div class="row-body">
                <strong>{item.name}</strong>
                <small>{dateTime(item.created)} · {shortDuration(item.duration)} {#if item.sound} · {item.sound}{/if}</small>
                {#if !item.selection_available}
                  <small class="error">This take’s instrument is missing. Choose a sound in Edit.</small>
                {/if}
              </div>
              <RowActions label={item.name}>
                {#snippet primary()}
                  {#if rowPlaying(item)}
                    <IconButton label={'Stop ' + item.name} disabled={!canPlay}
                                onclick={() => command('stop-play')}>
                      <Square aria-hidden="true" />
                    </IconButton>
                  {:else}
                    <IconButton label={'Play ' + item.name}
                                disabled={!canPlay || !item.selection_available}
                                onclick={() => rowToggle(item)}>
                      <Play aria-hidden="true" />
                    </IconButton>
                  {/if}
                {/snippet}
                <button type="button" role="menuitem" onclick={() => edit(item)}>
                  <Pencil aria-hidden="true" />
                  Edit
                </button>
                <button type="button" role="menuitem" onclick={() => trim(item)}>
                  <Scissors aria-hidden="true" />
                  Trim
                </button>
                <button type="button" role="menuitem" onclick={() => openDownload(item)}>
                  <Download aria-hidden="true" />
                  Download
                </button>
                <ConfirmButton menuItem label="Remove" title={'Remove “' + item.name + '”?'}
                               description="Delete the recording and its files."
                               confirm={() => removeRecording(item)} />
              </RowActions>
            </li>
          {/each}
        </ul>
      {:else if data.data?.recordings.length}
        <CardState state="empty" message="No recordings match your search." />
      {:else if data.data}
        <CardState state="empty" message="No recordings yet. Press Record to capture a take." />
      {:else}
        <CardState state={data.error && !data.loading ? 'error' : 'loading'}
                   message={data.error && !data.loading
                     ? 'Couldn’t load recordings.' : 'Loading recordings…'}
                   retry={data.refresh} />
      {/if}
    </Card>
  </div>

  <Modal bind:open title="Edit recording" {busy}>
    {#if draft}
      <form class="stack" onsubmit={(event) => { event.preventDefault(); void save() }}>
        <label>Name<input bind:value={draft.name} maxlength="120" required></label>
        <PickerField label="Sound" value={soundKey} options={soundOptions}
                     placeholder="Choose an instrument or preset" noun="sound"
                     emptyMessage="No instruments or presets match your search."
                     onchange={value => soundKey = String(value)} />
        {#if !selectedSelection}
          <p class="muted" role="status">
            {draft.selection_available ? 'Choose a sound for this take.' : 'This take’s instrument is missing. Choose a replacement to play it.'}
          </p>
        {/if}
        <DialogActions>
          <button class="primary" disabled={busy}>
            <Save class="button-icon" aria-hidden="true" />
            Save recording
          </button>
        </DialogActions>
      </form>
    {/if}
  </Modal>

  <RecordingTrimDialog bind:open={trimOpen} recording={trimRecording} />

  <Modal bind:open={downloadOpen}
         title={downloadChoosing ? 'Download recording' : 'Download ' + downloadFormat.toUpperCase()}
         description={downloadChoosing
           ? 'Choose a format. MIDI exports the recorded notes; WAV and MP3 include the instrument sound.'
           : 'The file is prepared when you start. Closing this window stops it.'}>
    <div class="stack download-progress">
      {#if downloadRecording}<p><strong>{downloadRecording.name}</strong></p>{/if}
      {#if downloadChoosing}
        <div class="download-formats">
          <button type="button" onclick={() => chooseDownload('midi')}>
            <Download class="button-icon" aria-hidden="true" />
            MIDI
          </button>
          <button type="button" disabled={audioDownloadTooLong || !downloadRecording?.selection_available}
                  onclick={() => chooseDownload('wav')}>
            <Download class="button-icon" aria-hidden="true" />
            WAV
          </button>
          <button type="button" disabled={audioDownloadTooLong || !downloadRecording?.selection_available}
                  onclick={() => chooseDownload('mp3')}>
            <Download class="button-icon" aria-hidden="true" />
            MP3
          </button>
        </div>
        {#if audioDownloadTooLong}
          <p class="muted download-hint" role="status">
            WAV and MP3 downloads support recordings up to two hours. MIDI is still available.
          </p>
        {:else if !downloadRecording?.selection_available}
          <p class="muted download-hint" role="status">
            MIDI is still available. Choose a sound in Edit to download WAV or MP3.
          </p>
        {/if}
      {:else if downloadError}
        <p class="error" role="status">{downloadError}</p>
      {:else if download}
        <div class="stack progress-container">
          <p class="muted" role="status">
            {download.message || 'Preparing…'}{#if !download.ready}{' · '}{download.progress}%{/if}
          </p>
          {#if !download.ready && (download.format === 'wav' || download.progress < 95)}
            <progress max="100" value={download.progress} aria-label="Preparing download"></progress>
          {/if}
        </div>
        {#if download.ready}
          <a class="button-link primary" href={'/api/recordings/downloads/' + download.id + '/file'}>
            <Download class="button-icon" aria-hidden="true" />
            Download {download.format.toUpperCase()}
          </a>
        {/if}
      {:else}
        <div class="progress-container">
          <p class="muted" role="status">Starting…</p>
        </div>
      {/if}
      <DialogActions>
        {#if !downloadChoosing && downloadError}
          <button type="button" onclick={retryDownload}>
            <RotateCcw class="button-icon" aria-hidden="true" />
            Try again
          </button>
        {/if}
        {#if downloadChoosing || !download?.ready}
          <button type="button" onclick={closeDownload}>Cancel</button>
        {:else}
          <button type="button" onclick={closeDownload}>Close</button>
        {/if}
      </DialogActions>
    </div>
  </Modal>
</section>

<style>
:global(.recording-card) { display: grid; gap: 1rem; align-content: start; }
.recording-hint { font-size: .88rem; }
.record-controls { display: flex; align-items: stretch; gap: .5rem; }
.record-button { flex: 1 1 auto; min-height: 4.1rem; font-size: 1.12rem; }
.record-button :global(svg) { width: 1.2rem; height: 1.2rem; }
.record-controls > :global(.icon-button) { width: 4.1rem; height: auto; min-height: 4.1rem; }
.record-controls > :global(.icon-button.danger) { background: var(--surface-hover); }
.recording-divider { height: 1px; background: var(--line); }
.recording-actions { display: flex; align-items: center; gap: .5rem; }
.recording-loop {
  min-height: 2.75rem; padding-inline: .8rem;
  background: transparent; color: var(--muted); white-space: nowrap;
}
.recording-loop:hover:not(:disabled) { background: var(--surface-hover); color: var(--ink); }
.recording-loop[aria-pressed=true] { background: var(--accent-soft); color: var(--accent-soft-ink); }
.auto-record { display: grid; gap: .7rem; }
.auto-record-heading { display: grid; gap: .15rem; }
.auto-record-heading small { font-size: .84rem; line-height: 1.35; }
.auto-record-actions { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem; }
.auto-record-actions button { width: 100%; min-height: 2.9rem; }
.download-formats {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .5rem;
}
.download-formats button { width: 100%; min-height: 3.2rem; }
.download-hint { font-size: .86rem; line-height: 1.4; }
.download-progress .button-link { width: 100%; }
@media (max-width: 700px) {
  .auto-record-actions { grid-template-columns: 1fr; }
}
</style>

<script lang="ts">
  import { onDestroy, untrack } from 'svelte'
  import { fade } from 'svelte/transition'
  import { MOTION, motion } from '../motion.ts'
  import {
    Bluetooth, ChartColumnBig, ChevronRight, Disc3, EighthNotes, KeyboardMusic,
    Metronome, Settings,
  } from '@lucide/svelte'
  import HomeTile from '../components/HomeTile.svelte'
  import PianoKeyboard from '../components/PianoKeyboard.svelte'
  import { identifyChord } from '../chords'
  import { activityTime, duration, pianoKeys } from '../format'
  import { createPlayhead } from '../playhead.svelte.ts'
  import { createResource, hub, watchError } from '../state.svelte.ts'
  import type { ActivitySummary, Instrument, Preset, Selection } from '../types'

  interface BluetoothSummary {
    available?: boolean
    devices: { name: string; connected: boolean }[]
    player?: { status: string; position_ms: number
      track: { duration_ms: number } } | null
  }

  const summary = createResource<{
    tracks: number; recordings: number; selection: Selection
  }>('/live/summary')
  watchError(() => summary.error)
  const catalogue = createResource<{ instruments: Instrument[] }>('/instruments')
  const presets = createResource<{ presets: Preset[] }>('/presets')
  const click = createResource<{ metronome: { bpm: number } }>('/metronome')
  const bluetooth = createResource<BluetoothSummary>('/bluetooth', 5000)
  const tracking = createResource<ActivitySummary>('/tracking', 30000)
  const trackingSubtitle = $derived.by(() => {
    if (!tracking.data) {
      return tracking.error ? 'Practice time unavailable' : 'Loading practice time…'
    }
    const seconds = tracking.data.today_seconds
    return seconds ? activityTime(seconds) + ' today' : 'No practice today'
  })
  const selection = $derived(hub.status?.available
    ? { kind: hub.status.active_kind, id: hub.status.active }
    : summary.data?.selection)
  const instrument = $derived(selection?.kind === 'instrument'
    ? catalogue.data?.instruments.find(item => item.id === selection?.id) : undefined)
  const preset = $derived(selection?.kind === 'preset'
    ? presets.data?.presets.find(item => item.id === selection?.id) : undefined)
  const soundError = $derived.by(() => {
    if (selection?.kind === 'instrument') return catalogue.error
    if (selection?.kind === 'preset') return presets.error
    return ''
  })
  const loading = $derived(!hub.status
    || (selection?.kind === 'instrument' && !catalogue.data && !catalogue.error)
    || (selection?.kind === 'preset' && !presets.data && !presets.error))
  const liveName = $derived(instrument?.name || preset?.name
    || (loading ? 'Loading sound…' : 'No sound selected'))
  const liveStatus = $derived(hub.status
    ? (hub.status.available ? 'Ready to play'
      : hub.status.sleeping ? 'Audio is sleeping' : 'Audio is offline')
    : 'Checking audio…')
  const recordingNow = $derived(hub.status?.recorder?.state === 'recording')
  const recordingPlayback = $derived(hub.status?.recording_playback)
  const trackPlayback = $derived(hub.status?.track)
  const recordingPosition = createPlayhead(() => recordingPlayback)
  const trackPosition = createPlayhead(() => trackPlayback)
  const recordingPlaying = $derived.by(() => {
    const playback = recordingPlayback
    return Boolean(playback && !playback.paused && (playback.loading || playback.playing))
  })
  const trackPlaying = $derived(Boolean(trackPlayback?.playing && !trackPlayback.paused))
  const recordingSubtitle = $derived.by(() => {
    const playback = recordingPlayback
    if (playback?.playing && !playback.paused) {
      return duration(recordingPosition.position) + ' / ' + duration(playback.duration)
    }
    const value = summary.data
    return value ? value.recordings + ' ' + (value.recordings === 1 ? 'recording' : 'recordings') : ''
  })
  const trackSubtitle = $derived.by(() => {
    const playback = trackPlayback
    if (playback?.playing && !playback.paused) {
      return duration(trackPosition.position) + ' / ' + duration(playback.duration)
    }
    const value = summary.data
    return value ? value.tracks + ' ' + (value.tracks === 1 ? 'track' : 'tracks') : ''
  })
  const metronomeRunning = $derived(Boolean(hub.status?.metronome))
  const bluetoothDevices = $derived(bluetooth.data?.devices.filter(device => device.connected) ?? [])
  const bluetoothActive = $derived(bluetoothDevices.length > 0)
  const bluetoothName = $derived(bluetoothDevices.length
    ? bluetoothDevices.map(device => device.name).join(', ')
    : bluetooth.data?.available === false || bluetooth.error ? 'Unavailable' : 'Bluetooth off')
  const bluetoothSubtitle = $derived.by(() => {
    const player = bluetooth.data?.player
    if (player && player.track.duration_ms > 0) {
      return duration(player.position_ms / 1000) + ' / ' + duration(player.track.duration_ms / 1000)
    }
    if (player) return duration(player.position_ms / 1000)
    return bluetoothName
  })
  let previousStreaming = hub.status?.bluetooth?.streaming
  $effect(() => {
    const value = hub.status?.bluetooth?.streaming
    if (value !== previousStreaming) {
      previousStreaming = value
      void bluetooth.refresh()
    }
  })
  const displayKeyboard = $derived(hub.status?.general?.keyboard !== false)
  const displayChords = $derived(hub.status?.general?.chords !== false)
  const heldKeys = $derived(hub.liveKeys
    .map(note => note.key)
    .filter(key => key >= pianoKeys[0] && key <= pianoKeys[pianoKeys.length - 1]))
  const chord = $derived(identifyChord(heldKeys))
  type ChordReading = ReturnType<typeof identifyChord>
  // On all-release the chord fades out in the first half and "No chord"
  // fades in during the second.
  const chordFadeMs = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 800
  const chordHalfFadeMs = chordFadeMs / 2
  let displayedChord = $state.raw<ChordReading>({ kind: 'idle' })
  let chordFading = $state(false)
  let idleFadingIn = $state(false)
  let chordRevision = $state(0)
  let chordFadeTimer: ReturnType<typeof setTimeout> | undefined
  let idleFadeTimer: ReturnType<typeof setTimeout> | undefined
  let fadingChord: ChordReading | undefined

  function clearChordFade() {
    if (chordFadeTimer !== undefined) clearTimeout(chordFadeTimer)
    if (idleFadeTimer !== undefined) clearTimeout(idleFadeTimer)
    chordFadeTimer = undefined
    idleFadeTimer = undefined
  }

  $effect(() => {
    const value = chord
    const held = heldKeys.length
    untrack(() => {
      if (value.kind === 'chord') {
        clearChordFade()
        chordFading = false
        idleFadingIn = false
        fadingChord = undefined
        displayedChord = value
        chordRevision++
        return
      }
      if (held > 0) {
        // Held notes with no recognized chord keep the last chord shown,
        // restoring it instantly if they interrupt a fade-out.
        if (chordFading) {
          clearChordFade()
          chordFading = false
          fadingChord = undefined
          chordRevision++
        } else if (idleFadingIn && fadingChord?.kind === 'chord') {
          clearChordFade()
          idleFadingIn = false
          displayedChord = fadingChord
          fadingChord = undefined
          chordRevision++
        }
        return
      }
      if (displayedChord.kind !== 'chord' || chordFading) return
      if (chordFadeMs === 0) {
        displayedChord = { kind: 'idle' }
        return
      }
      fadingChord = displayedChord
      chordFading = true
      chordFadeTimer = setTimeout(() => {
        chordFadeTimer = undefined
        displayedChord = { kind: 'idle' }
        chordFading = false
        idleFadingIn = true
        idleFadeTimer = setTimeout(() => {
          idleFadeTimer = undefined
          idleFadingIn = false
          fadingChord = undefined
        }, chordHalfFadeMs)
      }, chordHalfFadeMs)
    })
  })

  onDestroy(clearChordFade)
  const tempoText = $derived(click.data ? click.data.metronome.bpm + ' BPM'
    : click.error ? 'Tempo unavailable' : 'Loading tempo…')
</script>

<div class="page home-page">
  <HomeTile class="live-tile" title="Live play" icon={KeyboardMusic} to="/live"
            status={hub.status?.available ? 'on' : 'off'} statusLabel={liveStatus}>
    <div class="instrument">
      <div class="instrument-head">
        <h1>{liveName}</h1>
        <span class="sound-link">
          Change sound
          <ChevronRight aria-hidden="true" />
        </span>
      </div>
      {#if soundError && !hub.disconnected}
        <p class="live-message error" role="status">{soundError}</p>
      {/if}
    </div>
    {#if displayKeyboard || displayChords}
      <div class="keybed" in:fade={{ duration: motion(MOTION.panel) }}>
        {#if displayChords}
          <div class="chord" class:chord-only={!displayKeyboard} role="status" aria-live="polite" aria-atomic="true"
               style:--chord-half-fade={chordHalfFadeMs + 'ms'}>
            {#if displayedChord.kind === 'chord'}
              {#key chordRevision}
                <div class="chord-reading" class:fading={chordFading}>
                  <p class="chord-symbol">{displayedChord.primary}</p>
                  {#if displayedChord.alternate}
                    <p class="chord-alternate">Also {displayedChord.alternate}</p>
                  {/if}
                </div>
              {/key}
            {:else}
              <p class="chord-symbol idle" class:fading-in={idleFadingIn}>No chord</p>
            {/if}
          </div>
        {/if}
        {#if displayKeyboard}<PianoKeyboard notes={hub.liveKeys} />{/if}
      </div>
    {/if}
  </HomeTile>
  <section class="tools" aria-label="Tools">
    <div class="tile-grid">
      <HomeTile to="/metronome" title="Metronome" icon={Metronome} subtitle={tempoText}
                status={metronomeRunning ? 'on' : 'off'}>
        {#if metronomeRunning}<span class="sr-only">Metronome running</span>{/if}
      </HomeTile>
      <HomeTile to="/recordings" title="Recordings" icon={Disc3} subtitle={recordingSubtitle}
                status={recordingNow ? 'recording' : recordingPlaying ? 'on' : 'off'}>
        {#if recordingNow}
          <span class="sr-only">Recording</span>
        {:else if recordingPlaying}
          <span class="sr-only">Playing a recording</span>
        {/if}
      </HomeTile>
      <HomeTile to="/tracks" title="Tracks" icon={EighthNotes} subtitle={trackSubtitle}
                status={trackPlaying ? 'on' : 'off'}>
        {#if trackPlaying}<span class="sr-only">Track playing</span>{/if}
      </HomeTile>
      <HomeTile to="/bluetooth" title="Bluetooth" icon={Bluetooth} subtitle={bluetoothSubtitle}
                status={bluetoothActive ? 'on' : 'off'}>
        {#if bluetoothActive}<span class="sr-only">Device connected</span>{/if}
      </HomeTile>
      <HomeTile to="/practice" title="Practice" icon={ChartColumnBig} subtitle={trackingSubtitle} />
      <HomeTile to="/settings" title="Settings" icon={Settings} subtitle="Devices, controls, and system" />
    </div>
  </section>
</div>

<style>
.home-page { gap: 1.3rem; }

.instrument, .keybed { grid-column: 1 / -1; min-width: 0; }
.instrument {
  display: grid; gap: .2rem;
  min-width: 0; overflow-wrap: anywhere;
}
.instrument-head {
  display: flex; flex-wrap: wrap; align-items: flex-end;
  justify-content: space-between; gap: .1rem 1rem;
}
.instrument h1 {
  flex: 1 1 auto; min-width: 0;
  font-size: clamp(2.05rem, 5.5vw, 3.7rem); font-weight: var(--weight-bold);
  letter-spacing: -.045em; line-height: 1.04;
}
.live-message { color: var(--muted); font-size: .95rem; line-height: 1.45; }
.live-message.error { color: var(--error); }
.sound-link {
  display: inline-flex; flex: none; align-items: center; gap: .25rem; min-height: 44px;
  color: var(--accent); font-size: .98rem; font-weight: var(--weight-bold); text-decoration: none;
}
.sound-link:hover { color: var(--accent-hover); text-decoration: underline; text-underline-offset: .2em; }
.sound-link :global(svg) { width: 1rem; height: 1rem; stroke-width: 2; flex: none; }
.keybed {
  margin: .1rem calc(-1 * var(--tile-pad-x)) calc(-1 * var(--tile-pad-y));
  padding: .7rem var(--tile-pad-x) .8rem;
  background: var(--black); color: var(--on-black);
}
.chord { padding: .05rem .15rem .65rem; }
.chord.chord-only { padding-bottom: 0; }
.chord-reading {
  display: flex; flex-wrap: wrap; align-items: baseline; justify-content: flex-start;
  gap: .05rem .5rem; min-width: 0;
  transition: opacity var(--chord-half-fade, 400ms) ease-in-out;
}
.chord-reading.fading { opacity: 0; }
.chord-symbol.idle.fading-in { animation: chord-idle-in var(--chord-half-fade, 400ms) ease-in-out; }
@keyframes chord-idle-in { from { opacity: 0; } to { opacity: 1; } }
.chord-symbol {
  min-width: 0; color: var(--on-black); font-size: 1.8rem;
  font-weight: var(--weight-bold); letter-spacing: normal; line-height: 1.2; overflow-wrap: anywhere;
}
.chord-symbol.idle { color: var(--on-black-muted); }
.chord-alternate {
  flex: 0 1 auto; color: var(--on-black-muted); font-size: .9rem;
  line-height: 1.4; text-align: left; overflow-wrap: anywhere;
}

.tile-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .8rem; }

@media (max-width: 700px) {
    .instrument { display: grid; justify-items: start; gap: .05rem; }
    .instrument-head { display: grid; justify-items: start; gap: .05rem; }
    .instrument h1 { font-size: clamp(2rem, 9.5vw, 3.1rem); }
    .tile-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>

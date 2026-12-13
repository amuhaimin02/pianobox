<script lang="ts">
  import { onDestroy } from 'svelte'
  import { Minus, Play, Plus, Square } from '@lucide/svelte'
  import { beatIndex } from '../beat'
  import { advanceBeat, outputLatency } from '../clock'
  import AnimatedHeight from '../components/AnimatedHeight.svelte'
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import NumberStepper from '../components/NumberStepper.svelte'
  import PickerField from '../components/PickerField.svelte'
  import VolumeField from '../components/VolumeField.svelte'
  import { createResource, hub, problem, refreshStatus, watchError, write } from '../state.svelte.ts'

  interface Settings { bpm: number; beats: number; sound: number }
  interface SoundOption { value: number; label: string }
  const data = createResource<{
    metronome: Settings; enabled: boolean; limits: { bpm: [number, number]; beats: [number, number] }
    sounds: SoundOption[]
  }>('/metronome')
  watchError(() => data.error)
  let bpmDraft = $state<number>()
  let beatsDraft = $state<number>()
  let soundDraft = $state<number>()
  let tapMessage = $state('')
  let tapTimer: ReturnType<typeof setTimeout> | undefined
  let toggling = $state(false)
  let taps: number[] = []
  let beatFrame: number | undefined
  let bpmTimer: ReturnType<typeof setTimeout> | undefined
  let bpmSaving = false
  let bpmQueued: number | undefined
  let beatsSaving = false
  let beatsQueued: number | undefined

  const bpm = $derived(bpmDraft ?? data.data?.metronome.bpm ?? 120)
  const beats = $derived(beatsDraft ?? data.data?.metronome.beats ?? 0)
  const sound = $derived(soundDraft ?? data.data?.metronome.sound ?? 1)
  const bpmLimits = $derived(data.data?.limits.bpm ?? [30, 500] as [number, number])
  const sliderSteps = 1000
  const bpmSlider = $derived.by(() => {
    const [min, max] = bpmLimits
    const ratio = Math.log(bpm / min) / Math.log(max / min)
    return Math.round(Math.max(0, Math.min(1, ratio)) * sliderSteps)
  })
  const bpmProgress = $derived(100 * bpmSlider / sliderSteps)
  const beatLimits = $derived(data.data?.limits.beats ?? [0, 16] as [number, number])
  const beatCount = $derived(Math.max(1, beats))
  const running = $derived(Boolean(hub.status?.metronome))
  const available = $derived(Boolean(hub.status?.available))
  // Prefer the saved tempo because it changes as soon as the PATCH lands; the
  // engine status carries the same value once the audio thread sees it.
  const audioBpm = $derived(data.data?.metronome.bpm ?? hub.status?.metronome_bpm ?? 120)
  const tempoCaption = $derived(tapMessage || 'BPM · Tap to set tempo')
  const stripLabel = $derived('Metronome beat display. '
    + beatCount + (beatCount === 1 ? ' beat.' : ' beats.')
    + (running ? ' Running.' : ''))
  const soundOptions = $derived(data.data?.sounds ?? [])

  function clampBpm(value: number) {
    const [min, max] = bpmLimits
    return Math.max(min, Math.min(max, Math.round(value)))
  }

  function resetTaps() {
    taps = []
    clearTimeout(tapTimer)
    tapTimer = undefined
    tapMessage = ''
  }

  function showTapMessage(message: string) {
    clearTimeout(tapTimer)
    tapMessage = message
    tapTimer = setTimeout(() => {
      tapMessage = ''
      tapTimer = undefined
    }, 2600)
  }

  function clearTimer() {
    clearTimeout(bpmTimer)
    bpmTimer = undefined
  }

  function setBpm(value: number, immediate = false) {
    if (!data.data) return
    const next = clampBpm(value)
    bpmDraft = next
    clearTimer()
    if (immediate) void flushBpm()
    else bpmTimer = setTimeout(() => { void flushBpm() }, 110)
  }

  async function flushBpm() {
    clearTimer()
    const value = bpmDraft
    if (value === undefined) return
    bpmQueued = value
    if (bpmSaving) return
    bpmSaving = true
    try {
      while (bpmQueued !== undefined) {
        const next = bpmQueued
        bpmQueued = undefined
        await write('/metronome', { bpm: next }, 'PATCH')
        await data.refresh()
        if (bpmQueued === undefined && bpmDraft === next) bpmDraft = undefined
      }
    } catch (failure) {
      problem(failure)
      bpmDraft = undefined
      await data.refresh().catch(() => {})
    } finally {
      bpmSaving = false
    }
  }

  function stepTempo(delta: number) {
    resetTaps()
    setBpm(bpm + delta, true)
  }

  function onSlider(event: Event) {
    resetTaps()
    const position = (event.target as HTMLInputElement).valueAsNumber
    if (!Number.isFinite(position)) return
    const [min, max] = bpmLimits
    setBpm(min * Math.pow(max / min, position / sliderSteps))
  }

  function onSliderKeydown(event: KeyboardEvent) {
    if (event.key === 'ArrowLeft' || event.key === 'ArrowDown') {
      event.preventDefault()
      stepTempo(-1)
    } else if (event.key === 'ArrowRight' || event.key === 'ArrowUp') {
      event.preventDefault()
      stepTempo(1)
    }
  }

  function onSliderEnd() {
    clearTimer()
    void flushBpm()
  }

  async function changeBeats(value: number) {
    beatsDraft = value
    beatsQueued = value
    if (beatsSaving) return
    beatsSaving = true
    try {
      while (beatsQueued !== undefined) {
        const next = beatsQueued
        beatsQueued = undefined
        await write('/metronome', { beats: next }, 'PATCH')
        await data.refresh()
        if (beatsQueued === undefined && beatsDraft === next) beatsDraft = undefined
      }
    } catch (failure) {
      problem(failure)
      beatsDraft = undefined
      beatsQueued = undefined
      await data.refresh().catch(() => {})
    } finally {
      beatsSaving = false
    }
  }

  async function changeSound(value: string | number) {
    const next = Number(value)
    if (!Number.isFinite(next)) return
    soundDraft = next
    try {
      await write('/metronome', { sound: next }, 'PATCH')
      await data.refresh()
    } catch (failure) {
      problem(failure)
      await data.refresh().catch(() => {})
    } finally {
      soundDraft = undefined
    }
  }

  async function toggle() {
    if (toggling) return
    toggling = true
    try {
      await write('/metronome/play', { enabled: !running })
      await refreshStatus()
    } catch (failure) {
      problem(failure)
    } finally {
      toggling = false
    }
  }

  function tap() {
    if (!data.data) return
    const now = performance.now()
    if (now - (taps.at(-1) ?? 0) > 3000) taps = []
    taps = [...taps, now].slice(-8)
    if (taps.length < 2) {
      showTapMessage('Tap again to set the tempo.')
      return
    }
    const intervals = taps.slice(1).map((time, index) => time - taps[index]).slice(-4).sort((a, b) => a - b)
    const middle = Math.floor(intervals.length / 2)
    const interval = intervals.length % 2 ? intervals[middle] : (intervals[middle - 1] + intervals[middle]) / 2
    const next = clampBpm(60000 / interval)
    showTapMessage('Tempo set to ' + next + ' BPM.')
    setBpm(next, true)
  }

  // The engine publishes its click count and phase so the marker follows the
  // audio instead of a free-running browser timer that drifts and resets on load.
  // Advance an absolute phase at the tempo the engine reports, and only snap it
  // when the engine disagrees by more than a fraction of a beat.
  let beatNow = $state(performance.now())
  let absolutePhase = 0
  let lastBeatTick = performance.now()
  let beatSynced = false

  function startBeatClock() {
    if (beatFrame !== undefined) return
    lastBeatTick = performance.now()
    function tick(now: number) {
      const elapsed = Math.min(0.25, Math.max(0, (now - lastBeatTick) / 1000))
      lastBeatTick = now
      absolutePhase = advanceBeat(absolutePhase, audioBpm, elapsed)
      beatNow = now
      beatFrame = requestAnimationFrame(tick)
    }
    beatFrame = requestAnimationFrame(tick)
  }

  function stopBeatClock() {
    if (beatFrame !== undefined) cancelAnimationFrame(beatFrame)
    beatFrame = undefined
  }

  const activeBeat = $derived.by(() => {
    beatNow
    return running ? beatIndex(absolutePhase, beatCount) : -1
  })

  $effect(() => {
    if (!running) {
      stopBeatClock()
      beatSynced = false
      return
    }
    const beat = hub.status?.metronome_beat
    const phase = hub.status?.metronome_phase
    const age = hub.status?.engine_age ?? 0
    const at = hub.statusAt - age * 1000
    const tempo = hub.status?.metronome_bpm ?? audioBpm
    const now = performance.now()
    const latency = outputLatency(hub.status?.buffer, hub.status?.periods)
    const target = (typeof beat === 'number' && beat > 0 ? beat - 1 : 0)
      + (typeof phase === 'number' ? Math.min(1, Math.max(0, phase)) : 0)
      + Math.max(0, now - at) / 1000 * tempo / 60
      - latency * tempo / 60
    const predicted = advanceBeat(absolutePhase, audioBpm,
                                  Math.max(0, now - lastBeatTick) / 1000)
    if (!beatSynced || Math.abs(target - predicted) > 0.2) {
      absolutePhase = target
      lastBeatTick = now
      beatSynced = true
    }
    beatNow = now
    startBeatClock()
  })

  onDestroy(() => {
    stopBeatClock()
    clearTimer()
    clearTimeout(tapTimer)
  })
</script>

<section class="page page-split metronome-page">
  <aside class="page-side">
    <AnimatedHeight>
    {#if data.data}
      <Card class="metronome-card" aria-label="Metronome controls">
        <VolumeField label="Metronome volume" volumeKey="metronome" />

        <div class="tempo">
          <button type="button" class="step" aria-label="Decrease tempo"
                  disabled={bpm <= bpmLimits[0]} onclick={() => stepTempo(-1)}>
            <Minus aria-hidden="true" />
          </button>
          <button type="button" class="tempo-value" class:running onclick={tap}>
            <span class="sr-only">Tempo</span>
            <span class="tempo-number">{bpm}</span>
            <span class="tempo-caption" aria-live="polite">{tempoCaption}</span>
          </button>
          <button type="button" class="step" aria-label="Increase tempo"
                  disabled={bpm >= bpmLimits[1]} onclick={() => stepTempo(1)}>
            <Plus aria-hidden="true" />
          </button>
        </div>

        <div class="range-limits">
          <span aria-hidden="true">{bpmLimits[0]}</span>
          <input type="range" min="0" max={sliderSteps} step="1"
                 value={bpmSlider} style:--progress={bpmProgress + '%'}
                 aria-valuetext={bpm + ' BPM'} aria-label="Tempo slider in BPM"
                 oninput={onSlider} onchange={onSliderEnd} onkeydown={onSliderKeydown}>
          <span aria-hidden="true">{bpmLimits[1]}</span>
        </div>

        <div class="beat-strip" style:--beat-count={beatCount}
             role="img" aria-label={stripLabel}>
          {#each Array.from({ length: beatCount }, (_, index) => index + 1) as beat (beat)}
            <span class="beat" class:accent={beats > 0 && beat === 1}
                  class:current={running && activeBeat === beat - 1}></span>
          {/each}
        </div>

        <button type="button" class="primary metronome-transport"
                disabled={!available || toggling} onclick={toggle}>
          {#if running}<Square aria-hidden="true" />{:else}<Play aria-hidden="true" />{/if}
          {running ? 'Stop' : 'Start'}
        </button>
      </Card>
    {:else}
      <Card class="metronome-card" aria-label="Metronome controls">
        <CardState state={data.error && !data.loading ? 'error' : 'loading'}
                   message={data.error && !data.loading
                     ? 'Couldn’t load the metronome.' : 'Loading metronome…'}
                   retry={data.refresh} />
      </Card>
    {/if}
    </AnimatedHeight>
  </aside>

  <div class="page-main">
    <AnimatedHeight>
    {#if data.data}
      <Card class="click-settings" title="Metronome settings">
        <div class="click-fields">
          <div class="beats-field">
            <NumberStepper label="Beats per bar" value={beats}
                           min={beatLimits[0]} max={beatLimits[1]}
                           onchange={changeBeats} />
            <p class="card-note">Set 0 for a plain click with no accent.</p>
          </div>
          <PickerField label="Sound" value={sound} options={soundOptions}
                       title="Click sound" noun="sound"
                       description="Search the click sounds."
                       onchange={changeSound} />
        </div>
      </Card>
    {/if}
    </AnimatedHeight>
  </div>
</section>

<style>
:global(.metronome-card) { display: grid; gap: 1rem; align-content: start; }
.tempo {
  display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center;
  justify-items: center; gap: .4rem;
}
.tempo-value {
  display: grid; justify-items: center; width: 100%; min-width: 0;
  padding: .1rem .4rem; border-radius: var(--radius); background: transparent;
  color: var(--ink);
}
.tempo-value:hover { background: transparent; }
.tempo-value:active { background: var(--surface-hover); }
.tempo-number {
  color: inherit; font-size: clamp(4.35rem, 9vw, 6.6rem); font-weight: var(--weight-bold);
  line-height: .95; font-variant-numeric: tabular-nums;
  transition: color .15s ease;
}
.tempo-value.running .tempo-number { color: var(--accent); }
.tempo-caption {
  min-height: 1.15em; margin-top: .45rem; color: var(--muted); font-size: .8rem;
  font-weight: var(--weight-bold); letter-spacing: .04em; text-align: center;
}
.step {
  display: grid; place-items: center; width: clamp(2.8rem, 7vw, 3.45rem);
  height: clamp(2.8rem, 7vw, 3.45rem); padding: 0;
}
.step :global(svg) { width: 1.45rem; height: 1.45rem; stroke-width: 1.8; }
.range-limits {
  display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center;
  gap: .7rem; margin: .1rem 0 .15rem; color: var(--muted);
  font-size: .85rem; font-variant-numeric: tabular-nums;
}
.beat-strip {
  display: grid; grid-template-columns: repeat(var(--beat-count, 4), minmax(0, 1fr));
  justify-items: center; align-items: center; gap: 8px;
  min-height: 4.55rem; padding: .6rem .8rem;
  border-radius: var(--radius); background: var(--black);
}
.beat {
  width: 10px; height: 28px; border-radius: 3px; background: #aaa399;
  transition: width .02s ease, height .02s ease, background-color .02s ease, box-shadow .02s ease;
}
.beat.accent { height: 36px; background: var(--accent-on-black-muted); }
.beat.current {
  width: 14px; height: 36px;
  background: var(--on-black);
  box-shadow: 0 0 0 2px var(--black), 0 0 0 4px var(--on-black);
}
.beat.current.accent {
  height: 44px;
  background: var(--accent-on-black-vivid);
  box-shadow: 0 0 0 2px var(--black), 0 0 0 4px var(--accent-on-black-vivid);
}
.metronome-transport {
  width: 100%; min-height: 3.4rem; margin-top: .15rem;
  font-size: 1.05rem; gap: .55rem;
}
.metronome-transport :global(svg) { width: 1.15rem; height: 1.15rem; stroke-width: 2; }
:global(.click-settings) { display: grid; gap: 1rem; align-content: start; }
.click-fields { display: grid; gap: 1rem; }
.beats-field { display: grid; gap: .3rem; }

@media (max-width: 700px) {
    :global(.metronome-card),
  :global(.click-settings) { padding: .9rem; }
    .tempo { gap: .25rem; }
    .tempo-number { font-size: clamp(4.2rem, 22vw, 5.8rem); }
      .beat-strip { min-height: 4.55rem; }
}

@media (prefers-reduced-motion: reduce) {
  .beat { transition: none; }
}
</style>

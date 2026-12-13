<script lang="ts">
  import { ArrowRight, Check, Play, RotateCcw, WandSparkles } from '@lucide/svelte'
  import AnimatedHeight from '../components/AnimatedHeight.svelte'
  import BassTreblePreview from '../components/BassTreblePreview.svelte'
  import CalibrationCurve from '../components/CalibrationCurve.svelte'
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import ConfirmButton from '../components/ConfirmButton.svelte'
  import DialogActions from '../components/DialogActions.svelte'
  import Modal from '../components/Modal.svelte'
  import Switch from '../components/Switch.svelte'
  import { movePoint, pointLabels, velocityAverage, type Color, type Point } from '../calibration'
  import { createMidiNotes } from '../midi.svelte.ts'
  import { link } from '../router.svelte.ts'
  import { createResource, hub, inform, invalidate, problem, watchError, write } from '../state.svelte.ts'

  interface Curve { mode: 'off' | 'split'; white: Point[]; black: Point[]; bass_treble: number }
  interface CalibrationResult { white?: Point[]; black?: Point[] }
  type Dynamic = 'soft' | 'medium' | 'firm'
  const dynamics: Dynamic[] = ['soft', 'medium', 'firm']
  const names = ['Play softly (pp)', 'Play at medium strength (mf)', 'Play firmly (ff)']
  const boxLabels = ['Soft', 'Medium', 'Hard'] as const
  const boxDynamics = ['pp', 'mf', 'ff'] as const
  const blackKeys = new Set([1, 3, 6, 8, 10])
  // Mirrors VELOCITY_MIN_NOTES in runtime/velocity.py.
  const notesPerColor = 5
  const data = createResource<Curve>('/settings/velocity')
  watchError(() => data.error)
  let draft = $state<Curve>()
  let responsePreview = $state<number>()
  let active = $state<Color>('white')
  let busy = $state(false)
  let open = $state(false)
  let step = $state(-1)
  let review = $state<CalibrationResult>()
  let lastVelocity = $state<number>()
  let capture = $state<Record<Dynamic, { white: number[]; black: number[] }>>(makeCapture())
  const midi = createMidiNotes()
  watchError(() => midi.error)

  $effect(() => {
    const value = data.data
    if (value) draft = structuredClone(value)
  })
  $effect(() => {
    if (!open) midi.stop()
  })

  const enabled = $derived(draft?.mode === 'split')
  const response = $derived(responsePreview ?? draft?.bass_treble ?? 0)
  const responseLabel = $derived(response ? response + '%' : 'Off')
  const activePoints = $derived(draft?.[active] ?? [])
  const current = $derived(dynamics[step] ? capture[dynamics[step]] : undefined)
  const ready = $derived((current?.white.length ?? 0) >= notesPerColor
    && (current?.black.length ?? 0) >= notesPerColor)
  const boxes = $derived(dynamics.map((name, index) => {
    const values = capture[name]
    return {
      name,
      label: boxLabels[index],
      dynamic: boxDynamics[index],
      average: velocityAverage([...values.white, ...values.black]),
      white: velocityAverage(values.white),
      black: velocityAverage(values.black),
    }
  }))

  function makeCapture(): Record<Dynamic, { white: number[]; black: number[] }> {
    return {
      soft: { white: [], black: [] },
      medium: { white: [], black: [] },
      firm: { white: [], black: [] },
    }
  }

  function capital(color: Color) {
    return color === 'white' ? 'White' : 'Black'
  }

  function previewPoint(index: number, value: number) {
    if (!draft || !enabled) return
    draft[active] = movePoint(draft[active], index, value)
  }

  const responseId = $props.id()
  let queued: Partial<Curve> | undefined
  let saving = $state(false)
  async function persist(changes: Partial<Curve>) {
    queued = { ...queued, ...changes }
    if (saving) return
    saving = true
    busy = true
    try {
      while (queued) {
        const next = queued
        queued = undefined
        await write('/settings/velocity', next, 'PATCH')
        await data.refresh()
        if (responsePreview === next.bass_treble) responsePreview = undefined
        invalidate()
      }
    } catch (error) {
      problem(error)
      queued = undefined
      responsePreview = undefined
      await data.refresh().catch(() => {})
    } finally {
      saving = false
      busy = false
    }
  }

  function commit() {
    if (!draft || !enabled) return
    const color = active
    void persist({ [color]: draft[color].map(point => [...point] as Point) })
  }

  function commitResponse(value: number) {
    responsePreview = value
    void persist({ bass_treble: value })
  }

  async function setEnabled(on: boolean) {
    if (!draft) return
    draft.mode = on ? 'split' : 'off'
    busy = true
    try {
      await write('/settings/velocity', { mode: draft.mode }, 'PATCH')
      await data.refresh()
      invalidate()
      inform(on ? 'Calibration turned on.' : 'Calibration turned off. Your curves are kept.')
    } catch (error) {
      problem(error)
      await data.refresh().catch(() => {})
    } finally {
      busy = false
    }
  }

  async function resetCurve() {
    if (!draft) return
    const color = active
    const points = draft[color].map(([input]) => [input, input] as Point)
    draft[color] = points
    busy = true
    try {
      await write('/settings/velocity', { [color]: points }, 'PATCH')
      await data.refresh()
      invalidate()
      inform(`${capital(color)}-key curve reset.`)
    } catch (error) {
      problem(error)
      await data.refresh().catch(() => {})
    } finally {
      busy = false
    }
  }

  function clearCalibration() {
    midi.stop()
    capture = makeCapture()
    lastVelocity = undefined
    step = -1
    review = undefined
    midi.error = ''
  }

  function launch() {
    if (!enabled) return
    clearCalibration()
    open = true
  }

  function collect(next: number) {
    step = next
    lastVelocity = undefined
    const values = capture[dynamics[next]]
    values.white.splice(0)
    values.black.splice(0)
    void midi.start(note => {
      if (!Number.isInteger(note.key) || note.key < 0 || note.key > 127
          || !Number.isInteger(note.velocity) || note.velocity < 1 || note.velocity > 127) return
      lastVelocity = note.velocity
      values[blackKeys.has(note.key % 12) ? 'black' : 'white'].push(note.velocity)
    }, { previewSamples: true })
  }

  function samples() {
    return Object.fromEntries(dynamics.map(name => [name, capture[name]]))
  }

  async function advance() {
    if (step < 2) {
      collect(step + 1)
      return
    }
    midi.stop()
    step = 3
    busy = true
    try {
      const result = await write<CalibrationResult>('/velocity-calibration', {
        samples: samples(),
        save: false,
      })
      if (!result.white || !result.black) throw new Error('The calibration result was incomplete.')
      review = { white: result.white, black: result.black }
    } catch (error) {
      problem(error)
      step = 2
    } finally {
      busy = false
    }
  }

  async function apply() {
    if (!review?.white || !review.black) return
    busy = true
    try {
      await write('/settings/velocity', { white: review.white, black: review.black }, 'PATCH')
      open = false
      await data.refresh()
      invalidate()
      inform('Key calibration saved.')
    } catch (error) {
      problem(error)
    } finally {
      busy = false
    }
  }
</script>

{#snippet averageBoxes(highlight: number)}
  <div class="calibration-boxes">
    {#each boxes as box, index (box.name)}
      <div class="calibration-box" class:active={index === highlight}
           class:complete={box.average !== undefined}
           aria-current={index === highlight ? 'step' : undefined}>
        <span class="calibration-box-label">{box.label} <em>{box.dynamic}</em></span>
        <strong class="calibration-box-value" class:empty={box.average === undefined}>
          {box.average ?? '—'}
        </strong>
        <span class="calibration-box-detail">White {box.white ?? '–'} · Black {box.black ?? '–'}</span>
      </div>
    {/each}
  </div>
{/snippet}

<section class="page settings-page">
  <AnimatedHeight class="height-stack">
  {#if draft}
    <Card class="stack" title="Key response">
      <Switch checked={enabled} disabled={busy} onchange={setEnabled}>
        <span class="setting-copy">
          <strong>Calibration</strong>
          <small>Turn on to match the sound to how hard you play.</small>
        </span>
      </Switch>
      {#if !enabled}
        <p class="card-note">
          Calibration is off. Your saved settings are kept. Turn it on to use them.
        </p>
      {/if}
      <div class="segmented" role="group" aria-label="Key color">
        <button type="button" class="segment" aria-pressed={active === 'white'}
                disabled={busy || !enabled} onclick={() => active = 'white'}>
          <span class="key-dot" aria-hidden="true"></span> White keys
        </button>
        <button type="button" class="segment" aria-pressed={active === 'black'}
                disabled={busy || !enabled} onclick={() => active = 'black'}>
          <span class="key-dot black" aria-hidden="true"></span> Black keys
        </button>
      </div>
      <CalibrationCurve mode={draft.mode} white={draft.white} black={draft.black}
                        color={active} disabled={busy || !enabled}
                        onpreview={previewPoint} oncommit={commit} />
      <p class="card-note">
        Drag the Soft, Medium, or Hard point, or use the arrow keys, to shape the response.
        The dashed diagonal is the linear (uncalibrated) response.
      </p>
      <ul class="calibration-points">
        {#each activePoints as point, index (point[0])}
          <li>
            <span class="key-dot" class:black={active === 'black'} aria-hidden="true"></span>
            <span>{pointLabels[index]}</span>
            <span class="value">{point[0]} → {point[1]}</span>
          </li>
        {/each}
      </ul>
      <DialogActions>
        <ConfirmButton label={'Reset ' + active + '-key curve'} icon={RotateCcw}
                       disabled={busy || !enabled}
                       description={`The ${active}-key response goes back to the default.`}
                       confirm={resetCurve} />
        <button class="primary" disabled={busy || !enabled || !hub.status?.available || !hub.status?.midi_input}
                onclick={launch}>
          <WandSparkles class="button-icon" aria-hidden="true" />
          Auto-calibrate keys
        </button>
      </DialogActions>
      {#if !hub.status?.available}
        <p class="card-note">
          Auto-calibrate needs audio. Reconnect the output in
          <a href="/settings/devices" use:link>Devices</a> to use it.
        </p>
      {:else if !hub.status?.midi_input}
        <p class="card-note">
          Connect a MIDI input in <a href="/settings/devices" use:link>Devices</a> to auto-calibrate.
        </p>
      {/if}
    </Card>
    <Card class="stack" title="Bass–treble response">
      <div class="range-field" class:disabled={!enabled}>
        <div class="range-head">
          <label for={responseId}>Amount</label>
          <output for={responseId}>{responseLabel}</output>
        </div>
        <input id={responseId} type="range" min="0" max="100" step="5" value={response}
               style:--progress={response + '%'} disabled={!enabled || (busy && !saving)}
               aria-label="Bass–treble response amount" aria-valuetext={responseLabel}
               aria-describedby={responseId + '-help'}
               oninput={(event) => responsePreview = event.currentTarget.valueAsNumber}
               onchange={(event) => commitResponse(event.currentTarget.valueAsNumber)}>
        <p class="card-note" id={responseId + '-help'}>
          Higher amounts make bass keys less sensitive and treble keys more sensitive.
        </p>
      </div>
      <BassTreblePreview amount={enabled ? response : 0} />
    </Card>
  {:else}
    <Card class="stack" title="Key response">
      <CardState state={data.error && !data.loading ? 'error' : 'loading'}
                 message={data.error && !data.loading
                   ? 'Couldn’t load calibration.' : 'Loading calibration…'}
                 retry={data.refresh} />
    </Card>
  {/if}
  </AnimatedHeight>
  <Modal bind:open title="Auto-calibrate keys" {busy}>
    {#if step === -1}
      {@render averageBoxes(-1)}
      <p>In each round, play across the keyboard at the strength shown, using both white and black keys.</p>
      {#if !hub.status?.midi_input}
        <p>Connect a MIDI input in <a href="/settings/devices" use:link>Devices</a> first.</p>
      {/if}
      <DialogActions>
        <button class="primary" disabled={!hub.status?.available || !hub.status?.midi_input || busy}
                onclick={() => collect(0)}>
          <Play class="button-icon" aria-hidden="true" />
          Start
        </button>
      </DialogActions>
    {:else if step < 3}
      <div class="calibration-progress">
        <span>Round {step + 1} of 3</span>
        <span>{boxLabels[step]}</span>
      </div>
      {@render averageBoxes(step)}
      <div class="calibration-instruction">
        <h3>{names[step]}</h3>
        <p class="card-note">Play across the keyboard, using both white and black keys.</p>
      </div>
      <div class="calibration-live" role="status">
        <span class="calibration-last">
          {lastVelocity === undefined ? 'Waiting for notes…' : 'Last velocity ' + lastVelocity}
        </span>
      </div>
      <DialogActions>
        {#snippet extra()}
          {#if !midi.listening}
            <button disabled={busy} onclick={() => collect(step)}>
              <RotateCcw class="button-icon" aria-hidden="true" />
              Try again
            </button>
          {/if}
        {/snippet}
        <button class="primary" disabled={!ready || busy} onclick={advance}>
          {#if step === 2}<Check class="button-icon" aria-hidden="true" />{:else}<ArrowRight class="button-icon" aria-hidden="true" />{/if}
          {step === 2 ? 'Finish' : 'Next'}
        </button>
      </DialogActions>
    {:else}
      {@render averageBoxes(-1)}
      <p class="card-note">
        {review
          ? 'Here’s what was measured. Apply to save, or start over.'
          : 'Checking the captured notes…'}
      </p>
      <DialogActions>
        {#snippet extra()}
          <button disabled={busy} onclick={clearCalibration}>
            <RotateCcw class="button-icon" aria-hidden="true" />
            Start over
          </button>
        {/snippet}
        <button class="primary" disabled={!review || busy} onclick={apply}>
          <Check class="button-icon" aria-hidden="true" />
          Apply
        </button>
      </DialogActions>
    {/if}
  </Modal>
</section>

<style>
.segmented {
  display: flex; gap: .2rem; width: fit-content; max-width: 100%; padding: .22rem;
  border-radius: 9px; background: var(--surface);
}
.segment {
  display: inline-flex; align-items: center; gap: .4rem; min-height: 2.75rem;
  padding: .35rem .9rem; border: 0; border-radius: var(--radius-sm); background: transparent;
  color: var(--muted); font-size: .95rem; font-weight: var(--weight-bold);
}
.segment:hover { background: var(--surface-hover); color: var(--ink); }
.segment[aria-pressed=true] { background: var(--accent-soft); color: var(--accent-soft-ink); }

.calibration-progress {
  display: flex; align-items: baseline; justify-content: space-between; gap: .5rem;
  color: var(--muted); font-size: .84rem; font-weight: var(--weight-bold);
}
.calibration-boxes {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .5rem;
}
.calibration-box {
  display: grid; gap: .1rem; min-width: 0; padding: .6rem .4rem;
  border-radius: var(--radius-sm); background: var(--paper); text-align: center;
  box-shadow: inset 0 0 0 1px transparent;
}
.calibration-box.complete { background: var(--surface-hover); }
.calibration-box.active {
  background: var(--accent-soft); box-shadow: inset 0 0 0 1px var(--accent);
}
.calibration-box-label {
  color: var(--muted); font-size: .72rem; font-weight: var(--weight-bold);
  letter-spacing: .08em; text-transform: uppercase;
}
.calibration-box-label em { font-style: normal; font-weight: var(--weight-normal); opacity: .7; }
.calibration-box-value {
  font-size: 1.45rem; font-variant-numeric: tabular-nums; line-height: 1.2;
}
.calibration-box-value.empty { color: var(--muted); }
.calibration-box-detail {
  color: var(--muted); font-size: .72rem; font-variant-numeric: tabular-nums;
}
.calibration-instruction { display: grid; gap: .15rem; }
.calibration-live {
  display: flex; flex-wrap: wrap; align-items: center; gap: .35rem .5rem;
  color: var(--muted); font-size: .8rem; font-variant-numeric: tabular-nums;
}
.calibration-live .calibration-last {
  color: var(--ink); font-weight: var(--weight-bold);
}

.key-dot { flex: none; width: .65rem; height: .65rem; border-radius: 50%; background: var(--accent); }
.key-dot.black { background: var(--ink); }
.calibration-points { display: grid; gap: .2rem; padding: 0; margin: 0; list-style: none; }
.calibration-points li {
  display: flex; align-items: center; gap: .55rem; min-height: 2rem; padding-inline: .15rem;
}
.calibration-points .value {
  margin-inline-start: auto; color: var(--muted); font-variant-numeric: tabular-nums;
}
</style>

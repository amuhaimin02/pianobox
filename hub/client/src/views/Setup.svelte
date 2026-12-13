<script lang="ts">
  import { tick } from 'svelte'
  import { cubicOut } from 'svelte/easing'
  import { fade, fly } from 'svelte/transition'
  import { MOTION, motion } from '../motion.ts'
  import {
    ArrowLeft, Check, ChevronRight, Disc3, KeyboardMusic, Plus, Volume2,
  } from '@lucide/svelte'
  import AnimatedHeight from '../components/AnimatedHeight.svelte'
  import AudioMidiFields from '../components/AudioMidiFields.svelte'
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import DialogActions from '../components/DialogActions.svelte'
  import Imports from '../components/Imports.svelte'
  import InstrumentDialog from '../components/InstrumentDialog.svelte'
  import Modal from '../components/Modal.svelte'
  import PianoKeyboard from '../components/PianoKeyboard.svelte'
  import PickerField from '../components/PickerField.svelte'
  import { createDraft } from '../draft.svelte.ts'
  import { navigate, link, router } from '../router.svelte.ts'
  import {
    command, createResource, hub, problem, refreshStatus, watchError, write,
  } from '../state.svelte.ts'
  import type { Instrument, Library, Output, Selection } from '../types'

  interface DeviceData {
    output: string
    midi_input: string
    outputs: Output[]
    inputs: string[]
  }

  const steps = ['Welcome', 'Connect your gear', 'Add your first sound', 'You’re ready'] as const

  const devices = createResource<DeviceData>('/settings/devices')
  const libraries = createResource<{ libraries: Library[] }>('/libraries?summary=1')
  const instruments = createResource<{ instruments: Instrument[] }>('/instruments')
  const summary = createResource<{ selection: Selection }>('/live/summary')
  watchError(() => devices.error)
  watchError(() => libraries.error)
  watchError(() => instruments.error)
  watchError(() => summary.error)

  const deviceForm = createDraft('/settings/devices', () => devices.data,
    value => ({ output: value.output, midi_input: value.midi_input }), devices.refresh, true)

  const outputs = $derived(hub.status?.outputs ?? devices.data?.outputs ?? [])
  const inputs = $derived(hub.status?.inputs ?? devices.data?.inputs ?? [])
  const selectedOutputId = $derived(hub.status?.output || devices.data?.output || '')
  const selectedOutput = $derived(outputs.find(output => output.id === selectedOutputId))
  const selectedInput = $derived(hub.status?.midi_input || devices.data?.midi_input || '')
  const selection = $derived(hub.status?.available
    ? { kind: hub.status.active_kind, id: hub.status.active }
    : summary.data?.selection)
  const activeInstrument = $derived(selection?.kind === 'instrument'
    ? instruments.data?.instruments.find(item => item.id === selection?.id)
    : undefined)
  const activeName = $derived(activeInstrument?.name
    || (selection?.kind === 'preset' ? 'Preset selected' : ''))
  const libraryList = $derived(libraries.data?.libraries ?? [])
  const instrumentList = $derived(instruments.data?.instruments ?? [])
  const instrumentOptions = $derived(instrumentList.map(instrument => ({
    value: instrument.id,
    label: instrument.name,
    group: libraryName(instrument.library),
    preview: { selection: { kind: 'instrument', id: instrument.id } } as const,
  })))
  const displayKeys = $derived(hub.status?.general?.keyboard !== false
    || hub.status?.general?.chords !== false)
  const alreadyComplete = $derived(hub.status?.setup?.complete === true)
  const exitPath = $derived(router.query.restart ? '/settings' : '/')

  let step = $state(0)
  let heading: HTMLElement | undefined = $state()
  let finishing = $state(false)
  let confirmClose = $state(false)
  let importOpen = $state(false)
  let instrumentOpen = $state(false)
  let played = $state(false)
  let previousDevices = ''
  const last = steps.length - 1

  $effect(() => {
    const key = JSON.stringify([hub.status?.outputs, hub.status?.inputs])
    if (previousDevices && key !== previousDevices) void devices.refresh()
    previousDevices = key
  })

  $effect(() => {
    if (hub.liveKeys.length) played = true
  })

  function go(index: number) {
    step = Math.max(0, Math.min(last, index))
    void tick().then(() => heading?.focus())
  }

  function setMidiInput(value: string | number) {
    if (!deviceForm.draft) return
    deviceForm.draft.midi_input = String(value)
    deviceForm.apply()
  }

  function setOutput(value: string | number) {
    if (!deviceForm.draft) return
    deviceForm.draft.output = String(value)
    deviceForm.apply()
  }

  function libraryName(id: string) {
    return libraryList.find(item => item.id === id)?.name ?? id
  }

  async function chooseInstrument(value: string | number) {
    const id = Number(value)
    if (Number.isInteger(id) && id > 0) await command('/play', { kind: 'instrument', id })
  }

  function askClose() {
    confirmClose = true
  }

  async function closeGuide() {
    confirmClose = false
    await completeSetup()
  }

  async function completeSetup() {
    if (finishing) return
    finishing = true
    try {
      if (!alreadyComplete) {
        await write('/setup', { complete: true }, 'PATCH')
        await refreshStatus()
      }
      await navigate(exitPath, { replace: true })
    } catch (error) {
      problem(error)
    } finally {
      finishing = false
    }
  }
</script>

<section class="page setup-page">
  <div class="setup-step" bind:this={heading} tabindex="-1" role="group" aria-label={steps[step]}>
    <Card class="stack" title={'Step ' + (step + 1) + ' of ' + steps.length}>
      <p class="setup-title">{#key step}<span in:fade={{ duration: motion(MOTION.panel) }}>{steps[step]}</span>{/key}</p>

      <AnimatedHeight>
      {#key step}
      <div class="setup-body" in:fly={{ y: 6, duration: motion(MOTION.panel), easing: cubicOut }}>
      {#if step === 0}
        <ul class="setup-checklist">
          <li>
            <span class="settings-icon" aria-hidden="true"><Volume2 /></span>
            <span class="row-body">
              <strong>Audio output</strong>
              <small>{selectedOutput?.name ?? 'Not selected yet'}</small>
            </span>
            {#if selectedOutput}<span class="check" aria-hidden="true"><Check /></span>{/if}
          </li>
          <li>
            <span class="settings-icon" aria-hidden="true"><KeyboardMusic /></span>
            <span class="row-body">
              <strong>MIDI input</strong>
              <small>{selectedInput || 'Not selected yet'}</small>
            </span>
            {#if selectedInput}<span class="check" aria-hidden="true"><Check /></span>{/if}
          </li>
          <li>
            <span class="settings-icon" aria-hidden="true"><Disc3 /></span>
            <span class="row-body">
              <strong>First sound</strong>
              <small>{activeName || 'Not selected yet'}</small>
            </span>
            {#if activeName}<span class="check" aria-hidden="true"><Check /></span>{/if}
          </li>
        </ul>
      {:else if step === 1}
        {#if deviceForm.draft}
          {@const draft = deviceForm.draft}
          <AudioMidiFields output={draft.output} midiInput={draft.midi_input}
                           {outputs} {inputs} disabled={deviceForm.busy}
                           onoutput={setOutput} onmidi={setMidiInput} />
          {#if !inputs.length}
            <p class="card-note">No MIDI inputs found. Connect the keyboard and the list will update.</p>
          {/if}
          {#if !outputs.length}
            <p class="card-note">No audio outputs found. Check the cable and that your speakers or audio interface are on.</p>
          {/if}
          <p class="card-note">
            {#if hub.status?.available}
              Audio is ready. These choices are saved.
            {:else}
              Audio is still starting. You can choose devices now; the list updates when audio is ready.
            {/if}
          </p>
        {:else}
          <CardState state={devices.error && !devices.loading ? 'error' : 'loading'}
                     message={devices.error && !devices.loading
                       ? 'Couldn’t load audio and MIDI settings.' : 'Loading audio and MIDI settings…'}
                     retry={devices.refresh} />
        {/if}
      {:else if step === 2}
        {#if !libraries.data && libraries.loading}
          <CardState state="loading" message="Loading sample archives…" />
        {:else if !libraries.data && libraries.error}
          <CardState state="error" message="Couldn’t load sample archives."
                     retry={libraries.refresh} />
        {:else if !libraryList.length}
          <CardState state="empty"
                     message="No sample archives yet. Add a ZIP, RAR, 7z, or TAR archive of SFZ instruments.">
            <button type="button" class="primary" onclick={() => importOpen = true}>
              <Plus class="button-icon" aria-hidden="true" />
              Add sample archive
            </button>
          </CardState>
        {:else}
          <div class="inline">
            <button type="button" onclick={() => importOpen = true}>
              <Plus class="button-icon" aria-hidden="true" />
              Add sample archive
            </button>
            {#if instrumentList.length}
              <button type="button" onclick={() => instrumentOpen = true}>
                <Plus class="button-icon" aria-hidden="true" />
                Add instrument
              </button>
            {/if}
          </div>
          {#if instrumentList.length}
            <div class="fields single">
              <PickerField label="Instrument" value={activeInstrument?.id ?? ''}
                           options={instrumentOptions} noun="instrument"
                           emptyMessage="No instruments match your search."
                           onchange={chooseInstrument} />
            </div>
          {:else if !instruments.data && instruments.error}
            <CardState state="error" message="Couldn’t load instruments."
                       retry={instruments.refresh} />
          {:else if instruments.loading || !instruments.data}
            <CardState state="loading" message="Loading instruments…" />
          {:else}
            <CardState state="empty" message="No instruments yet. Add one from a sample archive.">
              <button type="button" class="primary" onclick={() => instrumentOpen = true}>
                <Plus class="button-icon" aria-hidden="true" />
                Add instrument
              </button>
            </CardState>
          {/if}
        {/if}
        <Imports kind="library" bind:open={importOpen} />
        <InstrumentDialog bind:open={instrumentOpen} libraries={libraryList}
                          instruments={instrumentList} />
      {:else}
        <div class="summary-grid">
          <div>
            <small>Audio output</small>
            <strong>{selectedOutput?.name ?? 'None selected'}</strong>
          </div>
          <div>
            <small>MIDI input</small>
            <strong>{selectedInput || 'None selected'}</strong>
          </div>
          <div>
            <small>Sound</small>
            <strong>{activeName || 'None selected'}</strong>
          </div>
        </div>
        {#if !hub.status?.available}
          <p class="card-note">
            Audio is offline. You can finish setup now and check the output later in
            <a href="/settings/devices" use:link>Devices</a>.
          </p>
        {:else if !hub.status.midi_input}
          <p class="card-note">
            No MIDI input is selected.
            <a href="/settings/devices" use:link>Choose a MIDI input in Devices</a>
            to test the keyboard.
          </p>
        {:else if displayKeys}
          <div class="keybed"><PianoKeyboard notes={hub.liveKeys} /></div>
          <p class:ok={played} role="status">
            {played ? 'Keyboard responding. You are ready to play.' : 'Play a note on your keyboard.'}
          </p>
        {:else}
          <p class="card-note">
            Held-key display is off. Turn it back on in
            <a href="/settings/general" use:link>Settings → General</a> if you want to see notes here.
          </p>
        {/if}
        <ul class="tips">
          <li>Use the <strong>Volume</strong> button in the top bar to set the master volume.</li>
          <li>Open <a href="/settings" use:link>Settings</a> any time to change devices, shortcuts, or calibration.</li>
          <li>Bookmark this address to open the Hub from another device on your network.</li>
        </ul>
      {/if}
      </div>
      {/key}
      </AnimatedHeight>

      <DialogActions>
        {#snippet extra()}
          <button type="button" class="text-link" disabled={finishing}
                  onclick={askClose}>
            {alreadyComplete ? 'Close setup guide' : 'Skip setup'}
          </button>
        {/snippet}
        {#if step > 0}
          <button type="button" disabled={finishing} onclick={() => go(step - 1)}>
            <ArrowLeft class="button-icon" aria-hidden="true" />
            Back
          </button>
        {/if}
        {#if step < last}
          <button type="button" class="primary" disabled={finishing || deviceForm.busy}
                  onclick={() => go(step + 1)}>
            {step === 0 ? 'Start setup' : 'Continue'}
            <ChevronRight class="button-icon" aria-hidden="true" />
          </button>
        {:else}
          <button type="button" class="primary" disabled={finishing}
                  onclick={() => void completeSetup()}>
            {finishing ? 'Finishing…' : alreadyComplete ? 'Done' : 'Finish setup'}
          </button>
        {/if}
      </DialogActions>
    </Card>
  </div>

  <Modal bind:open={confirmClose} busy={finishing}
         title={alreadyComplete ? 'Close setup guide?' : 'Skip setup?'}
         description={alreadyComplete
           ? 'You can reopen the Setup guide any time from Settings → Setup guide.'
           : 'You can reopen the Setup guide any time from Settings → Setup guide. Your saved choices are kept.'}>
    <DialogActions>
      <button type="button" disabled={finishing} onclick={() => confirmClose = false}>
        Continue setup
      </button>
      <button type="button" class="primary" disabled={finishing}
              onclick={() => void closeGuide()}>
        {alreadyComplete ? 'Close guide' : 'Skip setup'}
      </button>
    </DialogActions>
  </Modal>
</section>

<style>
.setup-page { width: 100%; max-width: 46rem; margin-inline: auto; }
.setup-step { display: grid; gap: .55rem; min-width: 0; }
.setup-body { display: grid; gap: .85rem; min-width: 0; }
.setup-step:focus { outline: none; }
.setup-title {
  color: var(--ink); font-size: clamp(1.55rem, 4vw, 2.1rem); font-weight: var(--weight-bold);
  line-height: 1.1; letter-spacing: -.04em; overflow-wrap: anywhere;
}

.setup-checklist { display: grid; padding: 0; margin: 0; list-style: none; }
.setup-checklist li {
  display: flex; align-items: center; gap: .8rem; padding: .7rem 0;
}
.setup-checklist li + li { border-top: 1px solid var(--line); }
.setup-checklist .check { display: grid; place-items: center; flex: none; color: var(--green); }
.setup-checklist .check :global(svg) { width: 1.2rem; height: 1.2rem; stroke-width: 2; }

.summary-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr));
  gap: .8rem;
}
.summary-grid > div {
  display: grid; gap: .15rem; padding: .7rem .8rem;
  border-radius: var(--radius-sm); background: var(--paper);
}
.summary-grid small { font-size: .78rem; }
.summary-grid strong { overflow-wrap: anywhere; }

.keybed { padding: .3rem 0; }
.tips {
  display: grid; gap: .4rem; padding-left: 1.1rem; margin: 0;
  color: var(--muted); font-size: .88rem;
}
</style>

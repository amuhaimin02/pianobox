<script lang="ts">
  import AudioMidiFields from '../components/AudioMidiFields.svelte'
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import { createDraft } from '../draft.svelte.ts'
  import { createResource, hub, watchError } from '../state.svelte.ts'
  import type { Output, PowerSettings } from '../types'

  const deviceData = createResource<{
    output: string; midi_input: string; outputs: Output[]; inputs: string[]
  }>('/settings/devices')
  const performanceData = createResource<{
    performance: { buffer: number; periods: number; polyphony: number }
    recommended: { buffer: number; periods: number; polyphony: number }
    resolved: { buffer: number; periods: number; polyphony: number }
    buffers: number[]; periods: number[]; polyphonies: number[]
  }>('/settings/performance')
  const powerData = createResource<{
    power: PowerSettings; sleep_minutes: number[]
  }>('/settings/power')
  watchError(() => deviceData.error)
  watchError(() => performanceData.error)
  watchError(() => powerData.error)

  const deviceForm = createDraft(
    '/settings/devices', () => deviceData.data,
    value => ({ output: value.output, midi_input: value.midi_input }), deviceData.refresh, true)
  const performanceForm = createDraft(
    '/settings/performance', () => performanceData.data,
    value => ({ ...value.performance }), performanceData.refresh, true)
  const powerForm = createDraft(
    '/settings/power', () => powerData.data,
    value => ({ sleep_minutes: value.power.sleep_minutes }), powerData.refresh, true)

  const outputs = $derived(hub.status?.outputs ?? deviceData.data?.outputs ?? [])
  const inputs = $derived(hub.status?.inputs ?? deviceData.data?.inputs ?? [])
  const ms = (frames: number) => (frames / 48).toFixed(1)
  const underruns = $derived(hub.status?.xruns ?? 0)

  function setMidiInput(value: string | number) {
    if (!deviceForm.draft) return
    deviceForm.draft.midi_input = String(value)
    void deviceForm.apply()
  }
  function setOutput(value: string | number) {
    if (!deviceForm.draft) return
    deviceForm.draft.output = String(value)
    void deviceForm.apply()
  }

  let previousDevices = ''
  $effect(() => {
    const key = JSON.stringify([hub.status?.outputs, hub.status?.inputs])
    if (previousDevices && key !== previousDevices) void deviceData.refresh()
    previousDevices = key
  })
</script>

<section class="page settings-page">
  {#if deviceForm.draft}
    {@const draft = deviceForm.draft}
    <Card as="form" class="stack" title="Audio and MIDI"
          onsubmit={(event: SubmitEvent) => event.preventDefault()} onchange={() => deviceForm.apply()}>
      <AudioMidiFields output={draft.output} midiInput={draft.midi_input}
                       {outputs} {inputs} disabled={deviceForm.busy}
                       onoutput={setOutput} onmidi={setMidiInput} />
      <p class="card-note">If the selected device disconnects, it stays selected and reconnects when it’s back.</p>
    </Card>
  {:else}
    <Card class="stack" title="Audio and MIDI">
      <CardState state={deviceData.error && !deviceData.loading ? 'error' : 'loading'}
                 message={deviceData.error && !deviceData.loading
                   ? 'Couldn’t load audio and MIDI settings.' : 'Loading audio and MIDI settings…'}
                 retry={deviceData.refresh} />
    </Card>
  {/if}

  {#if performanceData.data && performanceForm.draft}
    {@const draft = performanceForm.draft}
    <Card as="form" class="stack" title="Audio performance"
          onsubmit={(event: SubmitEvent) => event.preventDefault()} onchange={() => performanceForm.apply()}>
      <p class="card-note">
        These settings are chosen automatically. Change them only if you hear delay or dropouts.
      </p>
      <div class="fields single">
        <label>Audio buffer
          <select bind:value={draft.buffer} disabled={performanceForm.busy}>
            <option value={0}>Auto ({performanceData.data.recommended.buffer} frames, about {ms(performanceData.data.recommended.buffer)} ms)</option>
            {#each performanceData.data.buffers as value (value)}
              <option value={value}>{value} frames ({ms(value)} ms)</option>
            {/each}
          </select>
          <small>Smaller buffers feel faster but need more processing power.</small>
        </label>
        <label>Buffering safety
          <select bind:value={draft.periods} disabled={performanceForm.busy}>
            <option value={0}>Auto ({performanceData.data.recommended.periods})</option>
            {#each performanceData.data.periods as value (value)}
              <option value={value}>{value}</option>
            {/each}
          </select>
          <small>Higher values are safer but add a little delay.</small>
        </label>
        <label>Notes at once
          <select bind:value={draft.polyphony} disabled={performanceForm.busy}>
            {#each performanceData.data.polyphonies as value (value)}
              <option value={value}>{value} notes</option>
            {/each}
          </select>
        </label>
      </div>
      {#if hub.status?.available}
        <small>{underruns
          ? underruns + ' audio dropout' + (underruns === 1 ? '' : 's') + ' since start'
          : 'No audio dropouts since start'}</small>
      {/if}
      <p class="card-note">
        Changing the buffer or safety setting briefly pauses audio. Changing notes at once reloads the sound.
      </p>
    </Card>
  {:else if deviceData.data}
    <Card class="stack" title="Audio performance">
      <CardState state={performanceData.error && !performanceData.loading ? 'error' : 'loading'}
                 message={performanceData.error && !performanceData.loading
                   ? 'Couldn’t load audio performance.' : 'Loading audio performance…'}
                 retry={performanceData.refresh} />
    </Card>
  {/if}

  {#if powerData.data && powerForm.draft}
    {@const draft = powerForm.draft}
    <Card as="form" class="stack" title="Idle power"
          onsubmit={(event: SubmitEvent) => event.preventDefault()}
          onchange={() => powerForm.apply()}>
      <div class="fields single">
        <label>Sleep audio
          <select bind:value={draft.sleep_minutes} disabled={powerForm.busy}>
            {#each powerData.data.sleep_minutes as value (value)}
              <option value={value}>{value === 0 ? 'Never'
                : value === 60 ? '1 hour' : value === 120 ? '2 hours'
                : value + ' minutes'}</option>
            {/each}
          </select>
          <small>
            Stops the audio engine after this long without playing. A key press,
            Bluetooth audio, or the Hub wakes it.
          </small>
        </label>
      </div>
      {#if draft.sleep_minutes}
        <p class="card-note">
          A Bluetooth MIDI app cannot wake a sleeping box. Connect it before the
          timer runs out, or use Wake in the Hub.
        </p>
      {/if}
    </Card>
  {:else}
    <Card class="stack" title="Idle power">
      <CardState state={powerData.error && !powerData.loading ? 'error' : 'loading'}
                 message={powerData.error && !powerData.loading
                   ? 'Couldn’t load idle power settings.' : 'Loading idle power settings…'}
                 retry={powerData.refresh} />
    </Card>
  {/if}
</section>

<script lang="ts">
  import NumberStepper from './NumberStepper.svelte'
  import OctaveShift from './OctaveShift.svelte'
  import { transposeLabel } from '../format'
  import { hub, problem, refreshStatus, write } from '../state.svelte.ts'
  import type { PitchSettings } from '../types'

  const defaults: PitchSettings = { transpose: 0, octave_shift: 0 }
  let shown = $state<PitchSettings>({ ...defaults })
  const disabled = $derived(!hub.status)
  let queued: Partial<PitchSettings> | undefined
  let saving = false

  $effect(() => {
    const value = hub.status?.pitch
    if (value && !saving && queued === undefined) shown = { ...value }
  })

  function change(changes: Partial<PitchSettings>) {
    shown = { ...shown, ...changes }
    queued = { ...queued, ...changes }
    void flush()
  }

  async function flush() {
    if (saving) return
    saving = true
    try {
      while (queued !== undefined) {
        const changes = queued
        queued = undefined
        const { pitch } = await write<{ pitch: PitchSettings }>('/pitch', changes, 'PATCH')
        shown = Object.assign({}, pitch, queued)
        await refreshStatus()
      }
    } catch (error) {
      problem(error)
      shown = { ...(hub.status?.pitch ?? defaults) }
      queued = undefined
    } finally {
      saving = false
    }
  }

  function setTranspose(value: number) {
    change({ transpose: value })
  }
</script>

<div class="pitch-fields">
  <OctaveShift value={shown.octave_shift} {disabled} reset
               onchange={value => change({ octave_shift: value })} />
  <NumberStepper label="Transpose" value={shown.transpose} min={-12} max={12}
                 format={transposeLabel} {disabled} onchange={setTranspose}>
    {#snippet action()}
      <button type="button" class="text-link" aria-label="Reset Transpose" {disabled}
              style:visibility={shown.transpose === 0 ? 'hidden' : 'visible'}
              onclick={() => setTranspose(0)}>
        Reset
      </button>
    {/snippet}
  </NumberStepper>
</div>

<style>
.pitch-fields {
  display: grid; gap: .85rem;
}
</style>

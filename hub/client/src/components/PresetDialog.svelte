<script lang="ts">
  import { untrack } from 'svelte'
  import { Save } from '@lucide/svelte'
  import DialogActions from './DialogActions.svelte'
  import GainSlider from './GainSlider.svelte'
  import Modal from './Modal.svelte'
  import OctaveShift from './OctaveShift.svelte'
  import PickerField from './PickerField.svelte'
  import SplitPointField from './SplitPointField.svelte'
  import { clampGain, slots } from '../format'
  import { inform, invalidate, problem, refreshStatus, write } from '../state.svelte.ts'
  import type { Instrument, Preset, Slot, SlotName } from '../types'

  interface Props {
    instruments: Instrument[]
    preset?: Preset
    open?: boolean
  }

  let { instruments, preset, open = $bindable(false) }: Props = $props()
  const names = Object.keys(slots) as SlotName[]
  const tabId = $props.id()
  let tabButtons = $state<Partial<Record<SlotName, HTMLButtonElement>>>({})
  let activeSlot = $state<SlotName>('upper1')
  let name = $state('')
  let split = $state(60)
  let fields = $state<Record<SlotName, Slot>>({} as Record<SlotName, Slot>)
  let busy = $state(false)
  const editing = $derived(Boolean(preset))
  const instrumentOptions = $derived(instruments.map(entry => ({
    value: entry.id, label: entry.name,
    preview: { selection: { kind: 'instrument', id: entry.id } } as const,
  })))

  function slotOptions(slot: SlotName) {
    return slot === 'upper1'
      ? instrumentOptions
      : [{ value: 0, label: 'None' }, ...instrumentOptions]
  }
  function setInstrument(slot: SlotName, value: string | number) {
    fields[slot].instrument = Number(value)
  }
  function tabKey(event: KeyboardEvent) {
    const index = names.indexOf(activeSlot)
    let next: number
    switch (event.key) {
      case 'ArrowRight': next = (index + 1) % names.length; break
      case 'ArrowLeft': next = (index + names.length - 1) % names.length; break
      case 'Home': next = 0; break
      case 'End': next = names.length - 1; break
      default: return
    }
    event.preventDefault()
    activeSlot = names[next]
    tabButtons[activeSlot]?.focus()
  }

  function reset() {
    const values = {} as Record<SlotName, Slot>
    for (const slot of names) values[slot] = {
      instrument: preset?.slots[slot]?.instrument
        ?? (slot === 'upper1' ? instruments[0]?.id ?? 0 : 0),
      gain_db: clampGain(preset?.slots[slot]?.gain_db ?? 0),
      octave_shift: preset?.slots[slot]?.octave_shift ?? 0,
    }
    activeSlot = 'upper1'
    name = preset?.name ?? ''
    split = preset?.split ?? 60
    fields = values
  }
  reset()

  $effect(() => {
    open
    untrack(reset)
  })

  async function save() {
    busy = true
    try {
      await write(editing ? '/presets/' + preset?.id : '/presets',
        {
          name, split,
          slots: Object.fromEntries(Object.entries(fields).filter(([, slot]) => slot.instrument)),
        },
        editing ? 'PATCH' : 'POST')
      open = false
      inform(editing ? 'Preset saved.' : 'Preset added.')
      invalidate()
      await refreshStatus()
    } catch (error) {
      problem(error)
    } finally {
      busy = false
    }
  }
</script>

<Modal bind:open title={editing ? 'Edit preset' : 'Add preset'} {busy}>
  <form class="stack" onsubmit={(event) => { event.preventDefault(); void save() }}>
    <label>Name<input bind:value={name} maxlength="120" required></label>
    <div class="dialog-tabs preset-tabs" role="tablist" aria-label="Preset layers"
         tabindex="-1" onkeydown={tabKey}>
      {#each names as slot (slot)}
        <button id={tabId + '-tab-' + slot} bind:this={tabButtons[slot]} type="button"
                role="tab" aria-selected={activeSlot === slot}
                aria-controls={tabId + '-panel-' + slot} tabindex={activeSlot === slot ? 0 : -1}
                disabled={busy} onclick={() => activeSlot = slot}>{slots[slot]}</button>
      {/each}
    </div>
    {#each names as slot (slot)}
      <div class="preset-slot" id={tabId + '-panel-' + slot} role="tabpanel"
           aria-labelledby={tabId + '-tab-' + slot} hidden={activeSlot !== slot}>
        <PickerField label="Instrument" value={fields[slot].instrument}
                     options={slotOptions(slot)} noun="instrument"
                     placeholder="Choose an instrument"
                     emptyMessage="No instruments match your search."
                     onchange={value => setInstrument(slot, value)} />
        <GainSlider label="Relative volume" bind:value={fields[slot].gain_db}
                    disabled={!fields[slot].instrument} />
        <p class="card-note">Balance this layer against the others.</p>
        <OctaveShift value={fields[slot].octave_shift} disabled={busy || !fields[slot].instrument}
                     onchange={value => fields[slot].octave_shift = value} />
      </div>
    {/each}
    <SplitPointField bind:split disabled={busy} />
    <DialogActions>
      <button class="primary" disabled={busy || !fields.upper1?.instrument}>
        <Save class="button-icon" aria-hidden="true" />
        Save preset
      </button>
    </DialogActions>
  </form>
</Modal>

<style>
.preset-tabs { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.preset-slot:not([hidden]) {
  display: grid; gap: .7rem; min-width: 0;
  animation: preset-slot-in var(--motion-panel) var(--ease-settle);
}
@keyframes preset-slot-in {
  from { opacity: 0; transform: translateY(4px); }
  to { opacity: 1; transform: none; }
}
</style>

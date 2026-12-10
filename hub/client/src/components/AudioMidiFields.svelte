<script lang="ts">
  import PickerField from './PickerField.svelte'
  import type { Output } from '../types'

  interface Props {
    output: string
    midiInput: string
    outputs: Output[]
    inputs: string[]
    disabled?: boolean
    onoutput?: (value: string | number) => void
    onmidi?: (value: string | number) => void
  }

  let {
    output, midiInput, outputs, inputs, disabled, onoutput, onmidi,
  }: Props = $props()

  const outputOptions = $derived.by(() => {
    const options = outputs.map(item => ({ value: item.id, label: item.name }))
    if (output && !outputs.some(item => item.id === output))
      options.unshift({ value: output, label: output + ' (disconnected)' })
    options.unshift({ value: '', label: 'No audio output' })
    return options
  })
  const inputOptions = $derived.by(() => {
    const options = inputs.map(input => ({ value: input, label: input }))
    if (midiInput && !inputs.includes(midiInput))
      options.unshift({ value: midiInput, label: midiInput + ' (disconnected)' })
    options.unshift({ value: '', label: 'No MIDI input' })
    return options
  })
</script>

<div class="fields single">
  <PickerField label="MIDI input" value={midiInput} options={inputOptions}
               {disabled} noun="MIDI input"
               emptyMessage="No MIDI inputs match your search."
               onchange={onmidi} />
  <PickerField label="Audio output" value={output} options={outputOptions}
               {disabled} noun="audio output"
               emptyMessage="No audio outputs match your search."
               onchange={onoutput} />
</div>

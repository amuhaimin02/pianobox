<script lang="ts">
  import { ChevronDown } from '@lucide/svelte'
  import MidiInputPicker from './MidiInputPicker.svelte'
  import { noteName } from '../format'

  interface Props {
    disabled?: boolean
    split: number
  }

  let { disabled, split = $bindable() }: Props = $props()
  let open = $state(false)
  const labelId = $props.id()
  const valueId = labelId + '-value'
</script>

<div class="field">
  <span id={labelId} class="field-label">Split point</span>
  <button type="button" class="picker-trigger" aria-labelledby={labelId + ' ' + valueId}
          aria-haspopup="dialog" aria-expanded={open} {disabled} onclick={() => open = true}>
    <span id={valueId} class="picker-value">{noteName(split)}</span>
    <ChevronDown aria-hidden="true" />
  </button>
  <small>Keys below this play the Lower sound.</small>
</div>
<MidiInputPicker bind:open title="Split point" selectedKey={split} {disabled}
                 onchoose={trigger => { split = trigger.value }} />

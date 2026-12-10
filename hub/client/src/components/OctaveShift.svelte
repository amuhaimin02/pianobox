<script lang="ts">
  import NumberStepper from './NumberStepper.svelte'
  import { transposeLabel } from '../format'

  interface Props {
    value: number
    disabled?: boolean
    reset?: boolean
    onchange: (value: number) => void
  }

  let { value, disabled, reset, onchange }: Props = $props()
</script>

<NumberStepper label="Octave shift" {value} min={-3} max={3}
               format={transposeLabel} {disabled} {onchange}>
  {#snippet action()}
    {#if reset}
      <button type="button" class="text-link" aria-label="Reset Octave shift" {disabled}
              style:visibility={value === 0 ? 'hidden' : 'visible'}
              onclick={() => onchange(0)}>Reset</button>
    {/if}
  {/snippet}
</NumberStepper>

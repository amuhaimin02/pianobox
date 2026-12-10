<script lang="ts">
  import { gainDb } from '../format'

  interface Props {
    label: string
    disabled?: boolean
    value: number
    suggesting?: boolean
    suggestDisabled?: boolean
    onsuggest?: () => void
  }

  let {
    label, disabled, value = $bindable(), suggesting, suggestDisabled, onsuggest,
  }: Props = $props()
  const id = $props.id()
  const shown = $derived(gainDb(value))
  const progress = $derived(100 * (value + 20) / 40 + '%')
</script>

<div class="range-field" class:disabled>
  <div class="range-head">
    <label for={id}>{label}</label>
    <span class="range-value">
      <output for={id}>{shown}</output>
      {#if onsuggest}
        <button type="button" class="text-link" aria-label={'Suggest ' + label.toLowerCase()}
                disabled={disabled || suggesting || suggestDisabled}
                onclick={() => onsuggest?.()}>{suggesting ? 'Measuring…' : 'Suggest'}</button>
      {/if}
    </span>
  </div>
  <input id={id} bind:value type="range" min="-20" max="20" step="0.1"
         style:--progress={progress} {disabled}>
</div>

<style>
.range-value {
  display: inline-flex; align-items: baseline; gap: .45rem;
  min-width: 0; white-space: nowrap;
}
.range-head output { font-variant-numeric: tabular-nums; }
.range-head button.text-link {
  min-height: 1.5rem; padding: 0; font-size: .84rem;
}
</style>

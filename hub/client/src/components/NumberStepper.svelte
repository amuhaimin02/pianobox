<script lang="ts">
  import type { Snippet } from 'svelte'
  import { Minus, Plus } from '@lucide/svelte'

  interface Props {
    label: string
    value: number
    min?: number
    max?: number
    step?: number
    disabled?: boolean
    hideLabel?: boolean
    format?: (value: number) => string
    class?: string
    onchange?: (value: number) => void
    action?: Snippet
  }

  let {
    label, value, min = 0, max = 10, step = 1, disabled, hideLabel,
    format, class: className = '', onchange, action,
  }: Props = $props()
  const id = $props.id()
  const display = $derived(format ? format(value) : String(value))
  const canDecrease = $derived(!disabled && value > min)
  const canIncrease = $derived(!disabled && value < max)

  function press(direction: number) {
    const next = Math.max(min, Math.min(max, value + direction * step))
    if (next !== value) onchange?.(next)
  }
</script>

<div class="field{className ? ' ' + className : ''}">
  <div class="field-head">
    <span id={id} class={hideLabel ? 'sr-only' : 'field-label'}>{label}</span>
    {@render action?.()}
  </div>
  <div class="number-stepper" role="group" aria-labelledby={id}>
    <button type="button" class="number-stepper-step" aria-label={'Decrease ' + label}
            disabled={!canDecrease} onclick={() => press(-1)}>
      <Minus aria-hidden="true" />
    </button>
    <output class="number-stepper-value" aria-live="polite">{display}</output>
    <button type="button" class="number-stepper-step" aria-label={'Increase ' + label}
            disabled={!canIncrease} onclick={() => press(1)}>
      <Plus aria-hidden="true" />
    </button>
  </div>
</div>

<style>
.number-stepper {
  display: grid; grid-template-columns: auto minmax(2.4rem, 1fr) auto;
  align-items: center; gap: .2rem; min-height: 44px; padding: .15rem;
  border-radius: var(--radius-sm); background: var(--surface-hover);
}
.number-stepper-step {
  display: grid; place-items: center; width: 2.5rem; height: 2.5rem;
  min-height: 2.5rem; padding: 0; border-radius: 6px;
  background: transparent; color: var(--muted);
}
.number-stepper-step:hover:not(:disabled) { background: var(--surface-raised); color: var(--ink); }
.number-stepper-step :global(svg) { width: 1.05rem; height: 1.05rem; stroke-width: 2.1; }
.number-stepper-value {
  min-width: 2rem; color: var(--ink); font-weight: var(--weight-bold);
  font-variant-numeric: tabular-nums; text-align: center;
}
</style>

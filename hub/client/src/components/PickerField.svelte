<script lang="ts">
  import { Check, ChevronDown } from '@lucide/svelte'
  import { EMPTY_SEARCH } from '../copy.ts'
  import Modal from './Modal.svelte'
  import SearchList from './SearchList.svelte'
  import type { PickerOption } from '../picker'

  interface Props {
    label: string
    value?: string | number
    options: PickerOption[]
    disabled?: boolean
    placeholder?: string
    title?: string
    description?: string
    noun?: string
    emptyMessage?: string
    hideLabel?: boolean
    onchange?: (value: string | number) => void
  }

  let {
    label, value, options, disabled, placeholder = 'Choose…', title, description,
    noun = 'option', emptyMessage = EMPTY_SEARCH, hideLabel = false, onchange,
  }: Props = $props()
  const id = $props.id()
  const valueId = id + '-value'
  let open = $state(false)
  const selected = $derived(options.find(option => option.value === value))
  const optionText = (option: PickerOption) =>
    [option.label, option.group, option.description].filter(Boolean).join(' ')
  const optionKey = (option: PickerOption) => String(option.value)

  function choose(option: PickerOption) {
    if (option.disabled) return
    onchange?.(option.value)
    open = false
  }
</script>

<div class="field picker-field">
  {#if !hideLabel}<span id={id} class="field-label">{label}</span>{/if}
  <button type="button" class="picker-trigger"
          aria-labelledby={hideLabel ? undefined : id + ' ' + valueId}
          aria-label={hideLabel
            ? label + ': ' + (selected?.label ?? placeholder) : undefined}
          aria-expanded={open} {disabled} aria-haspopup="dialog"
          onclick={() => open = true}>
    <span id={valueId} class="picker-value" class:placeholder={!selected}>
      {selected?.label ?? placeholder}
    </span>
    <ChevronDown aria-hidden="true" />
  </button>
</div>
<Modal bind:open title={title ?? label} {description}>
  <div onchange={event => event.stopPropagation()}>
    <SearchList items={options} itemKey={optionKey} text={optionText} active={open}
                {noun} {emptyMessage}>
      {#snippet item(option)}
        <li class="row picker-item">
          <button type="button" class="picker-row"
                  aria-current={option.value === value ? 'true' : undefined}
                  disabled={option.disabled} onclick={() => choose(option)}>
            <span class="row-body">
              <strong>{option.label}</strong>
              {#if option.group || option.description}
                {' '}<small>{option.group ?? option.description}</small>
              {/if}
            </span>
            {#if option.value === value}<Check aria-hidden="true" />{/if}
          </button>
        </li>
      {/snippet}
    </SearchList>
  </div>
</Modal>

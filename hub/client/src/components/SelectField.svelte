<script lang="ts">
  interface Props {
    label: string
    value: string | number
    options: readonly { value: string | number; label: string }[]
    disabled?: boolean
    onchange?: (value: string) => void
  }

  let { label, value, options, disabled, onchange }: Props = $props()
  const id = $props.id()

  function change(event: Event) {
    onchange?.((event.target as HTMLSelectElement).value)
  }
</script>

<div class="field">
  <label class="field-label" for={id}>{label}</label>
  <select {id} {value} {disabled} onchange={change}>
    {#each options as option (option.value)}
      <option value={option.value}>{option.label}</option>
    {/each}
  </select>
</div>

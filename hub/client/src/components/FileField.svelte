<script lang="ts">
  import { FolderOpen } from '@lucide/svelte'

  interface Props {
    label: string
    accept?: string
    disabled?: boolean
    file?: File
  }

  let { label, accept, disabled, file = $bindable() }: Props = $props()
  const id = $props.id()
  let picker: HTMLInputElement | undefined = $state()

  function choose() {
    picker?.click()
  }

  function changed(event: Event) {
    file = (event.target as HTMLInputElement).files?.[0]
  }
</script>

<div class="field">
  <label for={id}>{label}</label>
  <div class="field-with-action">
    <input id={id} type="text" readonly value={file?.name ?? ''}
           placeholder="No file selected" {disabled} onclick={choose}>
    <button type="button" class="icon-button field-action" {disabled}
            aria-label={'Choose ' + label.toLowerCase()} title={'Choose ' + label.toLowerCase()}
            onclick={choose}>
      <FolderOpen aria-hidden="true" />
    </button>
    <input bind:this={picker} class="sr-only" type="file" {accept} {disabled} onchange={changed}>
  </div>
</div>

<script lang="ts">
  import type { Component, Snippet } from 'svelte'
  import { Trash, X } from '@lucide/svelte'
  import DialogActions from './DialogActions.svelte'
  import Modal from './Modal.svelte'
  import { invalidate, problem } from '../state.svelte.ts'

  interface Props {
    label: string
    title?: string
    description: string
    confirm: () => Promise<unknown>
    disabled?: boolean
    menuItem?: boolean
    iconOnly?: boolean
    icon?: Component
  }

  let {
    label, title, description, confirm, disabled, menuItem, iconOnly, icon,
  }: Props = $props()
  let open = $state(false)
  let busy = $state(false)
  let trigger: HTMLButtonElement | undefined = $state()
  let wasOpen = false
  const Icon = $derived(icon ?? Trash)

  $effect(() => {
    if (open) {
      wasOpen = true
    } else if (wasOpen) {
      wasOpen = false
      const popover = trigger?.closest('[popover]')
      if (popover instanceof HTMLElement && popover.matches(':popover-open'))
        popover.hidePopover()
    }
  })

  async function run() {
    busy = true
    try {
      await confirm()
      invalidate()
      open = false
    } catch (failure) {
      problem(failure)
    } finally {
      busy = false
    }
  }
</script>

<button bind:this={trigger} class="danger" class:icon-button={iconOnly} type="button"
        role={menuItem ? 'menuitem' : undefined} {disabled} aria-haspopup="dialog"
        aria-label={iconOnly ? label : undefined} title={iconOnly ? label : undefined}
        onclick={() => open = true}>
  <Icon class={iconOnly ? '' : 'button-icon'} aria-hidden="true" />
  {#if !iconOnly}{label}{/if}
</button>
<Modal bind:open title={title ?? label + '?'} {description} {busy} alert dismissible={false}>
  <DialogActions>
    <button type="button" disabled={busy} onclick={() => open = false}>
      <X class="button-icon" aria-hidden="true" />
      Cancel
    </button>
    <button class="danger" type="button" disabled={busy} onclick={run}>
      <Icon class="button-icon" aria-hidden="true" />
      {busy ? 'Working…' : label}
    </button>
  </DialogActions>
</Modal>

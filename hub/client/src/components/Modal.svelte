<script lang="ts">
  import { onDestroy, tick } from 'svelte'
  import type { Snippet } from 'svelte'
  import { X } from '@lucide/svelte'

  interface Props {
    open?: boolean
    title: string
    description?: string
    busy?: boolean
    alert?: boolean
    dismissible?: boolean
    initialFocus?: string
    children?: Snippet
  }

  let {
    open = $bindable(false), title, description, busy = false,
    alert = false, dismissible = true, initialFocus = '[data-autofocus]', children,
  }: Props = $props()
  const titleId = $props.id()
  const descriptionId = titleId + '-description'
  let dialog: HTMLDialogElement | undefined = $state()
  let trigger: HTMLElement | undefined

  $effect(() => {
    const value = open
    const element = dialog
    if (!element) return
    if (value && !element.open) {
      trigger = document.activeElement instanceof HTMLElement ? document.activeElement : undefined
      element.showModal()
      const selector = initialFocus
      void tick().then(() => {
        if (!selector || !element.open) return
        const target = element.querySelector<HTMLElement>(selector)
        if (target && !target.hasAttribute('disabled')) target.focus()
      })
    } else if (!value && element.open) {
      element.close()
    }
  })

  function cancel(event: Event) {
    if (busy) event.preventDefault()
  }

  function backdrop(event: MouseEvent) {
    if (busy || !dismissible) return
    if (event.target === dialog) open = false
  }

  function closed() {
    open = false
    const target = trigger
    trigger = undefined
    if (target?.isConnected) target.focus({ preventScroll: true })
  }

  onDestroy(() => {
    if (dialog?.open) dialog.close()
  })
</script>

<dialog bind:this={dialog} class="dialog-modal" role={alert ? 'alertdialog' : 'dialog'}
        aria-modal="true" aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        oncancel={cancel} onclose={closed} onclick={backdrop}>
  <div class="dialog-content stack">
    <header class="dialog-heading">
      <h2 id={titleId}>{title}</h2>
      {#if !alert}
        <button type="button" class="dialog-close" aria-label="Close" disabled={busy}
                onclick={() => open = false}>
          <X aria-hidden="true" />
        </button>
      {/if}
    </header>
    {#if description}<p id={descriptionId} class="dialog-description muted">{description}</p>{/if}
    {@render children?.()}
  </div>
</dialog>

<style>
.dialog-modal {
  position: fixed; inset: 0; margin: auto; width: min(29rem, calc(100% - 2rem));
  max-height: min(88dvh, 48rem); padding: 0; overflow: hidden;
  border: 0; border-radius: var(--radius);
  background: var(--surface); color: var(--ink); box-shadow: var(--shadow);
}
.dialog-modal[open] {
  display: flex; flex-direction: column;
  animation: dialog-in .16s ease-out;
}
.dialog-modal::backdrop { background: var(--scrim); }
@keyframes dialog-in {
  from { opacity: 0; transform: translateY(6px) scale(.99); }
  to { opacity: 1; transform: none; }
}
.dialog-content {
  display: grid; flex: 1 1 auto; gap: 1rem; min-height: 0; padding: 1.15rem;
  grid-template-columns: minmax(0, 1fr);
  overflow-wrap: anywhere;
  overflow-y: auto; overscroll-behavior: contain;
}
.dialog-heading { display: flex; align-items: center; justify-content: space-between; gap: .75rem; }
.dialog-heading h2 {
  min-width: 0; font-size: 1.55rem; letter-spacing: -.035em; overflow-wrap: anywhere;
}
.dialog-close {
  display: grid; place-items: center; flex: none; width: 44px; height: 44px;
  padding: 0; background: transparent; color: var(--muted);
}
.dialog-close:hover { background: var(--surface-hover); color: var(--ink); }
.dialog-close :global(svg) { width: 1.2rem; height: 1.2rem; stroke-width: 1.8; }
.dialog-description { max-width: 36ch; font-size: .95rem; line-height: 1.5; overflow-wrap: anywhere; }
:global(body:has(.dialog-modal[open])) { overflow: hidden; }

@media (max-width: 700px) {
    .dialog-modal { width: calc(100% - 2rem); max-height: calc(100% - 2rem); }
    .dialog-content { padding: 1rem; }
}
</style>

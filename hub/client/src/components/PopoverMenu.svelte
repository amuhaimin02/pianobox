<script lang="ts">
  import { onDestroy } from 'svelte'
  import type { Snippet } from 'svelte'

  interface Props {
    label: string
    trigger: Snippet<[{ id: string; open: boolean }]>
    content?: Snippet<[{ close: (returnFocus?: boolean) => void }]>
  }

  let { label, trigger, content }: Props = $props()
  const id = $props.id()
  let menu: HTMLElement | undefined = $state()
  let isOpen = $state(false)
  let restoreFocus = false

  function anchor() {
    return Array.from(document.querySelectorAll<HTMLElement>('[popovertarget]'))
      .find(element => element.getAttribute('popovertarget') === id)
  }

  function items() {
    return Array.from(menu?.querySelectorAll<HTMLElement>(
      '[role="menuitem"]:not([disabled]):not([aria-disabled="true"])') ?? [])
  }

  function place() {
    const source = anchor()
    const surface = menu
    if (!surface) return
    if (!source) {
      surface.style.visibility = 'visible'
      return
    }
    const margin = 12
    const gap = 6
    const box = source.getBoundingClientRect()
    const width = surface.offsetWidth || 180
    const height = surface.offsetHeight || 120
    const left = Math.min(window.innerWidth - width - margin,
      Math.max(margin, box.right - width))
    let top = box.bottom + gap
    if (top + height > window.innerHeight - margin) {
      top = Math.max(margin, box.top - height - gap)
    }
    surface.style.left = left + 'px'
    surface.style.top = top + 'px'
    surface.style.visibility = 'visible'
  }

  function onToggle(event: Event) {
    const next = (event as Event & { newState?: string }).newState === 'open'
    isOpen = next
    if (next) {
      restoreFocus = true
      window.addEventListener('scroll', place, true)
      window.addEventListener('resize', place)
      void Promise.resolve().then(() => {
        place()
        items()[0]?.focus({ preventScroll: true })
      })
    } else {
      if (menu) menu.style.visibility = ''
      window.removeEventListener('scroll', place, true)
      window.removeEventListener('resize', place)
      if (restoreFocus) anchor()?.focus({ preventScroll: true })
      restoreFocus = false
    }
  }

  function close(returnFocus = true) {
    restoreFocus = returnFocus
    menu?.hidePopover()
  }

  function choose(event: MouseEvent) {
    const target = (event.target as Element).closest('a, button')
    if (!target || target.matches('[aria-haspopup="dialog"]')) return
    close()
  }

  function keydown(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      event.preventDefault()
      close()
      return
    }
    if (event.key === 'Tab') {
      close()
      return
    }
    const list = items()
    if (!list.length) return
    const current = list.indexOf(document.activeElement as HTMLElement)
    const last = list.length - 1
    let next: number | undefined
    if (event.key === 'ArrowDown') next = current < 0 || current === last ? 0 : current + 1
    else if (event.key === 'ArrowUp') next = current <= 0 ? last : current - 1
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = last
    if (next === undefined) return
    event.preventDefault()
    list[next]?.focus()
  }

  onDestroy(() => {
    menu?.hidePopover()
    window.removeEventListener('scroll', place, true)
    window.removeEventListener('resize', place)
  })
</script>

{@render trigger({ id, open: isOpen })}
<div id={id} bind:this={menu} class="popover-menu" popover="auto" role="menu"
     aria-label={label} tabindex="-1" ontoggle={onToggle} onkeydown={keydown} onclick={choose}>
  {@render content?.({ close })}
</div>

<style>
.popover-menu {
  /* Hidden until place() positions it: the toggle event can fire after the
     browser has already painted the popover at its default position. */
  visibility: hidden;
  position: fixed; inset: auto; margin: 0; min-width: 11.5rem; padding: .3rem;
  max-height: calc(100dvh - 1.5rem); overflow-y: auto; overscroll-behavior: contain;
  border: 0; border-radius: 10px; background: var(--surface);
  color: var(--ink); box-shadow: var(--shadow);
}
.popover-menu:popover-open {
  animation: popover-in .16s cubic-bezier(.215, .61, .355, 1);
}
@keyframes popover-in {
  from { opacity: 0; transform: translateY(-2px) scale(.98); }
  to { opacity: 1; transform: none; }
}
</style>

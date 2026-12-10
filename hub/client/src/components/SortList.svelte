<script lang="ts" generics="T extends { id: number | string; name: string }">
  import { onDestroy, tick, untrack } from 'svelte'
  import type { Snippet } from 'svelte'
  import { invalidate, problem, write } from '../state.svelte.ts'

  interface Props {
    items: T[]
    kind: 'libraries' | 'instruments' | 'presets' | 'tracks'
    active?: number | string
    selectable?: boolean
    sortable?: boolean
    sortDisabled?: boolean
    onselect?: (item: T) => void
    item: Snippet<[T]>
  }

  let {
    items, kind, active, selectable, sortable, sortDisabled, onselect, item,
  }: Props = $props()
  let list: HTMLUListElement | undefined = $state()
  let order = $state.raw<T[]>([])
  let pending = $state(false)
  let dragging = $state<T['id']>()
  let source: T['id'] | undefined
  let pointer: number | undefined
  let startY = 0
  let moved = false
  let original: T['id'][] = []
  let ignoreClick = false
  const canReorder = $derived(sortable !== false && !sortDisabled && items.length > 1)

  $effect(() => {
    const next = items
    if (source === undefined && !untrack(() => pending)) order = next.slice()
  })

  function same(first: T['id'][], second: T['id'][]) {
    return first.length === second.length && first.every((id, index) => id === second[index])
  }

  function select(event: MouseEvent, entry: T) {
    if (!selectable || ignoreClick) return
    if (window.getSelection()?.isCollapsed === false) return
    const target = event.target
    if (target instanceof Element
        && target.closest('button, a, input, select, textarea, [role="menuitem"], .grip, .row-actions')) return
    onselect?.(entry)
  }

  async function reorder(from: number, to: number) {
    const element = list
    if (!element) return
    const rows = Array.from(element.children) as HTMLElement[]
    for (const row of rows) row.getAnimations().forEach(animation => animation.cancel())
    const before = new Map<HTMLElement, number>()
    for (const row of rows) before.set(row, row.getBoundingClientRect().top)
    const next = order.slice()
    const [entry] = next.splice(from, 1)
    next.splice(to, 0, entry)
    order = next
    await tick()
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    for (const row of Array.from(element.children) as HTMLElement[]) {
      const previous = before.get(row)
      if (previous === undefined) continue
      const delta = previous - row.getBoundingClientRect().top
      if (!delta) continue
      row.animate([
        { transform: `translateY(${delta}px)` },
        { transform: 'translateY(0)' },
      ], { duration: 160, easing: 'cubic-bezier(.2, .7, .3, 1)' })
    }
  }

  function start(event: PointerEvent, id: T['id']) {
    if (!canReorder || event.button !== 0 || pending) return
    event.preventDefault()
    source = id
    pointer = event.pointerId
    startY = event.clientY
    moved = false
    original = order.map(entry => entry.id)
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', end)
    window.addEventListener('pointercancel', cancel)
    window.addEventListener('blur', abort)
  }

  function target(clientY: number) {
    const element = list
    if (!element) return
    const y = clientY - element.getBoundingClientRect().top
    const rows = Array.from(element.children) as HTMLElement[]
    const gap = parseFloat(getComputedStyle(element).rowGap) || 0
    let offset = 0
    let nearest: { index: number; y: number; center: number } | undefined
    let distance = Infinity
    for (let index = 0; index < rows.length; index++) {
      const height = rows[index].offsetHeight
      const center = offset + height / 2
      if (y >= offset && y <= offset + height) return { index, y, center }
      const next = Math.abs(y - center)
      if (next < distance) {
        distance = next
        nearest = { index, y, center }
      }
      offset += height + gap
    }
    return nearest
  }

  function move(event: PointerEvent) {
    if (event.pointerId !== pointer || source === undefined) return
    if (!moved) {
      if (Math.abs(event.clientY - startY) < 4) return
      moved = true
      dragging = source
    }
    event.preventDefault()
    const from = order.findIndex(entry => entry.id === source)
    const slot = target(event.clientY)
    if (from < 0 || !slot || slot.index === from) return
    const passed = slot.index > from ? slot.y > slot.center : slot.y < slot.center
    if (passed) void reorder(from, slot.index)
  }

  async function persist(previous: T['id'][]) {
    const ids = order.map(entry => entry.id)
    if (same(ids, previous)) return
    pending = true
    try {
      await write('/order', { kind, ids })
    } catch (error) {
      problem(error)
      order = items.slice()
    } finally {
      invalidate()
      pending = false
    }
  }

  function end(event: PointerEvent) {
    if (event.pointerId !== pointer) return
    const id = source
    const changed = moved
    cleanup()
    if (!changed || id === undefined) {
      order = items.slice()
      return
    }
    ignoreClick = true
    setTimeout(() => { ignoreClick = false }, 0)
    void persist(original)
  }

  async function moveKey(event: KeyboardEvent, id: T['id']) {
    if (!canReorder || pending) return
    const delta = event.key === 'ArrowUp' ? -1 : event.key === 'ArrowDown' ? 1 : 0
    if (!delta) return
    const from = order.findIndex(entry => entry.id === id)
    const to = from + delta
    if (from < 0 || to < 0 || to >= order.length) return
    event.preventDefault()
    const previous = order.map(entry => entry.id)
    await reorder(from, to)
    const grip = list?.children[to]?.querySelector<HTMLElement>('.grip')
    grip?.focus()
    void persist(previous)
  }

  function cancel(event: PointerEvent) {
    if (event.pointerId !== pointer) return
    cleanup()
    order = items.slice()
  }

  function abort() {
    if (source === undefined) return
    cleanup()
    order = items.slice()
  }

  function cleanup() {
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', end)
    window.removeEventListener('pointercancel', cancel)
    window.removeEventListener('blur', abort)
    source = undefined
    pointer = undefined
    dragging = undefined
    moved = false
  }

  onDestroy(cleanup)
</script>

<ul bind:this={list} class="list">
  {#each order as entry (entry.id)}
    <!-- svelte-ignore a11y_click_events_have_key_events -->
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <li class="row" class:dragging={dragging === entry.id} class:selectable={selectable}
        aria-current={active === entry.id ? true : undefined}
        onclick={(event) => select(event, entry)}>
      {#if sortable !== false}
        <div class="inline move">
          <button type="button" class="grip" draggable="false" disabled={!canReorder}
                  aria-label={'Reorder ' + entry.name}
                  aria-keyshortcuts={canReorder ? 'ArrowUp ArrowDown' : undefined}
                  title={canReorder
                    ? 'Drag to reorder ' + entry.name + '. Use the arrow keys to move it.'
                    : sortDisabled ? 'Clear the search to reorder.'
                      : 'Add another item to reorder.'}
                  onpointerdown={(event) => start(event, entry.id)}
                  onkeydown={(event) => moveKey(event, entry.id)}>⠿</button>
        </div>
      {/if}
      {@render item(entry)}
    </li>
  {/each}
</ul>

<style>
.move { gap: .25rem; }
.grip {
  display: inline-grid; place-items: center; width: 2.75rem; height: 2.75rem;
  min-height: 2.75rem; padding: 0; border-radius: 7px; background: transparent;
  color: var(--muted); cursor: grab;
  -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; touch-action: none;
}
.grip:not(:disabled):hover { color: var(--ink); background: var(--surface-hover); }
.grip:not(:disabled):active { cursor: grabbing; }
.grip:disabled { cursor: default; }
</style>

<script lang="ts">
  import { onMount } from 'svelte'
  import { prefersReducedMotion } from 'svelte/motion'
  import type { Snippet } from 'svelte'
  import { heightDuration, shouldAnimateHeight } from '../motion.ts'

  interface Props {
    children?: Snippet
    /** Class applied to the inner content box (the observed element). */
    class?: string
    /** Set false to suspend animation (for example while a search query is active). */
    enabled?: boolean
  }

  let { children, class: className = '', enabled = true }: Props = $props()

  let outer: HTMLDivElement | undefined = $state()
  let inner: HTMLDivElement | undefined = $state()
  let initialized = false
  let lastHeight = 0
  let lastWidth = 0
  let animation: Animation | undefined

  function clearStyles(target: Animation) {
    if (animation !== target || !outer) return
    animation = undefined
    outer.style.height = ''
    outer.style.overflow = ''
  }

  function resize(entry: ResizeObserverEntry) {
    const nextHeight = entry.contentRect.height
    const nextWidth = entry.contentRect.width
    const previousHeight = lastHeight
    const previousWidth = lastWidth
    lastHeight = nextHeight
    lastWidth = nextWidth
    if (!initialized) {
      // First measurement (initial mount): record only, never animate.
      initialized = true
      return
    }
    if (!outer || !shouldAnimateHeight(previousHeight, nextHeight, previousWidth, nextWidth, enabled)) return
    const duration = heightDuration(Math.abs(nextHeight - previousHeight), prefersReducedMotion.current)
    if (!duration) return
    const startHeight = animation
      ? parseFloat(getComputedStyle(outer).height)
      : previousHeight
    animation?.cancel()
    outer.style.height = startHeight + 'px'
    outer.style.overflow = 'hidden'
    const current = outer.animate(
      [{ height: startHeight + 'px' }, { height: nextHeight + 'px' }],
      { duration, easing: 'cubic-bezier(.215, .61, .355, 1)' },
    )
    animation = current
    current.onfinish = () => clearStyles(current)
    current.oncancel = () => clearStyles(current)
  }

  onMount(() => {
    if (!inner) return
    const observer = new ResizeObserver(entries => {
      const entry = entries[0]
      if (entry) resize(entry)
    })
    observer.observe(inner)
    return () => {
      observer.disconnect()
      animation?.cancel()
    }
  })
</script>

<div bind:this={outer} class="animated-height">
  <div bind:this={inner} class="animated-height-inner{className ? ' ' + className : ''}">
    {@render children?.()}
  </div>
</div>

<style>
.animated-height { min-width: 0; }
.animated-height-inner { min-width: 0; }
</style>

<script lang="ts">
  import { onDestroy, onMount, tick } from 'svelte'

  interface Props {
    text: string
    class?: string
  }

  let { text, class: className = '' }: Props = $props()
  let host: HTMLElement | undefined = $state()
  let copy: HTMLElement | undefined = $state()
  let overflow = $state(false)
  let duration = $state(12)
  let observer: ResizeObserver | undefined

  function measure() {
    const element = host
    const sample = copy
    if (!element || !sample) return
    const width = sample.scrollWidth
    overflow = width > element.clientWidth + 1
    duration = Math.max(8, width / 36 + 4)
  }

  $effect(() => {
    text
    void tick().then(measure)
  })

  onMount(() => {
    measure()
    observer = new ResizeObserver(measure)
    if (host) observer.observe(host)
    void document.fonts?.ready.then(measure)
  })

  onDestroy(() => observer?.disconnect())
</script>

<div bind:this={host} class="marquee{className ? ' ' + className : ''}"
     class:scrolling={overflow} title={text}>
  {#key text}
    <div class="marquee-track" style:--marquee-duration={duration + 's'}>
      <span bind:this={copy} class="marquee-copy">{text}</span>
      {#if overflow}<span class="marquee-copy" aria-hidden="true">{text}</span>{/if}
    </div>
  {/key}
</div>

<style>
.marquee { min-width: 0; overflow: hidden; }
.marquee-track { display: flex; gap: 2rem; width: max-content; }
.marquee.scrolling .marquee-track {
  animation: marquee-scroll var(--marquee-duration, 12s) linear infinite;
}
.marquee.scrolling:hover .marquee-track { animation-play-state: paused; }
.marquee-copy { display: block; flex: none; white-space: nowrap; }
@keyframes marquee-scroll { to { transform: translateX(calc(-50% - 1rem)); } }
</style>

<script lang="ts">
  import type { Snippet } from 'svelte'
  import { duration } from '../format'
  import MarqueeText from './MarqueeText.svelte'

  interface Props {
    title: string
    emptyText?: string
    position: number
    duration: number
    muted?: boolean
    children?: Snippet
  }

  let { title, emptyText = 'Nothing playing', position, duration: total, muted = false,
        children }: Props = $props()
</script>

<div class="now-playing">
  <MarqueeText class={'track-title' + (title ? '' : ' empty')} text={title || emptyText} />
  <p class="track-time" class:muted>{duration(position)} / {duration(total)}</p>
  {@render children?.()}
</div>

<style>
.now-playing { display: grid; gap: .25rem; min-width: 0; }
</style>

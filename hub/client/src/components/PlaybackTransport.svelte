<script lang="ts">
  import { FastForward, Pause, Play, Rewind, SkipBack, SkipForward } from '@lucide/svelte'

  const SEEK_SECONDS = 2

  interface Props {
    label: 'Track' | 'Recording'
    playing: boolean
    playDisabled?: boolean
    seekDisabled?: boolean
    previousDisabled?: boolean
    nextDisabled?: boolean
    previousLabel?: string
    nextLabel?: string
    ontoggle?: () => void
    onstart?: () => void
    onend?: () => void
    onprevious?: () => void
    onnext?: () => void
    onseekBy?: (seconds: number) => void
  }

  let { label, playing, playDisabled, seekDisabled, previousDisabled, nextDisabled,
        previousLabel, nextLabel, ontoggle, onstart, onend, onprevious, onnext,
        onseekBy }: Props = $props()
  const hasPreviousNext = $derived(onprevious !== undefined || onnext !== undefined)
</script>

<div class="track-transport" role="group" aria-label={label + ' transport'}>
  {#if hasPreviousNext}
    <button type="button" class="track-command" aria-label={previousLabel ?? 'Previous track'}
            disabled={previousDisabled ?? seekDisabled} onclick={onprevious}>
      <SkipBack aria-hidden="true" />
    </button>
  {:else}
    <button type="button" class="track-command" aria-label="Go to start"
            disabled={seekDisabled} onclick={onstart}>
      <SkipBack aria-hidden="true" />
    </button>
  {/if}
  <button type="button" class="track-command" aria-label={`Back ${SEEK_SECONDS} seconds`}
          disabled={seekDisabled} onclick={() => onseekBy?.(-SEEK_SECONDS)}>
    <Rewind aria-hidden="true" />
  </button>
  <button type="button" class="track-command primary"
          aria-label={(playing ? 'Pause ' : 'Play ') + label.toLowerCase()}
          disabled={playDisabled} onclick={ontoggle}>
    {#if playing}<Pause aria-hidden="true" />{:else}<Play aria-hidden="true" />{/if}
  </button>
  <button type="button" class="track-command" aria-label={`Forward ${SEEK_SECONDS} seconds`}
          disabled={seekDisabled} onclick={() => onseekBy?.(SEEK_SECONDS)}>
    <FastForward aria-hidden="true" />
  </button>
  {#if hasPreviousNext}
    <button type="button" class="track-command" aria-label={nextLabel ?? 'Next track'}
            disabled={nextDisabled ?? seekDisabled} onclick={onnext}>
      <SkipForward aria-hidden="true" />
    </button>
  {:else}
    <button type="button" class="track-command" aria-label="Go to end"
            disabled={seekDisabled} onclick={onend}>
      <SkipForward aria-hidden="true" />
    </button>
  {/if}
</div>

<style>
.track-transport {
  display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: .45rem;
}
.track-command {
  width: 100%; min-height: 3.1rem; padding: 0;
  background: var(--surface-hover); color: var(--ink);
}
.track-command:hover:not(:disabled) { background: var(--surface-raised); }
.track-command :global(svg) { width: 1.2rem; height: 1.2rem; stroke-width: 1.9; }
.track-command.primary { background: var(--accent); color: var(--on-accent); }
.track-command.primary:hover:not(:disabled) {
  background: var(--accent-hover); color: var(--on-accent);
}
</style>

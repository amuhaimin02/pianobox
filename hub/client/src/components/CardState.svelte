<script lang="ts">
  import type { Snippet } from 'svelte'
  import { fade } from 'svelte/transition'
  import { LoaderCircle, RotateCcw, TriangleExclamationPoint } from '@lucide/svelte'
  import { MOTION, motion } from '../motion.ts'

  interface Props {
    state: 'loading' | 'error' | 'empty'
    message: string
    retry?: () => void
    retryLabel?: string
    children?: Snippet
  }

  let { state, message, retry, retryLabel = 'Try again', children }: Props = $props()
</script>

<div class="card-state {state}" aria-busy={state === 'loading' ? 'true' : undefined}
     in:fade={{ duration: motion(MOTION.panel) }}>
  {#if state === 'loading'}
    <LoaderCircle class="card-state-icon spinner" aria-hidden="true" />
  {:else if state === 'error'}
    <TriangleExclamationPoint class="card-state-icon" aria-hidden="true" />
  {/if}
  <p class="card-state-copy" role={state === 'loading' ? 'status' : undefined}>{message}</p>
  {#if state === 'error' && retry}
    <div class="card-state-actions">
      <button type="button" onclick={retry}>
        <RotateCcw class="button-icon" aria-hidden="true" />
        {retryLabel}
      </button>
    </div>
  {:else if children}
    <div class="card-state-actions">{@render children()}</div>
  {/if}
</div>

<style>
.card-state {
  display: grid; justify-items: center; align-content: center; gap: .6rem;
  min-height: 7rem; padding: 1rem .5rem; text-align: center;
  color: var(--muted);
}
.card-state.error { color: var(--error); }
.card-state.empty { min-height: 10rem; }
:global(.card-state-icon) {
  width: 1.45rem; height: 1.45rem; flex: none; stroke-width: 1.8;
}
.card-state-copy {
  max-width: 36ch; font-size: .92rem; line-height: 1.45; overflow-wrap: anywhere;
}
.card-state-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: .5rem; }
</style>

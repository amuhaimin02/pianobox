<script lang="ts">
  import type { Component, Snippet } from 'svelte'
  import { link } from '../router.svelte.ts'

  interface Props {
    title: string
    icon: Component
    subtitle?: string
    to: string
    status?: 'on' | 'off' | 'recording'
    statusLabel?: string
    class?: string
    children?: Snippet
  }

  let {
    title, icon, subtitle, to, status, statusLabel, class: className = '', children,
  }: Props = $props()
  const Icon = $derived(icon)
</script>

<a href={to} use:link class="home-tile{className ? ' ' + className : ''}">
  <div class="tile-top">
    <Icon class="tile-icon" aria-hidden="true" />
    {#if status}
      <span class="dot" class:on={status === 'on'} class:recording={status === 'recording'}
            role={statusLabel ? 'status' : undefined} aria-label={statusLabel}
            aria-hidden={statusLabel ? undefined : 'true'}></span>
    {/if}
  </div>
  <div class="tile-copy">
    <strong class="tile-title">{title}</strong>
    {#if subtitle}<small class="tile-subtitle">{subtitle}</small>{/if}
  </div>
  {@render children?.()}
</a>

<style>
.dot {
  display: inline-block; width: 8px; height: 8px; border-radius: 50%;
  background: var(--idle-dot); flex: none;
}
.dot.on { background: var(--green); }
.dot.recording {
  background: var(--accent); animation: recording-pulse 1s steps(1, end) infinite;
  transition: none;
}
@keyframes recording-pulse { 50% { opacity: 0; } }

.home-tile {
  --tile-pad-x: 1rem;
  --tile-pad-y: .9rem;
  display: grid; grid-template-columns: minmax(0, 1fr) auto; align-content: start;
  gap: .6rem .5rem; min-width: 0; min-height: 6.5rem;
  padding: var(--tile-pad-y) var(--tile-pad-x);
  overflow: hidden; border-radius: var(--radius);
  background: var(--surface); color: var(--ink); text-decoration: none;
  box-shadow: var(--shadow-card);
  transition: background-color .15s ease;
}
a.home-tile:hover { background: var(--card-hover); }
a.home-tile:focus-visible { outline-offset: 2px; }
.tile-top {
  grid-column: 1 / -1; display: flex; align-items: center;
  justify-content: space-between; gap: .5rem; min-width: 0;
}
:global(.tile-icon) { width: 1.6rem; height: 1.6rem; color: var(--accent); stroke-width: 1.7; flex: none; }
.tile-top .dot { width: .55rem; height: .55rem; }
.tile-copy {
  grid-column: 1 / -1; display: grid; gap: .18rem;
  min-width: 0; align-self: start;
}
.tile-title {
  font-size: 1.14rem; font-weight: var(--weight-bold);
  letter-spacing: -.03em; line-height: 1.25; overflow-wrap: anywhere;
}
.tile-subtitle { font-size: .84rem; line-height: 1.3; overflow-wrap: anywhere; }
.home-tile > :not(.tile-top, .tile-copy) { grid-column: 1 / -1; min-width: 0; }
</style>

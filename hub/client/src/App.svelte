<script lang="ts">
  import { tick } from 'svelte'
  import { cubicIn, cubicOut } from 'svelte/easing'
  import { prefersReducedMotion } from 'svelte/motion'
  import { fade, fly, slide } from 'svelte/transition'
  import { MOTION, motion } from './motion.ts'
  import { ChevronLeft, LoaderCircle, TriangleExclamationPoint, Volume2 } from '@lucide/svelte'
  import DialogActions from './components/DialogActions.svelte'
  import Modal from './components/Modal.svelte'
  import VolumeField from './components/VolumeField.svelte'
  import { router, link, navigate } from './router.svelte.ts'
  import { shouldPromptSetup } from './setup'
  import {
    hub, inform, problem, refreshStatus, useLiveConnection, wakeAudio, write,
  } from './state.svelte.ts'
  import { statusStrip } from './status.ts'

  let main: HTMLElement | undefined = $state()
  let notices: HTMLElement | undefined = $state()
  let appbar: HTMLElement | undefined = $state()
  let volumeOpen = $state(false)
  let panicking = $state(false)
  let waking = $state(false)
  const home = $derived(router.name === 'Home')
  const strip = $derived(statusStrip(hub.disconnected, hub.status))
  const connecting = $derived(!hub.status && !hub.disconnected)
  let connectingVisible = $state(false)
  const stripVisible = $derived(strip !== undefined && (!connecting || connectingVisible))
  let setupPrompted = false

  $effect(() => {
    if (setupPrompted) return
    if (!shouldPromptSetup(hub.status, router.path)) return
    setupPrompted = true
    void navigate('/setup', { replace: true })
  })

  // Hold back the initial "Connecting" state so a normal reload with a ready
  // engine does not flash a status strip.
  $effect(() => {
    connectingVisible = false
    if (!connecting) return
    const timer = setTimeout(() => { connectingVisible = true }, 1200)
    return () => clearTimeout(timer)
  })
  const back = $derived.by(() => {
    if (home) return undefined
    if (router.name === 'Setup') {
      return router.query.restart
        ? { to: '/settings', label: 'Settings' }
        : undefined
    }
    return router.path.startsWith('/settings/')
      ? { to: '/settings', label: 'Settings' }
      : { to: '/', label: 'Home' }
  })
  const showLive = $derived(Boolean(hub.status?.active_kind))
  const showTrack = $derived(Boolean(hub.status?.track?.playing && !hub.status?.track.paused))
  const showMetronome = $derived(Boolean(hub.status?.metronome))
  const showBluetooth = $derived(Boolean(hub.status?.bluetooth?.streaming))
  const showSources = $derived(showLive || showTrack || showMetronome || showBluetooth)

  useLiveConnection(() => home || router.name === 'Setup')

  $effect(() => {
    const element = appbar
    if (!element) return
    const update = () => document.documentElement.style.setProperty(
      '--appbar-height', element.offsetHeight + 'px')
    update()
    const observer = new ResizeObserver(update)
    observer.observe(element)
    return () => {
      observer.disconnect()
      document.documentElement.style.removeProperty('--appbar-height')
    }
  })

  $effect(() => {
    const value = hub.notice
    const element = notices
    if (!element) return
    if (value && !element.matches(':popover-open')) element.showPopover()
    else if (!value && element.matches(':popover-open')) {
      // Hold the popover open for the toast's fade-out unless reduced motion.
      const delay = motion(MOTION.toastOut)
      if (!delay) element.hidePopover()
      else {
        const timer = setTimeout(() => element.hidePopover(), delay)
        return () => clearTimeout(timer)
      }
    }
  })

  let previousPath = router.path
  $effect(() => {
    const path = router.path
    if (path === previousPath) return
    previousPath = path
    void tick().then(() => main?.focus({ preventScroll: true }))
  })

  async function panic() {
    panicking = true
    try {
      await write('/panic')
      inform('All notes cleared.')
    } catch (error) {
      problem(error)
    } finally {
      panicking = false
    }
  }

  async function wake() {
    if (waking) return
    waking = true
    try {
      await wakeAudio()
      await refreshStatus()
    } catch (error) {
      problem(error)
    } finally {
      waking = false
    }
  }
</script>

<svelte:head><title>{router.title}</title></svelte:head>

<a class="skip" href="#content" onclick={(event) => { event.preventDefault(); main?.focus() }}>
  Skip to content
</a>
<header class="appbar" bind:this={appbar}>
  <div class="bar-content">
    <div class="bar-lead">
      {#if back}
        <a href={back.to} use:link class="bar-back" aria-label={'Back to ' + back.label}
           title={'Back to ' + back.label}
           in:fade={{ duration: motion(MOTION.panel) }}>
          <ChevronLeft aria-hidden="true" />
        </a>
      {/if}
      {#if home}
        <a href="/" use:link class="brand" aria-label="PianoBox home">PianoBox</a>
      {:else}
        <h1 class="bar-title">{#key router.heading}<span class="bar-title-text"
            in:fade={{ duration: motion(MOTION.panel) }}>{router.heading}</span>{/key}</h1>
      {/if}
    </div>
    <button type="button" class="bar-action bar-action-icon" aria-label="Volume"
            aria-haspopup="dialog" title="Volume" aria-expanded={volumeOpen}
            onclick={() => volumeOpen = true}>
      <Volume2 aria-hidden="true" />
    </button>
  </div>
  {#if strip && stripVisible}
    <div class="status-strip"
         class:pending={strip.tone === 'pending'} class:error={strip.tone === 'error'}
         in:slide={{ duration: prefersReducedMotion.current ? 0 : 220, easing: cubicOut }}
         out:slide={{ duration: prefersReducedMotion.current ? 0 : 180, easing: cubicIn }}>
      <div class="status-inner">
        <span class="status-dot" aria-hidden="true"></span>
        <p class="status-text" role="status" aria-live="polite" aria-atomic="true">{strip.text}</p>
        {#if strip.wake}
          <button type="button" class="status-link status-button" disabled={waking} onclick={wake}>
            {waking ? 'Waking…' : 'Wake'}
          </button>
        {/if}
        {#if strip.devices}
          <a class="status-link" href="/settings/devices" use:link>Devices</a>
        {/if}
      </div>
    </div>
  {/if}
</header>
<main id="content" bind:this={main} tabindex="-1" aria-label="Main content">
  {#if router.error}
    <p class="banner" role="alert">{router.error}</p>
  {/if}
  {#if router.view}
    {@const View = router.view}
    {#key router.navKey}
      <div class="page-enter"
           in:fly={{ y: router.navKey ? 8 : 0, duration: router.navKey ? motion(MOTION.page) : 0, easing: cubicOut }}>
        <View />
      </div>
    {/key}
  {:else if router.loading}
    <p class="loading" role="status" in:fade={{ duration: motion(MOTION.panel) }}>
      <LoaderCircle class="spinner" aria-hidden="true" />
      Loading…
    </p>
  {/if}
</main>
<Modal bind:open={volumeOpen} title="Volume"
       description="Set the master output volume, adjust active sources, or clear stuck notes.">
  <div class="volume-panel">
    <VolumeField label="Master volume" volumeKey="master" />
    {#if showSources}
      <div class="volume-sources"
           in:slide={{ duration: motion(220), easing: cubicOut }}
           out:slide={{ duration: motion(180), easing: cubicIn }}>
        <p class="overline">Active sources</p>
        <div class="volume-fields">
          {#if showLive}<VolumeField label="Live play volume" volumeKey="live_instrument" />{/if}
          {#if showTrack}<VolumeField label="Track volume" volumeKey="track" />{/if}
          {#if showMetronome}<VolumeField label="Metronome volume" volumeKey="metronome" />{/if}
          {#if showBluetooth}<VolumeField label="Bluetooth audio volume" volumeKey="bluetooth_audio" />{/if}
        </div>
      </div>
    {/if}
  </div>
  <DialogActions>
    {#snippet extra()}
      <button class="danger" disabled={panicking || !hub.status?.available} onclick={panic}>
        <TriangleExclamationPoint class="button-icon" aria-hidden="true" />
        {panicking ? 'Clearing…' : 'Clear stuck notes'}
      </button>
    {/snippet}
  </DialogActions>
</Modal>
<div bind:this={notices} class="notices" popover="manual" aria-live="polite" aria-atomic="true">
  {#if hub.notice}
    {#key hub.notice.seq}
      <p class="toast" class:error={hub.notice.error}
         in:fly={{ y: -6, duration: motion(MOTION.toastIn), easing: cubicOut }}
         out:fade={{ duration: motion(MOTION.toastOut), easing: cubicIn }}>{hub.notice.text}</p>
    {/key}
  {/if}
</div>

<style>
.skip {
  position: fixed; z-index: 40; left: 1rem; top: 1rem; padding: .75rem;
  background: var(--surface-hover); border-radius: var(--radius-sm);
  box-shadow: var(--shadow); transform: translateY(-200%);
}
.skip:focus { transform: none; }

.appbar {
  position: sticky; top: 0; z-index: 20; padding-top: env(safe-area-inset-top);
  background: var(--appbar); color: var(--ink); box-shadow: var(--shadow-appbar);
}
.bar-content {
  display: flex; align-items: center; justify-content: space-between; gap: 1rem;
  width: min(100% - 3rem, var(--shell-width)); min-height: 3.7rem;
  margin-inline: auto;
}
.bar-lead { display: flex; align-items: center; gap: .35rem; min-width: 0; }
.bar-back {
  display: grid; place-items: center; flex: none; width: 44px; height: 44px;
  padding: 0; border: 0; border-radius: var(--radius-sm);
  background: transparent; color: var(--ink); text-decoration: none;
  transition: background-color .15s ease;
}
.bar-back:hover { background: var(--surface-hover); }
.bar-back :global(svg) { width: 1.25rem; height: 1.25rem; stroke-width: 1.9; }
.brand {
  color: var(--ink); font-size: 1.53rem; font-weight: var(--weight-bold);
  letter-spacing: normal; line-height: 1; text-decoration: none;
  border-radius: 6px;
}
.bar-title {
  min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  color: var(--ink); font-size: 1.53rem; font-weight: var(--weight-bold);
  letter-spacing: normal; line-height: 1.2;
}
.bar-title-text { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.page-enter { min-width: 0; }
.brand:focus-visible, .bar-back:focus-visible, .bar-action:focus-visible {
  outline-color: var(--ink);
}
.bar-action {
  display: inline-flex; align-items: center; gap: .5rem;
  min-height: 44px; padding: .35rem .75rem;
  border: 0; border-radius: var(--radius-sm);
  background: transparent; color: var(--ink); font-size: .91rem; font-weight: var(--weight-bold);
  transition: background-color .15s ease, color .15s ease;
}
.bar-action:hover, .bar-action[aria-expanded=true] {
  background: var(--surface-hover); color: var(--ink);
}
.bar-action :global(svg) { width: 1.2rem; height: 1.2rem; stroke-width: 1.75; flex: none; }
.bar-action-icon { width: 44px; padding: 0; justify-content: center; }

.status-strip {
  width: 100%;
  border-top: 1px solid color-mix(in srgb, var(--ink) 10%, transparent);
  background: var(--appbar);
}
.status-inner {
  display: flex; align-items: center; gap: .45rem;
  width: min(100% - 3rem, var(--shell-width)); min-height: 2rem;
  margin-inline: auto; padding-block: .32rem;
}
.status-dot {
  flex: none; width: .5rem; height: .5rem; border-radius: 50%;
  background: currentColor;
}
.status-text {
  flex: 1 1 auto; min-width: 0;
  font-size: .82rem; font-weight: var(--weight-bold); line-height: 1.35;
  overflow-wrap: anywhere;
}
.status-link {
  flex: none; color: currentColor; font-size: .82rem; font-weight: var(--weight-bold); line-height: 1.35;
  text-decoration: underline; text-underline-offset: .18em;
}
.status-link:hover, .status-link:focus-visible { color: var(--ink); }
.status-link:focus-visible { outline-color: currentColor; }
.status-button {
  min-height: 0; padding: 0; border: 0; background: none; color: currentColor; cursor: pointer;
  font-family: inherit;
}
.status-button:disabled { cursor: default; opacity: .6; }
.status-strip.pending {
  background: color-mix(in srgb, var(--accent) 7%, var(--appbar));
  color: var(--muted);
}
.status-strip.pending .status-dot {
  background: var(--accent);
  animation: status-pulse 1.4s ease-in-out infinite;
}
.status-strip.error {
  background: color-mix(in srgb, var(--error) 12%, var(--appbar));
  color: var(--error);
}
@keyframes status-pulse { 50% { opacity: .35; } }
@media (prefers-reduced-motion: reduce) {
  .status-strip.pending .status-dot { animation: none; }
}

main {
  width: min(100% - 3rem, var(--shell-width));
  margin-inline: auto;
  padding-bottom: calc(4rem + env(safe-area-inset-bottom));
}

.banner {
  margin-top: 1rem; padding: .8rem 1rem;
  border-radius: var(--radius); background: var(--accent-soft); color: var(--error);
  box-shadow: var(--shadow-card); overflow-wrap: anywhere;
}
.loading {
  display: flex; align-items: center; justify-content: center; gap: .5rem;
  margin-top: 1rem; padding: .8rem 1rem;
  border-radius: var(--radius); background: var(--surface); color: var(--muted);
  box-shadow: var(--shadow-card); font-size: .9rem; font-weight: var(--weight-bold);
}
.loading :global(svg) { width: 1.1rem; height: 1.1rem; }


.volume-fields { display: grid; gap: 1rem; }
.volume-panel { display: grid; gap: 1rem; }
.volume-sources {
  display: grid; gap: .7rem;
  padding-top: 1rem; border-top: 1px solid var(--line);
}

.notices {
  position: fixed; z-index: 50;
  top: calc(var(--appbar-height, 4.5rem) + .6rem);
  inset-inline: 1rem; bottom: auto; width: auto;
  margin: 0; padding: 0; border: 0; background: transparent;
  overflow: visible; pointer-events: none;
}
.toast {
  width: fit-content; max-width: min(100%, 34rem); margin-inline: auto; padding: .7rem 1rem;
  border-radius: 9px; background: var(--black);
  color: var(--on-black); box-shadow: var(--shadow); overflow-wrap: anywhere;
}
:global(body:has(.banner)) .notices {
  top: auto; bottom: calc(1rem + env(safe-area-inset-bottom));
}
.toast.error {
  background: color-mix(in srgb, var(--error-on-black) 10%, var(--black));
  color: var(--error-on-black);
}

@media (max-width: 700px) {
    .bar-content { width: calc(100% - 2rem); min-height: 3.55rem; }
    .status-inner { width: calc(100% - 2rem); }
    main { width: calc(100% - 2rem); }
}
</style>

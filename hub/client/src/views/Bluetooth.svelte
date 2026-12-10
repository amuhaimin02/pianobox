<script lang="ts">
  import { Bluetooth, BluetoothOff } from '@lucide/svelte'
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import ConfirmButton from '../components/ConfirmButton.svelte'
  import VolumeField from '../components/VolumeField.svelte'
  import RowActions from '../components/RowActions.svelte'
  import Switch from '../components/Switch.svelte'
  import { createResource, inform, problem, watchError, write } from '../state.svelte.ts'

  interface Device { id: string; name: string; connected: boolean }
  interface HeroHint { lead: string; name: string; tail: string }
  interface BluetoothData {
    available: boolean; powered: boolean; pairing: boolean; pairing_seconds: number; streaming: boolean
    devices: Device[]; connected: Device | null; message: string; adapter_name: string
    midi: { available: boolean; pairing: boolean
      connected: { name: string } | null; sending: boolean; message: string }
  }
  const data = createResource<BluetoothData>('/bluetooth', 1500)
  watchError(() => data.error)
  let busy = $state(false)
  const powered = $derived(Boolean(data.data?.powered))
  const unavailable = $derived(Boolean(data.data && !data.data.available))
  const unavailableMessage = $derived(
    data.data?.message?.trim() || 'Bluetooth isn’t available on this device.')
  const hint = $derived.by<HeroHint | null>(() => {
    const value = data.data
    if (!value || !value.available) return null
    if (!value.powered) return { lead: 'Turn on Bluetooth above to pair.', name: '', tail: '' }
    if (value.pairing) {
      return {
        lead: 'Visible to other devices as ',
        name: value.adapter_name,
        tail: ' and as a MIDI device for 2 minutes. Tap to stop.',
      }
    }
    if (value.connected) {
      return { lead: 'Connected to ', name: value.connected.name, tail: '. Tap to disconnect.' }
    }
    if (value.midi.connected) {
      return {
        lead: 'MIDI connected to ',
        name: value.midi.connected.name,
        tail: '. Tap to pair audio.',
      }
    }
    return { lead: 'Hidden from other devices. Tap to pair.', name: '', tail: '' }
  })
  const heroLabel = $derived.by(() => {
    const value = data.data
    if (!value || !value.available) return 'Bluetooth is unavailable'
    if (!value.powered) return 'Turn on Bluetooth to pair'
    if (value.pairing) return 'Stop pairing'
    if (value.connected) return 'Disconnect ' + value.connected.name
    return 'Start pairing'
  })
  const alert = $derived.by(() => {
    const value = data.data
    if (!value || !value.available) return ''
    return value.message
  })
  watchError(() => alert)
  let previousMidi = ''
  $effect(() => {
    const value = data.data
    // BlueZ is the only source for BLE MIDI. When Bluetooth itself is
    // unavailable the page already explains why, so ignore the bridge's
    // retry chatter instead of repeating it as an endless toast.
    if (!value?.available) {
      previousMidi = ''
      return
    }
    const message = value.midi.message ?? ''
    if (!message) {
      previousMidi = ''
      return
    }
    if (message === previousMidi) return
    previousMidi = message
    inform(message)
  })

  async function change(path: string, payload: object = {}) {
    busy = true
    try {
      await write('/bluetooth/' + path, payload)
      await data.refresh()
    } finally {
      busy = false
    }
  }

  async function setPowered(enabled: boolean) {
    try {
      await change('power', { enabled })
      inform(enabled
        ? 'Bluetooth turned on.'
        : 'Bluetooth turned off. Paired devices were disconnected.')
    } catch (error) {
      problem(error)
    }
  }

  async function hero() {
    const value = data.data
    if (!value?.powered) return
    try {
      if (value.pairing) {
        await change('cancel')
        inform('Pairing stopped. No longer visible to other devices.')
      } else if (value.connected) {
        await change('disconnect', { id: value.connected.id })
        inform(value.connected.name + ' disconnected.')
      } else {
        await change('pair')
        inform('Pairing started. Visible to other devices for 2 minutes.')
      }
    } catch (error) {
      problem(error)
    }
  }

  async function forget(device: Device) {
    await change('forget', { id: device.id })
    inform('Pairing removed for ' + device.name + '.')
  }
</script>

<section class="page page-split bluetooth-page">
  <aside class="page-side">
    <Card class="stack bluetooth-card">
      <VolumeField label="Bluetooth audio volume" volumeKey="bluetooth_audio"
                   disabled={!data.data || unavailable} />

      <Switch checked={powered} disabled={unavailable || !data.data || busy} onchange={setPowered}>
        <span class="setting-copy">
          <strong>Bluetooth</strong>
          <small>{unavailable
            ? 'Not available on this device.'
            : 'Turn on to pair phones, tablets, and MIDI apps.'}</small>
        </span>
      </Switch>

      <div class="bluetooth-hero">
        <button type="button" class="bluetooth-toggle"
                class:active={powered} class:pairing={data.data?.pairing}
                aria-label={hint ? undefined : heroLabel}
                aria-describedby={unavailable ? 'bluetooth-unavailable' : undefined}
                disabled={unavailable || !data.data || !powered || busy} onclick={hero}>
          <span class="bluetooth-ripple" aria-hidden="true"></span>
          <span class="bluetooth-ripple" aria-hidden="true"></span>
          <Bluetooth aria-hidden="true" />
          <span class="bluetooth-status">
            {#if hint}
              <span class="bluetooth-state">
                {hint.lead}{#if hint.name}<strong class="bluetooth-device">{hint.name}</strong>{/if}{hint.tail}
              </span>
            {/if}
            {#if data.data?.connected && data.data?.midi.connected}
              <span class="bluetooth-device">MIDI · {data.data.midi.connected.name}</span>
            {/if}
          </span>
        </button>
      </div>

      {#if data.data?.available}
        <p class="card-note">The built-in MIDI link lets a MIDI app play or receive notes from this device.</p>
      {/if}

      {#if unavailable}
        <p class="bluetooth-unavailable" id="bluetooth-unavailable" role="status">
          <BluetoothOff aria-hidden="true" />
          <span>{unavailableMessage}</span>
        </p>
      {/if}
    </Card>
  </aside>

  <div class="page-main">
    <Card class="list-card" title="Paired devices">
      {#if unavailable}
        <CardState state="empty"
                   message="Paired devices aren’t available right now." />
      {:else if data.data?.devices.length}
        <ul class="list">
          {#each data.data.devices as device (device.id)}
            <li class="row">
              <div class="row-body">
                <strong>{device.name}</strong>
                <small>{device.connected ? 'Connected' : 'Paired'}</small>
              </div>
              <RowActions label={device.name}>
                <ConfirmButton menuItem label="Remove pairing" icon={BluetoothOff}
                               description={'You’ll need to pair ' + device.name + ' again to connect.'}
                               disabled={busy} confirm={() => forget(device)} />
              </RowActions>
            </li>
          {/each}
        </ul>
      {:else if data.data}
        <CardState state="empty" message="No paired devices yet." />
      {:else}
        <CardState state={data.error && !data.loading ? 'error' : 'loading'}
                   message={data.error && !data.loading
                     ? 'Couldn’t load Bluetooth devices.' : 'Loading Bluetooth devices…'}
                   retry={data.refresh} />
      {/if}
    </Card>
  </div>
</section>

<style>
:global(.bluetooth-card) { align-content: start; }
.bluetooth-hero { padding: .4rem 0 .2rem; text-align: center; }
.bluetooth-toggle {
  position: relative; display: flex; flex-direction: column;
  align-items: center; justify-content: center; gap: .55rem;
  width: 100%; min-height: clamp(8.5rem, 22vw, 10.5rem); padding: .85rem 1rem;
  border-radius: calc(var(--radius) + 6px); overflow: hidden;
  background: var(--surface-hover); color: var(--muted);
}
.bluetooth-toggle.active { background: var(--accent-soft); color: var(--accent); }
.bluetooth-toggle:hover:not(:disabled) { background: var(--surface-raised); }
.bluetooth-toggle.active:hover:not(:disabled) {
  background: color-mix(in srgb, var(--accent) 16%, var(--surface));
}
.bluetooth-toggle:disabled { opacity: .45; }
.bluetooth-toggle :global(svg) {
  position: relative; z-index: 1; flex: none;
  width: 3.3rem; height: 3.3rem; stroke-width: 1.55;
}
.bluetooth-ripple {
  position: absolute; left: 50%; top: 50%; width: 7rem; height: 7rem;
  margin: -3.5rem 0 0 -3.5rem; border-radius: 50%;
  border: 2px solid color-mix(in srgb, var(--accent) 55%, transparent);
  opacity: 0; pointer-events: none;
}
.bluetooth-toggle.pairing .bluetooth-ripple {
  animation: bluetooth-ripple 1.8s ease-out infinite;
}
.bluetooth-toggle.pairing .bluetooth-ripple:nth-of-type(2) { animation-delay: .9s; }
@keyframes bluetooth-ripple {
  from { opacity: .8; transform: scale(.55); }
  to { opacity: 0; transform: scale(2.2); }
}
.bluetooth-unavailable {
  display: flex; align-items: flex-start; gap: .5rem;
  padding: .6rem .7rem; border-radius: var(--radius-sm);
  background: var(--surface-hover); color: var(--muted);
  font-size: .88rem; line-height: 1.4;
}
.bluetooth-unavailable :global(svg) {
  flex: none; width: 1.1rem; height: 1.1rem; margin-top: .12rem; stroke-width: 1.8;
}
.bluetooth-status {
  position: relative; z-index: 1;
  display: flex; flex-wrap: wrap; align-items: baseline; justify-content: center;
  gap: .1rem .55rem; max-width: 100%;
}
.bluetooth-state {
  max-width: 28rem; color: var(--muted); font-size: .9rem; line-height: 1.4;
  font-weight: var(--weight-bold); letter-spacing: .02em; overflow-wrap: anywhere;
}
.bluetooth-device {
  max-width: 100%; color: var(--ink); font-size: .95rem; font-weight: var(--weight-bold);
  overflow-wrap: anywhere;
}
.bluetooth-state .bluetooth-device { font-size: 1em; }
</style>

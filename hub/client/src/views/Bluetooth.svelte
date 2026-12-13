<script lang="ts">
  import { Bluetooth, BluetoothOff, FastForward, LoaderCircle, Pause, Play, Rewind, SkipBack, SkipForward, X } from '@lucide/svelte'
  import AnimatedHeight from '../components/AnimatedHeight.svelte'
  import Card from '../components/Card.svelte'
  import DialogActions from '../components/DialogActions.svelte'
  import Modal from '../components/Modal.svelte'
  import NowPlaying from '../components/NowPlaying.svelte'
  import CardState from '../components/CardState.svelte'
  import ConfirmButton from '../components/ConfirmButton.svelte'
  import VolumeField from '../components/VolumeField.svelte'
  import RowActions from '../components/RowActions.svelte'
  import Switch from '../components/Switch.svelte'
  import { createResource, inform, problem, watchError, write } from '../state.svelte.ts'

  interface Device { id: string; name: string; connected: boolean }
  interface BluetoothPlayer {
    status: string; position_ms: number; repeat: string; shuffle: string
    track: { title: string; artist: string; album: string; genre: string
      duration_ms: number; number_of_tracks: number; track_number: number }
  }
  interface BluetoothData {
    available: boolean; powered: boolean; pairing: boolean; pairing_seconds: number; streaming: boolean
    devices: Device[]; connected: Device | null; player: BluetoothPlayer | null
    message: string; adapter_name: string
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
  const pairing = $derived(Boolean(data.data?.pairing))
  const connectedDevice = $derived(data.data?.connected ?? null)
  const actionLabel = $derived(pairing ? 'Stop pairing' : connectedDevice ? 'Disconnect' : 'Pair')
  const actionAria = $derived.by(() => {
    const value = data.data
    if (!value || !value.available) return 'Bluetooth is unavailable'
    if (value.pairing) {
      return 'Stop pairing. Visible to other devices as ' + value.adapter_name
        + ' and as a MIDI device for 2 minutes.'
    }
    if (value.connected) return 'Disconnect ' + value.connected.name
    if (!value.powered) return 'Turn on Bluetooth to pair'
    return 'Start pairing for 2 minutes'
  })
  let disconnectOpen = $state(false)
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

  async function mainAction() {
    const value = data.data
    if (!value?.powered) return
    try {
      if (value.pairing) {
        await change('cancel')
        inform('Pairing stopped. No longer visible to other devices.')
      } else if (value.connected) {
        disconnectOpen = true
      } else {
        await change('pair')
        inform('Pairing started. Visible to other devices for 2 minutes. '
          + 'If asked for a PIN, enter 0000.')
      }
    } catch (error) {
      problem(error)
    }
  }

  async function confirmDisconnect() {
    const device = data.data?.connected
    if (!device) return
    try {
      await change('disconnect', { id: device.id })
      disconnectOpen = false
      inform(device.name + ' disconnected.')
    } catch (error) {
      problem(error)
    }
  }

  async function forget(device: Device) {
    await change('forget', { id: device.id })
    inform('Pairing removed for ' + device.name + '.')
  }
  const player = $derived(data.data?.player ?? null)
  const playerPlaying = $derived(player?.status === 'playing'
    || player?.status === 'forward-seek' || player?.status === 'reverse-seek')
  function playerControl(action: string) {
    void change('player', { action }).catch(problem)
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

      <div class="bt-action-wrap">
        <button type="button" class="primary bt-action"
                disabled={unavailable || !data.data || !powered || busy}
                aria-label={actionAria} onclick={mainAction}>
          {#if pairing}
            <LoaderCircle class="button-icon spinner" aria-hidden="true" />
          {:else}
            <Bluetooth class="button-icon" aria-hidden="true" />
          {/if}
          {actionLabel}
        </button>
        {#if connectedDevice}
          <p class="bt-connected">Connected to <strong>{connectedDevice.name}</strong></p>
        {/if}
      </div>

      <AnimatedHeight>
      {#if player}
        <div class="bt-player">
          <NowPlaying title={player.track.title} emptyText="Nothing playing"
                      position={player.position_ms / 1000}
                      duration={player.track.duration_ms / 1000} />
          {#if player.track.duration_ms > 0}
            <input class="bt-progress" type="range" min="0" max={player.track.duration_ms} step="1"
                   value={player.position_ms} disabled aria-label="Bluetooth playback position"
                   style:--progress={(Math.min(100, player.position_ms / player.track.duration_ms * 100)) + '%'} />
          {/if}
          <div class="bt-transport" role="group" aria-label="Bluetooth playback controls">
            <button type="button" class="bt-command" aria-label="Previous track on Bluetooth device"
                    disabled={busy} onclick={() => playerControl('previous')}>
              <SkipBack aria-hidden="true" />
            </button>
            <button type="button" class="bt-command" aria-label="Rewind Bluetooth playback"
                    disabled={busy} onclick={() => playerControl('rewind')}>
              <Rewind aria-hidden="true" />
            </button>
            <button type="button" class="bt-command primary"
                    aria-label={playerPlaying ? 'Pause Bluetooth playback' : 'Play Bluetooth playback'}
                    disabled={busy} onclick={() => playerControl('play-pause')}>
              {#if playerPlaying}<Pause aria-hidden="true" />{:else}<Play aria-hidden="true" />{/if}
            </button>
            <button type="button" class="bt-command" aria-label="Fast forward Bluetooth playback"
                    disabled={busy} onclick={() => playerControl('fast-forward')}>
              <FastForward aria-hidden="true" />
            </button>
            <button type="button" class="bt-command" aria-label="Next track on Bluetooth device"
                    disabled={busy} onclick={() => playerControl('next')}>
              <SkipForward aria-hidden="true" />
            </button>
          </div>
        </div>
      {/if}
      </AnimatedHeight>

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
      <AnimatedHeight class="list-body">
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
      </AnimatedHeight>
    </Card>
  </div>

  <Modal bind:open={disconnectOpen} title="Disconnect device?"
         description={'Stop the Bluetooth connection to ' + (connectedDevice?.name ?? 'this device')
           + '? It stays paired.'}
         {busy} alert dismissible={false}>
    <DialogActions>
      <button type="button" disabled={busy} onclick={() => disconnectOpen = false}>
        <X class="button-icon" aria-hidden="true" />
        Cancel
      </button>
      <button class="danger" type="button" disabled={busy} onclick={confirmDisconnect}>
        <BluetoothOff class="button-icon" aria-hidden="true" />
        {busy ? 'Working…' : 'Disconnect'}
      </button>
    </DialogActions>
  </Modal>
</section>

<style>
:global(.bluetooth-card) { align-content: start; }
.bt-action-wrap { display: grid; gap: .35rem; }
.bt-connected { margin: 0; color: var(--muted); font-size: .9rem; }
.bt-action { width: 100%; min-height: 3.4rem; font-size: 1.05rem; }
.bt-action :global(svg) { width: 1.2rem; height: 1.2rem; }
.bluetooth-unavailable {
  display: flex; align-items: flex-start; gap: .5rem;
  padding: .6rem .7rem; border-radius: var(--radius-sm);
  background: var(--surface-hover); color: var(--muted);
  font-size: .88rem; line-height: 1.4;
}
.bluetooth-unavailable :global(svg) {
  flex: none; width: 1.1rem; height: 1.1rem; margin-top: .12rem; stroke-width: 1.8;
}
.bt-player { display: flex; flex-direction: column; gap: .45rem; }
.bt-progress { cursor: default; }
.bt-transport { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: .45rem; }
.bt-command {
  width: 100%; min-height: 2.9rem; padding: 0;
  background: var(--surface-hover); color: var(--ink);
}
.bt-command:hover:not(:disabled) { background: var(--surface-raised); }
.bt-command :global(svg) { width: 1.15rem; height: 1.15rem; stroke-width: 1.9; }
.bt-command.primary { background: var(--accent); color: var(--on-accent); }
.bt-command.primary:hover:not(:disabled) { background: var(--accent-hover); color: var(--on-accent); }
</style>

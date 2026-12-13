<script lang="ts">
  import { LoaderCircle, LogOut, Power, PowerOff, RotateCcw } from '@lucide/svelte'
  import AnimatedHeight from '../components/AnimatedHeight.svelte'
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import DialogActions from '../components/DialogActions.svelte'
  import Modal from '../components/Modal.svelte'
  import { auth, logout } from '../auth.svelte.ts'
  import { createResource, problem, request, watchError, write } from '../state.svelte.ts'
  import type { SystemInfo } from '../types'

  type Action = 'restart' | 'reboot' | 'shutdown'
  const labels: Record<Action, string> = {
    restart: 'Restart services',
    reboot: 'Restart computer',
    shutdown: 'Shut down computer',
  }
  const data = createResource<SystemInfo>('/system')
  watchError(() => data.error)
  let confirmOpen = $state(false)
  let action = $state<Action>()
  let running = $state(false)
  let loggingOut = $state(false)
  const ready = $derived(Boolean(action))
  const title = $derived(action ? labels[action] : 'Confirm')
  const progress = $derived(action === 'restart'
    ? 'Restarting services…'
    : action === 'reboot' ? 'Restarting the computer…' : 'Shutting down…')

  function ask(kind: Action) {
    action = kind
    confirmOpen = true
  }

  async function run() {
    if (!action || !ready) return
    const kind = action
    running = true
    try {
      await write('/system/' + kind, { confirm: kind })
      if (kind === 'restart') await waitForHub()
    } catch (failure) {
      running = false
      problem(failure)
    }
  }

  async function waitForHub() {
    await new Promise(resolve => setTimeout(resolve, 1500))
    while (true) {
      try {
        await request('/health')
        window.location.reload()
        return
      } catch {
        await new Promise(resolve => setTimeout(resolve, 1000))
      }
    }
  }

  async function logOut() {
    if (loggingOut) return
    loggingOut = true
    try {
      await logout()
    } catch (error) {
      problem(error)
      loggingOut = false
    }
  }

  function hubUrl(address: string) {
    const host = address.includes(':') ? `[${address}]` : address
    return `${window.location.protocol}//${host}${window.location.port ? ':' + window.location.port : ''}`
  }

  function uptime(seconds: number) {
    const days = Math.floor(seconds / 86400)
    const hours = Math.floor((seconds % 86400) / 3600)
    const minutes = Math.floor((seconds % 3600) / 60)
    if (days) return `${days}d ${hours}h ${minutes}m`
    if (hours) return `${hours}h ${minutes}m`
    return `${minutes}m`
  }
</script>

<section class="page settings-page">
  <Card class="stack" title="System information">
    <AnimatedHeight>
    {#if data.data}
      <dl class="system-info">
        <div>
          <dt>Version</dt>
          <dd>{data.data.version}</dd>
        </div>
        <div>
          <dt>Computer name</dt>
          <dd>{data.data.hostname}</dd>
        </div>
        <div>
          <dt>Model</dt>
          <dd>{data.data.model}</dd>
        </div>
        <div>
          <dt>Operating system</dt>
          <dd>{data.data.os}</dd>
        </div>
        <div>
          <dt>Kernel</dt>
          <dd>{data.data.kernel}</dd>
        </div>
        <div>
          <dt>Running for</dt>
          <dd>{uptime(data.data.uptime)}</dd>
        </div>
        <div class="system-addresses">
          <dt>Network addresses</dt>
          <dd>
            {#if !data.data.addresses.length}
              <span class="muted">No network address. Check the connection.</span>
            {/if}
            {#each data.data.addresses as address (address)}
              <a href={hubUrl(address)}>{address}</a>
            {/each}
          </dd>
        </div>
      </dl>
      <p class="card-note">Open one of these addresses on a phone or tablet on the same network.</p>
    {:else}
      <CardState state={data.error && !data.loading ? 'error' : 'loading'}
                 message={data.error && !data.loading
                   ? 'Couldn’t load system information.' : 'Loading system information…'}
                 retry={data.refresh} />
    {/if}
    </AnimatedHeight>
  </Card>

  <Card class="stack" title="Power">
    <ul class="system-actions">
      <li>
        <button type="button" class="system-action"
                disabled={running || !data.data || data.data.control === false}
                onclick={() => ask('restart')}>
          <span class="settings-icon" aria-hidden="true"><RotateCcw /></span>
          <span class="system-copy">
            <strong>Restart services</strong>
            <small>Restart the Hub and audio services. Playback stops for a few seconds.</small>
          </span>
        </button>
      </li>
      <li>
        <button type="button" class="system-action"
                disabled={running || !data.data || data.data.control === false}
                onclick={() => ask('reboot')}>
          <span class="settings-icon" aria-hidden="true"><Power /></span>
          <span class="system-copy">
            <strong>Restart computer</strong>
            <small>Restart the whole computer.</small>
          </span>
        </button>
      </li>
      <li>
        <button type="button" class="system-action danger"
                disabled={running || !data.data || data.data.control === false}
                onclick={() => ask('shutdown')}>
          <span class="settings-icon" aria-hidden="true"><PowerOff /></span>
          <span class="system-copy">
            <strong>Shut down computer</strong>
            <small>Turn off the computer. Press the power button to turn it back on.</small>
          </span>
        </button>
      </li>
    </ul>
    {#if data.data?.control === false}
      <p class="card-note">The Hub can’t restart or shut down this device.</p>
    {/if}
  </Card>

  {#if auth.required}
    <Card class="stack" title="Access">
      <ul class="system-actions">
        <li>
          <button type="button" class="system-action"
                  disabled={loggingOut} onclick={logOut}>
            <span class="settings-icon" aria-hidden="true"><LogOut /></span>
            <span class="system-copy">
              <strong>{loggingOut ? 'Logging out…' : 'Log out'}</strong>
              <small>Sign out on this browser. You’ll need the Hub PIN to sign in again.</small>
            </span>
          </button>
        </li>
      </ul>
    </Card>
  {/if}

  <Modal bind:open={confirmOpen} title={title}
         description={action === 'shutdown'
           ? 'This turns the computer off. The Hub will stop responding until it’s back on.'
           : action === 'reboot'
             ? 'This restarts the computer. The Hub will be unavailable for a moment.'
             : 'This restarts the Hub and audio services. Playback stops for a few seconds.'}
         busy={running}>
    {#if running}
      <div class="power-progress" role="status" aria-live="polite" aria-busy="true">
        <span class="power-spinner" aria-hidden="true"><LoaderCircle class="spinner" /></span>
        <span>{progress}</span>
      </div>
    {:else}
      <DialogActions>
        <button type="button" onclick={() => confirmOpen = false}>Cancel</button>
        <button class:danger={action !== 'restart'} class:primary={action === 'restart'}
                type="button" disabled={!ready} onclick={run}>
          {title}
        </button>
      </DialogActions>
    {/if}
  </Modal>
</section>

<style>
.system-info { display: grid; gap: 0; margin: 0; }
.system-info > div {
  display: flex; justify-content: space-between; gap: 1rem;
  padding: .65rem 0; border-top: 1px solid var(--line);
}
.system-info > div:first-child { border-top: 0; }
.system-info dt { color: var(--muted); }
.system-info dd { margin: 0; text-align: right; overflow-wrap: anywhere; }
.system-addresses dd { display: grid; gap: .2rem; }
.system-addresses a { color: var(--accent); }
.system-actions { display: grid; gap: 0; padding: 0; margin: 0; list-style: none; }
.system-action {
  display: flex; align-items: center; justify-content: flex-start; gap: .75rem;
  width: 100%; min-height: 3.6rem; padding: .7rem 0; text-align: left;
  border-radius: 0; background: transparent;
}
.system-actions li + li .system-action { border-top: 1px solid var(--line); }
.system-action:hover:not(:disabled) { background: transparent; }
.system-action:hover:not(:disabled) strong { color: var(--accent); }
.system-action .settings-icon { color: var(--accent); }
.system-copy { display: grid; gap: .1rem; min-width: 0; }
.system-action small { line-height: 1.35; }
.system-action.danger .settings-icon, .system-action.danger strong { color: var(--error); }
.system-action.danger .settings-icon {
  background: color-mix(in srgb, var(--error) 10%, transparent);
}
.system-action.danger, .system-action.danger:hover:not(:disabled) { background: transparent; }
.system-action.danger:hover:not(:disabled) strong { color: var(--error); }

.power-progress {
  display: grid; justify-items: center; gap: .85rem;
  padding: 1.35rem 0 .6rem; text-align: center;
  color: var(--muted); font-size: .95rem; line-height: 1.4;
}
.power-spinner {
  display: grid; place-items: center;
  width: 2.2rem; height: 2.2rem; color: var(--accent);
}
.power-spinner :global(svg) { width: 100%; height: 100%; }
</style>

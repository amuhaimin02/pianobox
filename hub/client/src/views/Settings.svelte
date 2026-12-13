<script lang="ts">
  import { ChevronRight, Keyboard, PanelsTopLeft, Server, SlidersHorizontal, Volume2, WandSparkles } from '@lucide/svelte'
  import { link } from '../router.svelte.ts'

  const links = [
    { id: 'general', title: 'General', icon: PanelsTopLeft, description: 'Theme, Home display, and confirmation sounds' },
    { id: 'devices', title: 'Devices', icon: Volume2, description: 'Audio output, MIDI input, and performance' },
    { id: 'controls', title: 'Controls', icon: Keyboard, description: 'Keyboard and pedal shortcuts' },
    { id: 'calibration', title: 'Calibration', icon: SlidersHorizontal, description: 'Key response' },
    { id: 'system', title: 'System', icon: Server, description: 'Network address, sign-in, restart, and shutdown' },
  ] as const
</script>

<section class="page settings-page">
  <ul class="settings-list">
    <li>
      <a class="settings-row" href="/setup?restart=1" use:link>
        <span class="settings-icon" aria-hidden="true"><WandSparkles /></span>
        <span class="settings-text">
          <strong>Setup guide</strong>
          <small>Revisit audio, MIDI, and first-sound steps</small>
        </span>
        <ChevronRight class="chevron" aria-hidden="true" />
      </a>
    </li>
    {#each links as entry (entry.id)}
      {@const Icon = entry.icon}
      <li>
        <a class="settings-row" href={'/settings/' + entry.id} use:link>
          <span class="settings-icon" aria-hidden="true"><Icon /></span>
          <span class="settings-text">
            <strong>{entry.title}</strong>
            <small>{entry.description}</small>
          </span>
          <ChevronRight class="chevron" aria-hidden="true" />
        </a>
      </li>
    {/each}
  </ul>
</section>

<style>
.settings-list {
  --settings-pad: 1rem;
  display: grid; padding: 0; margin: 0; list-style: none; overflow: hidden;
  border-radius: var(--radius); background: var(--surface);
  box-shadow: var(--shadow-card);
}
.settings-list > li { position: relative; }
.settings-list > li + li::before {
  content: ""; position: absolute; inset: 0 var(--settings-pad) auto;
  border-top: 1px solid var(--line); pointer-events: none;
}
.settings-row {
  display: flex; align-items: center; gap: .85rem; min-height: 4.25rem;
  padding: .7rem var(--settings-pad); color: var(--ink); text-decoration: none;
  transition: background-color var(--motion-panel) ease;
}
.settings-row:hover { background: var(--card-hover); }
.settings-row:focus-visible { outline-offset: -3px; }

.settings-text {
  display: grid; flex: 1; gap: .1rem; min-width: 0; overflow-wrap: anywhere;
}
.settings-text small { line-height: 1.35; }

:global(.chevron) { flex: none; width: 1.15rem; height: 1.15rem; color: var(--muted); stroke-width: 1.8; }

@media (max-width: 700px) {
    .settings-list { --settings-pad: .85rem; }
}
</style>

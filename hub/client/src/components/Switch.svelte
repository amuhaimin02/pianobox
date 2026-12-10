<script lang="ts">
  import type { Snippet } from 'svelte'

  interface Props {
    checked?: boolean
    disabled?: boolean
    label?: string
    onchange?: (value: boolean) => void
    children?: Snippet
  }

  let { checked = false, disabled = false, label, onchange, children }: Props = $props()

  function toggle() {
    if (disabled) return
    onchange?.(!checked)
  }
</script>

<button type="button" class="switch" role="switch" aria-checked={Boolean(checked)}
        {disabled} onclick={toggle}>
  {#if label || children}
    <span class="switch-copy">
      {#if children}{@render children()}{:else}{label}{/if}
    </span>
  {/if}
  <span class="switch-track" aria-hidden="true">
    <span class="switch-thumb"></span>
  </span>
</button>

<style>
.switch {
  display: flex; align-items: center; justify-content: space-between; gap: .8rem;
  width: 100%; min-height: 2.8rem; padding: .35rem 0;
  background: transparent; color: var(--ink); text-align: left;
}
.switch:hover:not(:disabled) { background: transparent; }
.switch:disabled { opacity: .45; }
.switch-copy { display: grid; gap: .15rem; min-width: 0; }
.switch-track {
  flex: none; width: 2.5rem; height: 1.4rem; padding: 2px;
  border-radius: 999px; background: var(--line-strong);
  transition: background-color .15s ease;
}
.switch-thumb {
  display: block; width: 1.1rem; height: 1.1rem; border-radius: 50%;
  background: var(--surface); box-shadow: 0 1px 2px rgb(0 0 0 / .24);
  transition: transform .15s ease;
}
.switch:not(:disabled):hover .switch-track { background: var(--control-line); }
.switch[aria-checked=true] .switch-track { background: var(--accent); }
.switch[aria-checked=true] .switch-thumb { transform: translateX(1.15rem); }
.switch[aria-checked=true]:not(:disabled):hover .switch-track { background: var(--accent-hover); }
</style>

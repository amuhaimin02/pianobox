<script lang="ts">
  import type { Snippet } from 'svelte'
  import Card from '../../components/Card.svelte'
  import { link, router } from '../../router.svelte.ts'
  import { soundTab, soundTabs } from './tabs'

  interface Props {
    actions?: Snippet
    search?: Snippet
    children?: Snippet
  }

  let { actions, search, children }: Props = $props()
  const current = $derived(soundTab(router.query.tab))
</script>

<Card class="list-card" title="Sound list">
  {#snippet toolbar()}
    <nav class="tabs card-tabs" aria-label="Live play sections">
      {#each soundTabs as tab (tab.id)}
        <a href={'/live?tab=' + tab.id} use:link={{ replace: true }} class="tab"
           class:active={current === tab.id}
           aria-current={current === tab.id ? 'page' : undefined}>{tab.label}</a>
      {/each}
    </nav>
    {@render actions?.()}
  {/snippet}
  {#snippet search()}
    {@render search?.()}
  {/snippet}
  {@render children?.()}
</Card>

<style>
.tabs {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .25rem;
  width: 100%; padding: .25rem;
  border-radius: 10px; background: var(--surface); box-shadow: var(--shadow-card);
}
.card-tabs { background: var(--paper); box-shadow: none; }
.tab {
  display: grid; place-items: center; min-height: 2.75rem; padding: .35rem .5rem;
  border-radius: var(--radius-sm); color: var(--muted); font-size: .95rem; font-weight: var(--weight-bold);
  text-align: center; text-decoration: none;
  transition: background-color var(--motion-panel) ease, color var(--motion-panel) ease;
}
.tab:hover { background: var(--surface-hover); color: var(--ink); }
.tab.active { background: var(--accent-soft); color: var(--accent-soft-ink); }
.tab:focus-visible { outline-offset: -2px; }

@media (max-width: 380px) {
    .tab { padding-inline: .2rem; font-size: .82rem; letter-spacing: -.01em; }
}
</style>

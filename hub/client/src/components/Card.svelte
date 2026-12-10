<script lang="ts">
  import type { Snippet } from 'svelte'

  interface Props {
    as?: string
    title?: string
    class?: string
    search?: Snippet
    toolbar?: Snippet
    children?: Snippet
    [key: string]: unknown
  }

  let {
    as = 'section', title, class: className = '',
    search, toolbar, children, ...rest
  }: Props = $props()
</script>

<svelte:element this={as} class="panel card{className ? ' ' + className : ''}" {...rest}>
  {#if title || search || toolbar}
    <header class="card-head">
      {#if title}<h2 class="card-title overline">{title}</h2>{/if}
      {#if search}
        <div class="card-search">{@render search()}</div>
      {/if}
      {#if toolbar}
        <div class="card-toolbar">{@render toolbar()}</div>
      {/if}
    </header>
  {/if}
  {@render children?.()}
</svelte:element>

<style>
.card-head {
  display: grid; grid-template-columns: minmax(0, 1fr); gap: .55rem;
  min-width: 0;
}
.card-title { overflow-wrap: anywhere; }
.card-search { min-width: 0; }
.card-search:empty { display: none; }
.card-toolbar { display: grid; grid-template-columns: minmax(0, 1fr); gap: .5rem; min-width: 0; }
</style>

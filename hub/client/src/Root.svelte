<script lang="ts">
  import { onMount } from 'svelte'
  import App from './App.svelte'
  import Login from './views/Login.svelte'
  import { auth, initializeAuth } from './auth.svelte.ts'

  onMount(() => {
    void initializeAuth()
  })
</script>

{#if !auth.ready}
  <main class="auth-splash" aria-busy="true">
    <p class="auth-brand">PianoBox</p>
    <p class="muted" role="status">Connecting…</p>
  </main>
{:else if auth.authenticated}
  <App />
{:else}
  <Login />
{/if}

<style>
.auth-splash {
  display: grid; place-content: center; gap: .45rem;
  min-height: 100dvh; padding: 1.5rem; text-align: center;
}
.auth-brand {
  font-size: 2rem; font-weight: var(--weight-bold);
  letter-spacing: -.045em; line-height: 1;
}
</style>

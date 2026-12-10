<script lang="ts">
  import { onMount } from 'svelte'
  import { KeyRound, LoaderCircle, RotateCcw } from '@lucide/svelte'
  import { auth, initializeAuth, login } from '../auth.svelte.ts'

  let pin = $state('')
  let input: HTMLInputElement | undefined = $state()

  onMount(() => input?.focus())

  function update(event: Event) {
    const target = event.currentTarget as HTMLInputElement
    pin = target.value.replace(/\D/g, '').slice(0, 8)
    target.value = pin
    if (auth.error) auth.error = ''
  }

  async function submit(event: SubmitEvent) {
    event.preventDefault()
    if (!pin || auth.busy) return
    if (await login(pin)) return
    pin = ''
    input?.focus()
  }

  async function retry() {
    if (auth.busy) return
    await initializeAuth()
  }
</script>

<svelte:head><title>Sign in · PianoBox</title></svelte:head>

<main class="login-page">
  <section class="login-card" aria-labelledby="login-title">
    <div class="login-brand">
      <span class="login-mark" aria-hidden="true"><KeyRound /></span>
      <p class="login-name">PianoBox</p>
    </div>
    <div class="login-copy">
      <h1 id="login-title">Enter the Hub PIN</h1>
      <p class="muted">
        If you don’t know the PIN, ask whoever set up this Hub. This browser stays signed in
        for seven days.
      </p>
    </div>
    <form class="login-form" onsubmit={submit}>
      <label class="field">
        <span class="field-label">Hub PIN</span>
        <input bind:this={input} value={pin} oninput={update}
               type="password" inputmode="numeric" pattern="[0-9]*"
               maxlength={8} autocomplete="off" disabled={auth.busy}
               aria-describedby={auth.error ? 'login-error' : undefined} />
      </label>
      {#if auth.error}
        <p id="login-error" class="error" role="alert">{auth.error}</p>
      {/if}
      <button class="primary login-submit" type="submit" disabled={!pin || auth.busy}>
        {#if auth.busy}
          <LoaderCircle class="spinner button-icon" aria-hidden="true" />
        {/if}
        {auth.busy ? 'Signing in…' : 'Sign in'}
      </button>
    </form>
    {#if auth.offline}
      <button class="text-link login-retry" type="button" disabled={auth.busy} onclick={retry}>
        <RotateCcw class="button-icon" aria-hidden="true" />
        Check the connection again
      </button>
    {/if}
  </section>
</main>

<style>
.login-page {
  display: grid; place-items: center;
  min-height: 100dvh; padding: 1.5rem;
}
.login-card {
  display: grid; gap: 1.25rem; width: min(100%, 25rem);
  padding: 1.5rem; border-radius: var(--radius);
  background: var(--surface); box-shadow: var(--shadow-card);
}
.login-brand { display: flex; align-items: center; gap: .65rem; }
.login-mark {
  display: grid; place-items: center; flex: none;
  width: 2.6rem; height: 2.6rem; border-radius: 10px;
  color: var(--accent); background: var(--accent-soft);
}
.login-mark :global(svg) { width: 1.35rem; height: 1.35rem; stroke-width: 1.8; }
.login-name {
  font-size: 1.3rem; font-weight: var(--weight-bold);
  letter-spacing: -.035em; line-height: 1;
}
.login-copy { display: grid; gap: .4rem; }
.login-copy h1 {
  font-size: clamp(1.65rem, 7vw, 2rem); letter-spacing: -.045em; line-height: 1.08;
}
.login-copy p { font-size: .9rem; line-height: 1.45; }
.login-form { display: grid; gap: .8rem; }
.login-submit { width: 100%; }
.login-retry { justify-self: center; }

@media (max-width: 700px) {
  .login-page { padding: 1rem; }
  .login-card { padding: 1.25rem; }
}
</style>

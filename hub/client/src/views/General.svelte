<script lang="ts">
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import SelectField from '../components/SelectField.svelte'
  import Switch from '../components/Switch.svelte'
  import { createDraft } from '../draft.svelte.ts'
  import { createResource, refreshStatus, watchError } from '../state.svelte.ts'
  import { setTheme, theme, type ThemePreference } from '../theme.svelte.ts'

  const themes: { value: ThemePreference; label: string }[] = [
    { value: 'auto', label: 'Auto' },
    { value: 'dark', label: 'Dark' },
    { value: 'light', label: 'Light' },
  ]

  const general = createResource<{ keyboard: boolean; chords: boolean; cues: boolean }>('/settings/general')
  async function refreshAll() {
    await Promise.all([general.refresh(), refreshStatus()])
  }
  watchError(() => general.error)
  const form = createDraft('/settings/general', () => general.data,
    value => ({ keyboard: value.keyboard, chords: value.chords, cues: value.cues }),
    refreshAll, true)
</script>

<section class="page settings-page">
  <Card class="stack" title="Appearance">
    <SelectField label="Theme" value={theme.preference} options={themes}
                 onchange={value => setTheme(value as ThemePreference)} />
  </Card>
  {#if form.draft}
    {@const draft = form.draft}
    <Card as="form" class="stack" title="Home display"
          onsubmit={(event: SubmitEvent) => event.preventDefault()}>
      <Switch checked={draft.keyboard} disabled={form.busy}
              onchange={(value) => { draft.keyboard = value; form.apply() }}>
        <span class="setting-copy">
          <strong>Keyboard display</strong>
          <small>Show the 88-key keyboard on Home.</small>
        </span>
      </Switch>
      <Switch checked={draft.chords} disabled={form.busy}
              onchange={(value) => { draft.chords = value; form.apply() }}>
        <span class="setting-copy">
          <strong>Chord display</strong>
          <small>Identify and show the chord you are playing on Home.</small>
        </span>
      </Switch>
    </Card>
    <Card class="stack" title="Sound feedback">
      <Switch checked={draft.cues} disabled={form.busy}
              onchange={(value) => { draft.cues = value; form.apply() }}>
        <span class="setting-copy">
          <strong>Confirmation sounds</strong>
          <small>Play a short confirmation sound when you change volume, switch sounds, or use a shortcut.</small>
        </span>
      </Switch>
    </Card>
  {:else}
    <Card class="stack" title="General settings">
      <CardState state={general.error && !general.loading ? 'error' : 'loading'}
                 message={general.error && !general.loading
                   ? 'Couldn’t load general settings.' : 'Loading general settings…'}
                 retry={general.refresh} />
    </Card>
  {/if}
</section>

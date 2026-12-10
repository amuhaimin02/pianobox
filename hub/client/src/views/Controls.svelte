<script lang="ts">
  import { Check, ChevronDown, Pencil, Plus, Trash, X } from '@lucide/svelte'
  import Card from '../components/Card.svelte'
  import CardState from '../components/CardState.svelte'
  import DialogActions from '../components/DialogActions.svelte'
  import IconButton from '../components/IconButton.svelte'
  import MidiInputPicker from '../components/MidiInputPicker.svelte'
  import Modal from '../components/Modal.svelte'
  import SearchList from '../components/SearchList.svelte'
  import { createDraft } from '../draft.svelte.ts'
  import { noteName } from '../format'
  import { createResource, watchError } from '../state.svelte.ts'
  import type { Preset, Trigger } from '../types'

  interface Action { id: string; label: string; group?: string; preset?: number }
  interface Controls { hotkey: Trigger[]; actions: Record<string, Trigger[]>; pedal_functions: Record<string, string> }
  interface Row { id: string; label: string; group?: string; preset?: number }
  const data = createResource<{
    controls: Controls; presets: Preset[]; actions: Action[]
    pedals: { cc: number; name: string }[]; functions: [string, string][]
  }>('/settings/controls')
  watchError(() => data.error)
  const form = createDraft('/settings/controls', () => data.data,
    value => structuredClone(value.controls), data.refresh)
  let open = $state(false)
  let target = $state('')
  let message = $state('')
  let actionPickerOpen = $state(false)
  let inputPickerOpen = $state(false)
  let allAssignedOpen = $state(false)
  const actions = $derived(data.data?.actions ?? [])
  const rows = $derived<Row[]>([
    { id: 'hotkey', label: 'Hold keys' },
    ...actions.filter(action => inputs(action.id).length > 0),
  ])
  const available = $derived(actions.filter(action => inputs(action.id).length === 0))
  const actionChoices = $derived(actions.filter(action =>
    action.id === target || inputs(action.id).length === 0))
  const actionKey = (action: Action) => action.id
  const actionText = (action: Action) =>
    [action.label, action.group].filter(Boolean).join(' ')
  const selected = $derived(actions.find(action => action.id === target))
  const selectedInputs = $derived(target ? inputs(target) : [])
  const rowName = $derived(target === 'hotkey' ? 'Hold keys' : selected?.label ?? 'Add shortcut')
  const description = $derived(target === 'hotkey'
    ? 'Add or remove the keys or pedals you hold for note shortcuts.'
    : target
      ? 'Change what this shortcut does, or its keys and pedals.'
      : 'Choose what the shortcut does, then add keys or pedals.')
  $effect(() => {
    if (open) return
    message = ''
    actionPickerOpen = false
    inputPickerOpen = false
  })

  function inputs(id: string) {
    if (!form.draft) return []
    return id === 'hotkey' ? form.draft.hotkey : form.draft.actions[id] ?? []
  }
  function label(trigger: Trigger) {
    return trigger.kind === 'key' ? noteName(trigger.value)
      : data.data?.pedals.find(pedal => pedal.cc === trigger.value)?.name ?? 'CC' + trigger.value
  }
  function owner(trigger: Trigger) {
    const match = (item: Trigger) => item.kind === trigger.kind && item.value === trigger.value
    if (inputs('hotkey').some(match)) return { id: 'hotkey', label: 'the hold-keys shortcut' }
    const action = actions.find(item => inputs(item.id).some(match))
    return action ? { id: action.id, label: action.label } : undefined
  }
  function add(trigger: Trigger) {
    if (!target) {
      message = 'Choose an action first.'
      return false
    }
    const claimed = owner(trigger)
    if (claimed) {
      message = label(trigger) + ' is already assigned to ' +
        (claimed.id === target ? 'this action' : claimed.label) + '.'
      return false
    }
    inputs(target).push(trigger)
    message = label(trigger) + ' added.'
    form.apply()
    return true
  }
  function remove(id: string, index: number) {
    inputs(id).splice(index, 1)
    form.apply()
  }
  function openActionPicker() {
    message = ''
    actionPickerOpen = true
    inputPickerOpen = false
  }
  function openInputPicker() {
    message = ''
    inputPickerOpen = true
    actionPickerOpen = false
  }
  function addAction() {
    if (!available.length) {
      allAssignedOpen = true
      return
    }
    target = ''
    message = ''
    actionPickerOpen = false
    inputPickerOpen = false
    open = true
  }
  function edit(id: string) {
    target = id
    message = ''
    actionPickerOpen = false
    inputPickerOpen = false
    open = true
  }
  function chooseAction(value: string) {
    const previous = target
    if (previous && previous !== 'hotkey' && previous !== value && form.draft) {
      const moved = inputs(previous).splice(0)
      form.draft.actions[value]?.push(...moved)
      form.apply()
    }
    target = value
    actionPickerOpen = false
    inputPickerOpen = false
    message = ''
  }
  function removeAction() {
    inputs(target).splice(0)
    form.apply()
    open = false
  }
</script>

<section class="page settings-page">
  {#if form.draft && data.data}
    {@const draft = form.draft}
    <form class="stack" onsubmit={(event) => event.preventDefault()} onchange={() => form.apply()}>
      <Card class="list-card" title="Shortcuts">
        {#snippet toolbar()}
          <button type="button" disabled={form.busy} onclick={addAction}>
            <Plus class="button-icon" aria-hidden="true" />
            Add shortcut
          </button>
        {/snippet}
        <ul class="list">
          {#each rows as row (row.id)}
            <li class="row shortcut-row">
              <div class="row-body">
                <strong>{row.label}</strong>
                {#if row.preset}
                  <small>{data.data.presets[row.preset - 1]?.name ?? 'No preset in this slot'}</small>
                {:else if row.group}
                  <small>{row.group}</small>
                {/if}
                {#if row.id === 'hotkey' && !inputs(row.id).length}
                  <small>Add a key or pedal to use note shortcuts.</small>
                {/if}
              </div>
              <div class="actions">
                {#each inputs(row.id) as trigger (trigger.kind + trigger.value)}
                  <span class="status-pill">{label(trigger)}</span>
                {/each}
                <IconButton label={'Edit ' + row.label} disabled={form.busy} onclick={() => edit(row.id)}>
                  <Pencil aria-hidden="true" />
                </IconButton>
              </div>
            </li>
          {/each}
        </ul>
      </Card>
      <Card class="stack" title="Pedal assignment">
        <div class="fields single">
          {#each data.data.pedals as pedal (pedal.cc)}
            <label>{pedal.name}
              <select bind:value={draft.pedal_functions[String(pedal.cc)]} disabled={form.busy}>
                {#each data.data.functions as [id, name] (id)}
                  <option value={id}>{name}</option>
                {/each}
              </select>
            </label>
          {/each}
        </div>
      </Card>
    </form>
  {:else}
    <Card class="list-card" title="Shortcuts">
      <CardState state={data.error && !data.loading ? 'error' : 'loading'}
                 message={data.error && !data.loading
                   ? 'Couldn’t load shortcuts.' : 'Loading shortcuts…'}
                 retry={data.refresh} />
    </Card>
  {/if}
  <Modal bind:open title={rowName} {description} busy={form.busy}>
    {#if target !== 'hotkey'}
      <div class="field">
        <span class="field-label">What it does</span>
        <button type="button" class="picker-trigger" aria-expanded={actionPickerOpen}
                aria-haspopup="dialog" disabled={form.busy} onclick={openActionPicker}>
          <span class="picker-value" class:placeholder={!selected}>
            {selected?.label ?? 'Choose an action…'}
          </span>
          <ChevronDown aria-hidden="true" />
        </button>
      </div>
      {#if !actionChoices.length}<p class="muted">Every action already has a shortcut.</p>{/if}
    {/if}
    {#if target}
      {#if selectedInputs.length}
        <div class="actions">
          {#each selectedInputs as trigger, index (trigger.kind + trigger.value)}
            <button type="button" aria-label={'Remove ' + label(trigger)} disabled={form.busy}
                    onclick={() => remove(target, index)}>
              {label(trigger)}
              <X class="button-icon" aria-hidden="true" />
            </button>
          {/each}
        </div>
      {:else}
        <p class="muted">No keys or pedals assigned yet.</p>
      {/if}
      <div class="field">
        <span class="field-label">Keys and pedals</span>
        <button type="button" class="picker-trigger" aria-expanded={inputPickerOpen}
                aria-haspopup="dialog" disabled={form.busy} onclick={openInputPicker}>
          <span class="picker-value placeholder">Add a key or pedal…</span>
          <ChevronDown aria-hidden="true" />
        </button>
      </div>
      {#if message}<p role="status">{message}</p>{/if}
    {:else if !actionPickerOpen}
      <p class="muted">Choose what the shortcut does, then add keys or pedals.</p>
    {/if}
    <DialogActions>
      {#if target && target !== 'hotkey' && selectedInputs.length}
        <button type="button" class="danger" disabled={form.busy} onclick={removeAction}>
          <Trash class="button-icon" aria-hidden="true" />
          Remove
        </button>
      {/if}
      <button class="primary" type="button" onclick={() => open = false}>
        <Check class="button-icon" aria-hidden="true" />
        Done
      </button>
    </DialogActions>
  </Modal>
  <Modal bind:open={actionPickerOpen} title="Choose what it does"
         description="Search for what the shortcut should do.">
    <SearchList items={actionChoices} itemKey={actionKey} text={actionText}
                active={actionPickerOpen} noun="action"
                emptyMessage="No actions match your search.">
      {#snippet item(action)}
        <li class="row picker-item">
          <button type="button" class="picker-row"
                  aria-current={action.id === target ? 'true' : undefined}
                  disabled={form.busy} onclick={() => chooseAction(action.id)}>
            <span class="row-body">
              <strong>{action.label}</strong>
              {#if action.group}{' '}<small>{action.group}</small>{/if}
            </span>
            {#if action.id === target}<Check aria-hidden="true" />{/if}
          </button>
        </li>
      {/snippet}
    </SearchList>
    {#if !actionChoices.length}<p class="muted">Every action already has a shortcut.</p>{/if}
  </Modal>
  <Modal bind:open={allAssignedOpen} title="Every action already has a shortcut"
         description="Add shortcut can only add an action that doesn't have one yet. To change a shortcut, tap its Edit button in the list. To free up an action, remove its keys or pedals first.">
    <DialogActions>
      <button class="primary" type="button" onclick={() => allAssignedOpen = false}>
        <Check class="button-icon" aria-hidden="true" />
        Done
      </button>
    </DialogActions>
  </Modal>
  <MidiInputPicker bind:open={inputPickerOpen} title="Add key or pedal"
                   pedals={data.data?.pedals} disabled={form.busy} {message} onchoose={add} />
</section>

<style>
.status-pill {
  display: inline-flex; align-items: center; gap: .45rem; max-width: 100%; min-height: 2.1rem;
  padding: .2rem .7rem; border-radius: 999px;
  background: var(--surface-hover); color: var(--muted); font-size: .86rem;
  font-weight: var(--weight-bold); overflow-wrap: anywhere;
}

.shortcut-row { flex-wrap: wrap; }
.shortcut-row .actions { margin-inline-start: auto; }
</style>

<script lang="ts">
  import { untrack } from 'svelte'
  import { Check } from '@lucide/svelte'
  import AnimatedHeight from './AnimatedHeight.svelte'
  import Modal from './Modal.svelte'
  import { noteName, pianoKeys } from '../format'
  import { createMidiNotes } from '../midi.svelte.ts'
  import { hub } from '../state.svelte.ts'
  import type { Trigger } from '../types'

  interface Props {
    open?: boolean
    title: string
    pedals?: { cc: number; name: string }[]
    selectedKey?: number
    disabled?: boolean
    message?: string
    onchoose: (trigger: Trigger) => boolean | void
  }

  let {
    open = $bindable(false), title, pedals = [], selectedKey, disabled, message, onchoose,
  }: Props = $props()
  // Restart capture only when the MIDI device changes, since starting resets the note cursor.
  const midiInput = $derived(hub.status?.midi_input)
  const inputLabel = $derived(pedals.length ? 'a key or pedal' : 'a key')
  let triedPress = false

  const midi = createMidiNotes(pedal => {
    if (pedal.value >= 64 && pedals.some(option => option.cc === pedal.cc))
      return receive({ kind: 'pedal', value: pedal.cc })
  })

  $effect(() => {
    if (!open || disabled || !midiInput) return
    untrack(() => {
      void midi.start(note => {
        if (note.velocity > 0 && pianoKeys.includes(note.key))
          return receive({ kind: 'key', value: note.key })
      })
    })
    return () => midi.stop()
  })

  function choose(trigger: Trigger) {
    if (!open || disabled || onchoose(trigger) === false) return false
    open = false
    return true
  }

  function receive(trigger: Trigger) {
    // Treat a chord as one attempt even when its first key is already assigned.
    if (triedPress) return false
    triedPress = true
    queueMicrotask(() => { triedPress = false })
    return choose(trigger)
  }
</script>

{#snippet option(trigger: Trigger, label: string)}
  {@const selected = trigger.kind === 'key' && trigger.value === selectedKey}
  <li class="row picker-item">
    <button type="button" class="picker-row" aria-current={selected ? 'true' : undefined}
            {disabled} onclick={() => choose(trigger)}>
      <span class="row-body"><strong>{label}</strong></span>
      {#if selected}<Check aria-hidden="true" />{/if}
    </button>
  </li>
{/snippet}

<Modal bind:open {title} description={'Choose from the list or press ' + inputLabel + '.'}>
  <AnimatedHeight>
  {#if !midiInput || midi.error || midi.listening || message}
    <div class="input-status">
      <p class:muted={!midi.error} class:error={midi.error} role="status">
        {#if !midiInput}
          Connect a MIDI input in Devices to detect {pedals.length ? 'keys and pedals' : 'keys'}.
        {:else if midi.error}
          {midi.error}
        {:else if midi.listening}
          Listening for {inputLabel}…
        {/if}
      </p>
      {#if message}<p role="status">{message}</p>{/if}
    </div>
  {/if}
  </AnimatedHeight>
  {#if pedals.length}
    <section class="stack input-group">
      <p class="overline">Pedals</p>
      <ul class="list pick-input-list">
        {#each pedals as pedal (pedal.cc)}
          {@render option({ kind: 'pedal', value: pedal.cc }, pedal.name)}
        {/each}
      </ul>
    </section>
  {/if}
  <section class="stack input-group">
    <p class="overline">Piano keys</p>
    <ul class="list pick-input-list">
      {#each pianoKeys as key (key)}
        {@render option({ kind: 'key', value: key }, noteName(key))}
      {/each}
    </ul>
  </section>
</Modal>

<style>
.input-group { gap: .4rem; }
.input-status {
  display: grid; gap: .35rem; padding: 1rem;
  border-radius: var(--radius); background: var(--surface-hover);
}
p[role="status"]:empty { display: none; }
</style>

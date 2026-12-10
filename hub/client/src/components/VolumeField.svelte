<script lang="ts">
  import { onDestroy } from 'svelte'
  import { hub, problem, refreshStatus, write } from '../state.svelte.ts'
  import type { Volumes } from '../types'

  interface Props {
    label: string
    volumeKey: keyof Volumes
    fallback?: number
    disabled?: boolean
  }

  let { label, volumeKey, fallback, disabled }: Props = $props()
  const id = $props.id()
  let draft = $state<number>()
  let saving = $state(false)
  const displayed = $derived(draft ?? hub.status?.volumes[volumeKey]
    ?? fallback ?? (volumeKey === 'master' ? 50 : 100))
  const progress = $derived(Math.max(0, Math.min(100, displayed)) + '%')
  let queued: { value: number; final: boolean } | undefined
  let timer: ReturnType<typeof setTimeout> | undefined

  function input(event: Event) {
    const value = (event.target as HTMLInputElement).valueAsNumber
    draft = value
    clearTimeout(timer)
    timer = setTimeout(() => { void send(value, false) }, 120)
  }

  function blur() {
    if (!saving) draft = undefined
  }

  function commit(event: Event) {
    clearTimeout(timer)
    void send((event.target as HTMLInputElement).valueAsNumber, true)
  }

  async function send(value: number, final: boolean) {
    queued = { value, final }
    if (saving) return
    saving = true
    try {
      while (queued !== undefined) {
        const next = queued
        queued = undefined
        try {
          await write('/volumes', { [volumeKey]: next.value }, 'PATCH')
          if (next.final) await refreshStatus()
        } catch (error) {
          problem(error)
        }
        if (next.final && draft === next.value) draft = undefined
      }
    } finally {
      saving = false
    }
  }

  onDestroy(() => {
    clearTimeout(timer)
    if (queued && !queued.final) queued = undefined
  })
</script>

<div class="range-field" class:disabled>
  <div class="range-head">
    <label for={id}>{label}</label>
    <output for={id}>{displayed}%</output>
  </div>
  <input id={id} type="range" min="0" max="100" step="1" value={displayed}
         style:--progress={progress} disabled={disabled || !hub.status}
         oninput={input} onchange={commit} onblur={blur}>
</div>

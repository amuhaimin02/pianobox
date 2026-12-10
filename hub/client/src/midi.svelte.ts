import { onDestroy } from 'svelte'
import { request } from './state.svelte.ts'

export interface MidiNote { key: number; velocity: number }
export interface MidiPedal { cc: number; value: number }

class MidiNotes {
  listening = $state(false)
  error = $state('')
  #controller: AbortController | undefined
  #timer: ReturnType<typeof setTimeout> | undefined
  readonly #pedal: ((pedal: MidiPedal) => boolean | void) | undefined

  constructor(receivePedal?: (pedal: MidiPedal) => boolean | void) {
    this.#pedal = receivePedal
  }

  stop() {
    this.#controller?.abort()
    this.#controller = undefined
    clearTimeout(this.#timer)
    this.listening = false
  }

  async start(receive: (note: MidiNote) => boolean | void, { previewSamples = false } = {}) {
    this.stop()
    this.error = ''
    const current = new AbortController()
    this.#controller = current
    this.listening = true

    const fail = (failure: unknown) => {
      if (current.signal.aborted) return
      this.error = (failure as Error).message
      this.stop()
    }

    const poll = async () => {
      if (current.signal.aborted) return
      try {
        const result = await request<{ notes?: MidiNote[]; pedals?: MidiPedal[] }>(
          '/velocity', { signal: current.signal })
        if (current.signal.aborted) return
        for (const note of result.notes ?? []) {
          if (receive(note)) {
            this.stop()
            return
          }
        }
        for (const pedal of result.pedals ?? []) {
          if (this.#pedal?.(pedal)) {
            this.stop()
            return
          }
        }
        this.#timer = setTimeout(poll, 180)
      } catch (failure) {
        fail(failure)
      }
    }

    try {
      await request('/velocity', {
        method: 'POST',
        signal: current.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ previewSamples }),
      })
      void poll()
    } catch (failure) {
      fail(failure)
    }
  }
}

export function createMidiNotes(receivePedal?: (pedal: MidiPedal) => boolean | void) {
  const midi = new MidiNotes(receivePedal)
  onDestroy(() => midi.stop())
  return midi
}

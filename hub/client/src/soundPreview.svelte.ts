import { onDestroy } from 'svelte'
import { hub, inform, problem, write } from './state.svelte.ts'
import type { SoundPreview } from './types'

export type PreviewState = 'idle' | 'loading' | 'playing'

class SoundPreviewPlayer {
  key = $state('')
  session = $state('')
  #failed = ''

  constructor() {
    $effect(() => {
      const status = hub.status?.sound_preview
      if (!this.session || !status || status.session !== this.session) return
      if (status.error) {
        if (this.#failed !== this.session) {
          this.#failed = this.session
          inform(status.error, true)
        }
        this.key = ''
        this.session = ''
      } else if (!status.loading && !status.playing) {
        this.key = ''
        this.session = ''
      }
    })
  }

  stateFor(key: string): PreviewState {
    if (!key || key !== this.key) return 'idle'
    const status = hub.status?.sound_preview
    if (this.session && status?.session === this.session) {
      if (status.playing) return 'playing'
      return status.loading ? 'loading' : 'idle'
    }
    return this.session ? 'idle' : 'loading'
  }

  loadingKey() {
    return this.key && this.stateFor(this.key) === 'loading' ? this.key : ''
  }

  toggle(key: string, payload: SoundPreview) {
    if (this.stateFor(key) !== 'idle') {
      this.stop()
      return
    }
    void this.play(key, payload)
  }

  async play(key: string, payload: SoundPreview) {
    this.key = key
    this.session = ''
    this.#failed = ''
    try {
      const result = await write<{ session?: string }>('/sound-preview', payload)
      if (this.key !== key) {
        // Stopped or replaced while the request was in flight; the engine
        // may still have started this preview, so stop that session.
        if (result.session) {
          void write('/sound-preview/stop', { session: result.session }).catch(() => {})
        }
        return
      }
      this.session = result.session ?? ''
      if (!this.session) this.key = ''
    } catch (error) {
      if (this.key === key) this.key = ''
      problem(error)
    }
  }

  stop() {
    const session = this.session
    this.key = ''
    this.session = ''
    if (session) void write('/sound-preview/stop', { session }).catch(() => {})
  }
}

export function createSoundPreview() {
  const preview = new SoundPreviewPlayer()
  onDestroy(() => preview.stop())
  return preview
}
